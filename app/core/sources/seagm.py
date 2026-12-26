"""SEAGM·礼品卡「库存」数据源（非价格监控）。

symbol 语义与其他源不同：这里 symbol 是**SEAGM 商品页链接或 slug**
（如 ``https://www.seagm.com/zh-cn/apple-gift-card-us`` 或
``apple-gift-card-us``）。返回该商品**有货的面额数量**
（``Quote.last`` = 有货 SKU 数，0 表示全部售罄），用于「补货就通知」。

页面是服务端渲染的（2026-10 实测 212KB，curl 直取无需登录/Cookie/签名），
每个面额一个 ``<div class="SKU_type" data-sku="<id>">`` 块::

    <label>
      <input type="radio" name="cardType" value="25609" checked>   ← 售罄时是 disabled
      <div class="SKU_type" data-sku="25609">
        <div class="T">
          <div class="sku"><span>iTunes 礼品卡 100 日元 (日本)</span></div>
          <div class="Mark"><span class="stockout">售罄</span></div>   ← 仅售罄 SKU 有
        </div>
        <div class="C">
          <div class="price"><b>¥ 5.05</b></div>                       ← 折扣时两段 b
        </div>
      </div>
      <div class="SKU_notification" data-href="/zh-cn/restock_notify?product_id=12068">
        <span>当有货时通知我</span>                                    ← 仅售罄 SKU 有
      </div>
    </label>

**售罄判定**：SKU 块里出现 ``class="stockout"`` 标记（同时 ``<input disabled>``
且带 ``SKU_notification`` 订阅框）。所以补货的直接观测信号是「stockout 标记消失」。
价格用于推送文案：有折扣时 ``price_origional`` + ``price_discount`` 两段，
取 ``price_discount`` 作实际售价、``price_origional`` 作原价。

extra 可选项::

    {"lang": "zh-cn"}   # 页面语言段（默认 zh-cn；en-us / zh-tw 页面结构一致）

单页 200KB 左右，建议轮询间隔 >= 120s（target.interval_seconds 可覆盖）。
"""

from __future__ import annotations

import html as html_lib
import re
from typing import Any, ClassVar
from urllib.parse import urlsplit

import httpx

from .base import Quote, SourceAdapter, SourceError, now_str, parse_float, register

_HOST = "https://www.seagm.com"
_DEFAULT_LANG = "zh-cn"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

#: 一个面额块：从 ``data-sku="N"`` 到下一个块 / 订阅框 / label 结束
_SKU_BLOCK_RE = re.compile(
    r'<div class="SKU_type" data-sku="(\d+)"[^>]*>(.*?)'
    r'(?=<div class="SKU_type"|<div class="SKU_notification"|</label>)',
    re.S,
)
_SKU_NAME_RE = re.compile(r'<div class="sku">\s*<span>(.*?)</span>', re.S)
_PRICE_DIV_RE = re.compile(r'<div class="price">(.*?)</div>', re.S)
_PRICE_DISCOUNT_RE = re.compile(r'<b class="price_discount">(.*?)</b>', re.S)
_PRICE_ORIGINAL_RE = re.compile(r'<b class="price_origional">(.*?)</b>', re.S)
_TITLE_RE = re.compile(r'<div class="name">\s*<h1>(.*?)</h1>', re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)")
#: 售罄标记（售罄 SKU 的 Mark 块），补货后消失
_STOCKOUT_MARK = 'class="stockout"'


def strip_tags(text: str) -> str:
    """去掉标签 + 解 HTML 实体 + 压空白。"""
    return " ".join(html_lib.unescape(_TAG_RE.sub(" ", text or "")).split())


def parse_number(text: str) -> float | None:
    """从 ``¥ 1,061.05`` 这类文案里取第一个数字（含千分位）。"""
    cleaned = strip_tags(text).replace(",", "")
    match = _NUMBER_RE.search(cleaned)
    return parse_float(match.group(1)) if match else None


def product_url(symbol: str, lang: str = _DEFAULT_LANG) -> str:
    """symbol（URL 或 slug）→ 规范化商品页 URL（request 用，同时作推送跳转）。"""
    text = symbol.strip()
    if not text:
        raise SourceError("seagm symbol 必须是非空商品页链接或 slug")
    lang_seg = (lang or _DEFAULT_LANG).strip().strip("/") or _DEFAULT_LANG
    if text.startswith(("http://", "https://")):
        parts = urlsplit(text)
        if "seagm.com" not in parts.netloc.lower():
            raise SourceError(f"seagm symbol 需为 seagm.com 商品页链接，收到 {symbol!r}")
        segments = [seg for seg in parts.path.split("/") if seg]
        if len(segments) >= 2:  # /<lang>/<slug>
            lang_seg, slug = segments[0], segments[1]
        elif segments:
            slug = segments[0]
        else:
            raise SourceError(f"seagm 链接缺少商品 slug: {symbol!r}")
        return f"{_HOST}/{lang_seg}/{slug}"
    return f"{_HOST}/{lang_seg}/{text.lstrip('/')}"


