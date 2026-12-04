"""Pockyt 礼品卡库存源单测（解析纯函数 + MockTransport 网络层 + 实测响应 fixture）。

覆盖：
- ``sub_status`` 里的 ``out_of_stock`` 判定（在售只含支付方式标签）
- 面额文案 / 本地过滤（product_name、region）/ 状态摘要
- 全部售罄时也返回有效报价（last=0），业务错误/空结果才是失败
"""

from __future__ import annotations

import httpx
import pytest

import app.core.sources.pockyt as pockyt_mod
from app.core.sources.base import SourceError
from app.core.sources.pockyt import (
    PockytSource,
    brand_url,
    denomination,
    filter_items,
    is_out_of_stock,
    parse_products,
    stock_summary,
    summarize_text,
)

#: 2026-10 实测 `products?brand=Apple Gift Card` 响应（8 个面额全售罄，节选 4 条）
_APPLE_OUT_OF_STOCK = {
    "ret_code": "SUCCEEDED",
    "ret_msg": "success",
    "result": [
        {
            "product_no": "9WLYdh2",
            "max_amount": "500",
            "mini_amount": "2",
            "currency": "USD",
            "region": "US",
            "product_name": "Apple Gift Card",
            "brand_name": "Apple Gift Card",
            "brand": "Apple Gift Card",
            "sub_status": "out_of_stock,unionpay_disabled",
            "discount": "0",
        },
        {
            "product_no": "mYVELE1",
            "max_amount": "10",
            "mini_amount": "10",
            "currency": "USD",
            "region": "US",
            "product_name": "Apple Gift Card",
            "brand_name": "Apple Gift Card",
            "brand": "Apple Gift Card",
            "sub_status": "out_of_stock,unionpay_disabled",
            "discount": "0",
        },
    ],
}

#: 在售商品（Papa John's 实测）：sub_status 只有支付方式标签
_IN_STOCK = {
    "ret_code": "SUCCEEDED",
    "ret_msg": "success",
    "result": [
        {
            "product_no": "YB6raMm",
            "mini_amount": "5",
            "max_amount": "500",
            "currency": "USD",
            "region": "US",
            "product_name": "Papa John's",
            "brand": "Papa John's",
            "sub_status": "unionpay_disabled",
            "discount": "0",
        }
    ],
}


@pytest.fixture
def mock_transport(monkeypatch):
    def install(handler) -> None:
        real_client = httpx.AsyncClient

        def patched_client(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            return real_client(*args, **kwargs)

        monkeypatch.setattr(pockyt_mod.httpx, "AsyncClient", patched_client)

    return install


class TestParsing:
    def test_out_of_stock_flag(self):
        assert is_out_of_stock({"sub_status": "out_of_stock,unionpay_disabled"}) is True
        assert is_out_of_stock({"sub_status": "unionpay_disabled"}) is False
        assert is_out_of_stock({"sub_status": "wechat_pay_disabled,unionpay_disabled"}) is False
        assert is_out_of_stock({}) is False

    def test_denomination_range_and_single(self):
        assert denomination({"mini_amount": "2", "max_amount": "500", "currency": "USD"}) == "2–500 USD"
        assert denomination({"mini_amount": "10", "max_amount": "10", "currency": "USD"}) == "10 USD"
        assert denomination({}) == ""

    def test_parse_products_normalizes(self):
        items = parse_products(_APPLE_OUT_OF_STOCK)
        assert len(items) == 2
        assert items[0]["product_no"] == "9WLYdh2"
        assert items[0]["name"] == "Apple Gift Card"
        assert items[0]["denomination"] == "2–500 USD"
        assert items[0]["in_stock"] is False

    def test_parse_products_rejects_bad_shapes(self):
        assert parse_products(None) == []
        assert parse_products({"result": "oops"}) == []

    def test_filter_items(self):
        items = parse_products(_APPLE_OUT_OF_STOCK)
        assert len(filter_items(items)) == 2
        assert len(filter_items(items, product_name="gift card")) == 2  # 大小写不敏感
        assert filter_items(items, product_name="amazon") == []
        assert len(filter_items(items, region="us")) == 2
        assert filter_items(items, region="HK") == []

    def test_stock_summary_and_text(self):
        items = parse_products(_APPLE_OUT_OF_STOCK)
        in_stock, available = stock_summary(items)
        assert in_stock is False and available == []
        assert summarize_text(items, available) == "全部售罄（2 个面额）"

        in_stock_items = parse_products(_IN_STOCK)
        in_stock, available = stock_summary(in_stock_items)
        assert in_stock is True
        assert summarize_text(in_stock_items, available).startswith("有货：Papa John's_5–500 USD")

    def test_brand_url_encodes_spaces(self):
        assert brand_url("Apple Gift Card") == "https://shop.pockyt.io/goods/Apple%20Gift%20Card/all"


class TestFetch:
    async def test_all_sold_out_still_returns_quote(self, mock_transport):
        mock_transport(lambda request: httpx.Response(200, json=_APPLE_OUT_OF_STOCK))
        quote = await PockytSource(timeout=5).fetch("Apple Gift Card")
        assert quote.last == 0.0
        assert quote.unit == ""
        assert quote.extra["kind"] == "stock"
        assert quote.extra["in_stock"] is False
        assert quote.extra["sku_total"] == 2
        assert quote.extra["url"] == "https://shop.pockyt.io/goods/Apple%20Gift%20Card/all"

    async def test_in_stock_sets_count(self, mock_transport):
        mock_transport(lambda request: httpx.Response(200, json=_IN_STOCK))
        quote = await PockytSource(timeout=5).fetch("Papa John's")
        assert quote.last == 1.0
        assert quote.extra["in_stock"] is True
        assert quote.extra["items"] == [{"name": "Papa John's_5–500 USD"}]

    async def test_brand_param_sent(self, mock_transport):
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json=_IN_STOCK)

        mock_transport(handler)
        await PockytSource(timeout=5).fetch("Apple Gift Card")
        assert "brand=Apple+Gift+Card" in seen["url"] or "brand=Apple%20Gift%20Card" in seen["url"]
        assert "/v1/gc/h/8ILXWsvC/products" in seen["url"]

    async def test_merchant_override(self, mock_transport):
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json=_IN_STOCK)

        mock_transport(handler)
        await PockytSource(timeout=5).fetch("Papa John's", {"merchant": "MujnHqRk"})
        assert "/v1/gc/h/MujnHqRk/products" in seen["url"]

    async def test_business_error_raises(self, mock_transport):
        mock_transport(
            lambda request: httpx.Response(200, json={"ret_code": "FAILED", "ret_msg": "bad brand"})
        )
        with pytest.raises(SourceError, match=r"business|业务错误"):
            await PockytSource(timeout=5).fetch("Nope")

    async def test_empty_result_raises(self, mock_transport):
        mock_transport(lambda request: httpx.Response(200, json={"ret_code": "SUCCEEDED", "result": []}))
        with pytest.raises(SourceError, match="未找到匹配商品"):
            await PockytSource(timeout=5).fetch("不存在的品牌")

    async def test_http_error_raises(self, mock_transport):
        mock_transport(lambda request: httpx.Response(502))
        with pytest.raises(SourceError, match="HTTP 502"):
            await PockytSource(timeout=5).fetch("Apple Gift Card")

    async def test_empty_symbol_raises(self):
        with pytest.raises(SourceError, match="非空"):
            await PockytSource(timeout=5).fetch("  ")
