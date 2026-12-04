"""SEAGM 礼品卡库存源单测（HTML 解析纯函数 + MockTransport 网络层）。

页面结构 fixture 直接取自 2026-10 实测（Apple 礼品卡美国全售罄 /
iTunes 礼品卡日本在售且有折扣价）。售罄信号是 SKU 块里的
``class="stockout"`` 标记（同时 ``<input disabled>`` + 订阅框）。
"""

from __future__ import annotations

import httpx
import pytest

import app.core.sources.seagm as seagm_mod
from app.core.sources.base import SourceError
from app.core.sources.seagm import (
    SeagmSource,
    parse_number,
    parse_skus,
    parse_title,
    product_url,
    strip_tags,
    summarize_text,
)

#: 三个面额：1 个售罄 + 2 个在售（其中一个带折扣价），markup 与线上一致（缩进已压）
_PAGE = """
<div class="name"><h1>Apple 礼品卡(美国)</h1></div>
<div id="SKU_list"><div id="cardType">
<label>
<input type="radio" name="cardType" value="12068" disabled>
<div class="SKU_type" data-sku="12068" ga-enecommerce="productbuy&&1197-12068">
<div class="T">
<div class="sku">
<span>Apple 礼品卡 2 美金 (美国)</span>
</div>
<div class="Mark"><span class="stockout">售罄</span></div>
</div>
<div class="C">
<div class="price"><b>¥ 14.35</b></div>
</div>
</div>
<div class="SKU_notification get-target-request" icon="notifications_none"
data-href="/zh-cn/restock_notify?product_id=12068">
<span>当有货时通知我</span>
</div>
</label>
<label>
<input type="radio" name="cardType" value="25609" checked>
<div class="SKU_type" data-sku="25609" ga-enecommerce="productbuy&&220-25609">
<div class="T">
<div class="sku">
<span>iTunes 礼品卡 100 日元 (日本)</span>
</div>
</div>
<div class="C">
<div class="price"><b>¥ 5.05</b></div>
</div>
</div>
</label>
<label>
<input type="radio" name="cardType" value="24971" >
<div class="SKU_type" data-sku="24971" ga-enecommerce="productbuy&&220-24971">
<div class="T">
<div class="sku">
<span>iTunes 礼品卡 200 日元 (日本)</span>
</div>
</div>
<div class="C">
<div class="price"><b class="price_origional">¥ 9.68</b><b class="price_discount">¥ 9.49</b></div>
</div>
</div>
</label>
</div></div>
"""


@pytest.fixture
def mock_transport(monkeypatch):
    def install(handler) -> None:
        real_client = httpx.AsyncClient

        def patched_client(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            return real_client(*args, **kwargs)

        monkeypatch.setattr(seagm_mod.httpx, "AsyncClient", patched_client)

    return install


class TestProductUrl:
    def test_slug(self):
        assert product_url("apple-gift-card-us") == "https://www.seagm.com/zh-cn/apple-gift-card-us"

    def test_full_url_drops_query(self):
        # 用户给的链接带 ?ps=Search-Results:Related-cards 跟踪参数
        url = "https://www.seagm.com/zh-cn/apple-gift-card-us?ps=Search-Results:Related-cards"
        assert product_url(url) == "https://www.seagm.com/zh-cn/apple-gift-card-us"

    def test_lang_override(self):
        assert product_url("apple-gift-card-us", "en-us") == "https://www.seagm.com/en-us/apple-gift-card-us"

    def test_other_host_rejected(self):
        with pytest.raises(SourceError, match=r"seagm\.com"):
            product_url("https://www.example.com/zh-cn/apple-gift-card-us")

    def test_empty_rejected(self):
        with pytest.raises(SourceError, match="非空"):
            product_url("   ")


class TestParseSkus:
    def test_stockout_and_in_stock(self):
        items = parse_skus(_PAGE)
        assert [i["sku"] for i in items] == ["12068", "25609", "24971"]
        assert [i["in_stock"] for i in items] == [False, True, True]
        assert items[0]["name"] == "Apple 礼品卡 2 美金 (美国)"
        assert items[0]["price"] == pytest.approx(14.35)

    def test_discount_price_preferred(self):
        item = parse_skus(_PAGE)[2]
        assert item["price"] == pytest.approx(9.49)  # price_discount
        assert item["original_price"] == pytest.approx(9.68)  # price_origional

    def test_empty_page(self):
        assert parse_skus("") == []
        assert parse_skus("<html><body>Cloudflare</body></html>") == []

    def test_title(self):
        assert parse_title(_PAGE) == "Apple 礼品卡(美国)"
        assert parse_title("<html></html>") == ""

    def test_number_parsing(self):
        assert parse_number("¥ 1,061.05") == pytest.approx(1061.05)
        assert parse_number("no digits") is None
        assert strip_tags("<b>¥ 5.05</b>") == "¥ 5.05"

    def test_summary_text(self):
        items = parse_skus(_PAGE)
        available = [i for i in items if i["in_stock"]]
        text = summarize_text(items, available)
        assert text.startswith("有货：iTunes 礼品卡 100 日元 (日本) ¥5.05")
        assert "¥9.49" in text
        assert summarize_text(items, []) == "全部售罄（3 个面额）"


class TestFetch:
    async def test_partially_in_stock(self, mock_transport):
        mock_transport(lambda request: httpx.Response(200, text=_PAGE))
        quote = await SeagmSource(timeout=5).fetch("apple-gift-card-us")
        assert quote.last == 2.0
        assert quote.name == "Apple 礼品卡(美国)"
        assert quote.unit == ""
        assert quote.extra["kind"] == "stock"
        assert quote.extra["in_stock"] is True
        assert quote.extra["sku_total"] == 3
        assert quote.extra["sold_out"] == ["Apple 礼品卡 2 美金 (美国)"]
        assert quote.extra["items"][1]["original_price"] == pytest.approx(9.68)
        assert quote.extra["url"] == "https://www.seagm.com/zh-cn/apple-gift-card-us"

    async def test_all_sold_out(self, mock_transport):
        page = _PAGE.replace(
            '<input type="radio" name="cardType" value="25609" checked>',
            '<input type="radio" name="cardType" value="25609" disabled>',
        ).replace(
            '<span>iTunes 礼品卡 100 日元 (日本)</span>',
            '<span>iTunes 礼品卡 100 日元 (日本)</span>'
            '\n<div class="Mark"><span class="stockout">售罄</span></div>',
        )
        page = page.replace(
            '<span>iTunes 礼品卡 200 日元 (日本)</span>',
            '<span>iTunes 礼品卡 200 日元 (日本)</span>'
            '\n<div class="Mark"><span class="stockout">售罄</span></div>',
        )
        mock_transport(lambda request: httpx.Response(200, text=page))
        quote = await SeagmSource(timeout=5).fetch("apple-gift-card-us")
        assert quote.last == 0.0
        assert quote.extra["in_stock"] is False

    async def test_page_without_skus_raises(self, mock_transport):
        mock_transport(lambda request: httpx.Response(200, text="<html>challenge</html>"))
        with pytest.raises(SourceError, match="没有面额列表"):
            await SeagmSource(timeout=5).fetch("no-such-card")

    async def test_http_error_raises(self, mock_transport):
        mock_transport(lambda request: httpx.Response(404))
        with pytest.raises(SourceError, match="HTTP 404"):
            await SeagmSource(timeout=5).fetch("no-such-card")