def parse_title(page: str) -> str:
    match = _TITLE_RE.search(page)
    return strip_tags(match.group(1)) if match else ""


def parse_skus(page: str) -> list[dict[str, Any]]:
    """解析全部面额：``[{sku, name, price, original_price, in_stock}]``（纯函数）。"""
    items: list[dict[str, Any]] = []
    for match in _SKU_BLOCK_RE.finditer(page or ""):
        sku, block = match.group(1), match.group(2)
        name_match = _SKU_NAME_RE.search(block)
        price_html = _PRICE_DIV_RE.search(block)
        price: float | None = None
        original: float | None = None
        if price_html:
            inner = price_html.group(1)
            discount = _PRICE_DISCOUNT_RE.search(inner)
            orig = _PRICE_ORIGINAL_RE.search(inner)
            # 折扣时两段 b（price_origional + price_discount），实际售价取 discount
            price = parse_number(discount.group(1) if discount else inner)
            original = parse_number(orig.group(1)) if orig else None
        items.append(
            {
                "sku": sku,
                "name": strip_tags(name_match.group(1)) if name_match else "",
                "price": price,
                "original_price": original,
                "in_stock": _STOCKOUT_MARK not in block,
            }
        )
    return items


def summarize_text(items: list[dict[str, Any]], available: list[dict[str, Any]]) -> str:
    """一句话状态文案（推送/仪表盘展示用）。"""
    if not available:
        return f"全部售罄（{len(items)} 个面额）"

    def label(item: dict[str, Any]) -> str:
        price = item.get("price")
        suffix = f" ¥{price:.2f}" if isinstance(price, (int, float)) else ""
        return f"{item.get('name') or item.get('sku')}{suffix}"

    names = "、".join(label(item) for item in available[:3])
    more = f" 等 {len(available)} 个面额" if len(available) > 3 else ""
    return f"有货：{names}{more}"


@register
class SeagmSource(SourceAdapter):
    name = "seagm"
    category = "礼品卡库存"
    kind = "stock"
    stock_unit = "面额"
    symbol_label = "商品链接或 slug"
    hint = "支持 SEAGM 商品页链接或路径末段。按有货面额数监控，可添加补货、售罄通知。"
    description = "SEAGM·礼品卡库存（symbol 填商品页链接或 slug，有货面额数为 0 即售罄）"
    homepage = "https://www.seagm.com"
    known_symbols: ClassVar[dict[str, str]] = {
        "apple-gift-card-us": "Apple 礼品卡（美国）",
        "itunes-gift-card-japan": "iTunes 礼品卡（日本）",
    }

    async def fetch(self, symbol: str, extra: dict[str, Any] | None = None) -> Quote:
        extra = extra or {}
        lang = str(extra.get("lang") or _DEFAULT_LANG)
        url = product_url(symbol, lang)

        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                resp = await client.get(
                    url,
                    headers={
                        "User-Agent": _USER_AGENT,
                        "Accept": "text/html,application/xhtml+xml",
                        "Accept-Language": "zh-CN,zh;q=0.9",
                    },
                )
        except httpx.HTTPError as exc:
            raise SourceError(f"seagm 网络错误: {exc}") from exc

        if resp.status_code != 200:
            raise SourceError(f"seagm HTTP {resp.status_code}（商品 slug 是否有效？{url}）")
        page = resp.text or ""
        items = parse_skus(page)
        if not items:
            raise SourceError(
                f"seagm 页面里没有面额列表：{url}（slug 无效或被 Cloudflare 挑战页拦截）"
            )

        available = [item for item in items if item["in_stock"]]
        title = parse_title(page) or symbol
        extra_out: dict[str, Any] = {
            "kind": self.kind,
            "url": url,
            "in_stock": bool(available),
            "stock_count": len(available),
            "sku_total": len(items),
            "summary": summarize_text(items, available),
            "items": [
                {
                    "name": item["name"] or item["sku"],
                    "price": item.get("price"),
                    "original_price": item.get("original_price"),
                }
                for item in available[:12]
            ],
            "sold_out": [item["name"] or item["sku"] for item in items if not item["in_stock"]][:12],
        }
        return Quote(
            symbol=symbol,
            name=title[:60],
            last=float(len(available)),
            time=now_str(),
            unit="",  # 非价格标的，单位留空
            extra=extra_out,
        )


__all__ = [
    "SeagmSource",
    "parse_number",
    "parse_skus",
    "parse_title",
    "product_url",
    "strip_tags",
    "summarize_text",
]
