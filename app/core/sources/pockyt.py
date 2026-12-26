"""Pockyt Shop·礼品卡「库存」数据源（非价格监控）。

symbol 语义与其他源不同：这里 symbol 是**礼品卡品牌名**（如
``Apple Gift Card``），对应店铺页
``https://shop.pockyt.io/goods/<品牌>/all``。返回该品牌下**有货的面额数量**
（``Quote.last`` = 有货 SKU 数，0 表示全部售罄），用于「补货就通知」。

**接口**（2026-10 实测，PC 站是 Vue SPA，页面本身无数据）::

    GET https://shop.pockyt.io/v1/gc/h/{merchant}/products?brand=<品牌>
    → {"ret_code":"SUCCEEDED","ret_msg":"success","result":[{...}]}

`/static/index-*.js` 里硬编码的商户号 ``8ILXWsvC``（``YsA``），无需登录、
无签名、无 Cookie；``brand`` 参数服务端做品牌过滤（``product_name`` 走的是
关键词搜索语义，这里只在本地做子串过滤，避免语义混淆）。
分页参数 ``size/page`` 实测对结果无效（一次返回该品牌全部商品），不翻页。

单个商品的关键字段::

    {"product_no":"9WLYdh2","product_name":"Apple Gift Card",
     "brand_name":"Apple Gift Card","brand":"Apple Gift Card",
     "mini_amount":"2","max_amount":"500","currency":"USD","region":"US",
     "sub_status":"out_of_stock,unionpay_disabled","discount":"0"}

库存判定：``sub_status`` 是逗号分隔的状态标签集合，**含 ``out_of_stock``
即无货**（在售商品只含 ``unionpay_disabled`` / ``wechat_pay_disabled`` 等
支付方式标签）。商品没有单价字段，只有面额区间。

extra 可选项::

    {
      "product_name": "Apple",   # 本地按商品名子串过滤（不传 = 整个品牌）
      "region": "US",            # 本地按 region 过滤（US/HK/...）
      "merchant": "8ILXWsvC",    # 商户号（默认值取自 PC 站 JS，一般不用改）
    }

店铺页是静态资源 + 公共接口，实测无频率限制，仍建议轮询间隔 >= 60s。
"""

from __future__ import annotations

from typing import Any, ClassVar
from urllib.parse import quote as urlquote

import httpx

from .base import Quote, SourceAdapter, SourceError, now_str, parse_float, register

# ---- 常量（2026-10 实测） ----
_HOST = "https://shop.pockyt.io"
_API_PATH = "/v1/gc/h/{merchant}/products"
#: PC 站 JS 里的商户号（``YsA``，非洲区绑定账户走 ``FsA``，普通商品用前者）
_DEFAULT_MERCHANT = "8ILXWsvC"
#: sub_status 里的无货标签
_OUT_OF_STOCK_TAG = "out_of_stock"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def brand_url(brand: str) -> str:
    """品牌店铺页（给人看的链接，用于推送跳转）。"""
    return f"{_HOST}/goods/{urlquote(brand.strip(), safe='')}/all"


def is_out_of_stock(product: dict[str, Any]) -> bool:
    """``sub_status`` 含 ``out_of_stock`` 即无货（在售只含支付方式标签）。"""
    return _OUT_OF_STOCK_TAG in str(product.get("sub_status") or "")


def denomination(product: dict[str, Any]) -> str:
    """面额文案：``2–500 USD`` / ``10 USD``（面额区间 + 币种）。"""
    mini = parse_float(product.get("mini_amount"))
    maxi = parse_float(product.get("max_amount"))
    currency = str(product.get("currency") or "").strip()
    if mini is None:
        return currency
    if maxi is None or maxi == mini:
        label = f"{mini:g}"
    else:
        label = f"{mini:g}–{maxi:g}"
    return f"{label} {currency}".strip()


def parse_products(payload: Any) -> list[dict[str, Any]]:
    """把上游 ``result`` 归一化成商品列表（纯函数，便于单测）。"""
    if not isinstance(payload, dict):
        return []
    result = payload.get("result")
    if not isinstance(result, list):
        return []
    items: list[dict[str, Any]] = []
    for raw in result:
        if not isinstance(raw, dict):
            continue
        items.append(
            {
                "product_no": str(raw.get("product_no") or ""),
                "name": str(raw.get("product_name") or ""),
                "brand": str(raw.get("brand") or raw.get("brand_name") or ""),
                "denomination": denomination(raw),
                "currency": str(raw.get("currency") or ""),
                "region": str(raw.get("region") or ""),
                "in_stock": not is_out_of_stock(raw),
                "sub_status": str(raw.get("sub_status") or ""),
                "discount": parse_float(raw.get("discount")),
            }
        )
    return items


def filter_items(
    items: list[dict[str, Any]],
    product_name: str = "",
    region: str = "",
) -> list[dict[str, Any]]:
    """本地过滤：商品名子串（大小写不敏感）+ region 精确匹配。"""
    name_key = product_name.strip().lower()
    region_key = region.strip().upper()
    out = []
    for item in items:
        if name_key and name_key not in str(item.get("name") or "").lower():
            continue
        if region_key and str(item.get("region") or "").upper() != region_key:
            continue
        out.append(item)
    return out


def stock_summary(items: list[dict[str, Any]]) -> tuple[bool, list[dict[str, Any]]]:
    """(是否有货, 有货商品列表)。空列表视为无货。"""
    available = [item for item in items if item.get("in_stock")]
    return bool(available), available


def summarize_text(items: list[dict[str, Any]], available: list[dict[str, Any]]) -> str:
    """一句话状态文案（推送/仪表盘展示用）。"""
    if not available:
        return f"全部售罄（{len(items)} 个面额）"
    names = "、".join(
        "_".join(x for x in (item["name"], item["denomination"]) if x) for item in available[:4]
    )
    more = f" 等 {len(available)} 个面额" if len(available) > 4 else ""
    return f"有货：{names}{more}"


@register
class PockytSource(SourceAdapter):
    name = "pockyt"
    category = "礼品卡库存"
    kind = "stock"
    stock_unit = "面额"
    symbol_label = "礼品卡品牌名"
    hint = "填写完整品牌名。按有货面额数监控，可添加补货、售罄通知。"
    extra_fields = (
        {"key": "product_name", "label": "商品名筛选", "placeholder": "可选，匹配商品名中的文字"},
        {"key": "region", "label": "地区", "placeholder": "可选，如 US"},
    )
    description = "Pockyt Shop·礼品卡库存（symbol 填品牌名，有货数量为 0 即售罄）"
    homepage = "https://shop.pockyt.io"
    known_symbols: ClassVar[dict[str, str]] = {
        "Apple Gift Card": "苹果礼品卡（美国，多面额）",
        "Amazon US": "亚马逊礼品卡（美国）",
        "Best Buy": "百思买礼品卡（美国）",
    }

    async def fetch(self, symbol: str, extra: dict[str, Any] | None = None) -> Quote:
        extra = extra or {}
        brand = symbol.strip()
        if not brand:
            raise SourceError("pockyt symbol 必须是非空礼品卡品牌名（如 Apple Gift Card）")
        merchant = str(extra.get("merchant") or _DEFAULT_MERCHANT).strip() or _DEFAULT_MERCHANT
        url = f"{_HOST}{_API_PATH.format(merchant=merchant)}"

        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                resp = await client.get(
                    url,
                    params={"brand": brand},
                    headers={
                        "User-Agent": _USER_AGENT,
                        "Accept": "application/json",
                        "Referer": brand_url(brand),
                    },
                )
        except httpx.HTTPError as exc:
            raise SourceError(f"pockyt 网络错误: {exc}") from exc

        if resp.status_code != 200:
            raise SourceError(f"pockyt HTTP {resp.status_code}")
        try:
            payload = resp.json()
        except ValueError as exc:
            raise SourceError("pockyt 响应非 JSON") from exc
        if not isinstance(payload, dict):
            raise SourceError("pockyt 响应结构异常")
        if str(payload.get("ret_code") or "") != "SUCCEEDED":
            raise SourceError(
                f"pockyt 业务错误 ret_code={payload.get('ret_code')!r} ret_msg={payload.get('ret_msg')!r}"
            )

        items = filter_items(
            parse_products(payload),
            product_name=str(extra.get("product_name") or ""),
            region=str(extra.get("region") or ""),
        )
        if not items:
            raise SourceError(f"pockyt 未找到匹配商品：品牌 {brand!r}（检查品牌名/过滤条件）")

        in_stock, available = stock_summary(items)
        display_name = brand or str(items[0].get("name") or "")
        extra_out: dict[str, Any] = {
            "kind": self.kind,
            "url": brand_url(brand),
            "brand": brand,
            "in_stock": in_stock,
            "stock_count": len(available),
            "sku_total": len(items),
            "summary": summarize_text(items, available),
            "items": [
                {"name": "_".join(x for x in (item["name"], item["denomination"]) if x)}
                for item in available[:12]
            ],
            "sold_out": [
                "_".join(x for x in (item["name"], item["denomination"]) if x)
                for item in items
                if not item["in_stock"]
            ][:12],
        }
        return Quote(
            symbol=symbol,
            name=display_name[:60],
            last=float(len(available)),
            time=now_str(),
            unit="",  # 非价格标的，单位留空
            extra=extra_out,
        )


__all__ = [
    "PockytSource",
    "brand_url",
    "denomination",
    "filter_items",
    "is_out_of_stock",
    "parse_products",
    "stock_summary",
    "summarize_text",
]
