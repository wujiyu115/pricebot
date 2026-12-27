# PriceBot

国内金价监控推送系统 —— 上金所 **AU9999 / 黄金T+D** 实时监控、规则告警、Bark 推送。

## 功能

- **实时行情**：新浪财经行情源（上金所现货/延期，含买卖盘），上金所官网日K源（历史走势/收盘监控）
- **规则告警**：上/下穿阈值、窗口涨跌幅%、窗口涨跌额；连续确认防抖 + 冷却时间
- **非价格监控（库存类）**：礼品卡「补货 / 售罄」边沿触发通知（`stock_in` / `stock_out` 规则），
  标的值为**有货面额数**（0 = 全部售罄），状态翻转才推一次
- **推送渠道**：Bark（iOS，优先）/ **Ntfy（开源 APP 弹窗，Android 首选）** / Telegram / 飞书 / **钉钉 / 企业微信机器人（备选）** / 通用 Webhook、Telegram、飞书、钉钉、通用 Webhook，支持渠道级测试推送
- **数据源可动态扩展**：
  - 适配器注册表（`app/core/sources/`），新增数据源 = 新模块 + `@register`
  - `generic_http` 通用源：JSONPath / 正则提取，**免代码**接入任意价格接口
- **WebUI**：仪表盘（金价卡片 + 90 日走势 + 最近告警）、标的管理、规则管理、渠道管理、系统设置
- **配置两层**：默认层（镜像内）+ 用户稀疏覆盖层（`config/user_settings.json`），乐观锁并发写

## 快速开始

```bash
# 本地开发
pip install -r requirements.txt
python main.py --host 0.0.0.0 --port 6106

# 前端
cd frontend && bun install && bun run build   # 产物由后端伺服

# Docker
docker run -d --name pricebot -p 6106:6106 \
  -v ./config:/app/config -v ./data:/app/data \
  wujiyu115/pricebot:latest
```

打开 `http://127.0.0.1:6106`，在「推送渠道」页配置 Bark 设备 Key 并启用，在「告警规则」页添加规则即可。

## 监控标的（默认）

| 标的 | 数据源 | 代码 |
| --- | --- | --- |
| 上金所黄金9999 | sina | `SGE_AU9999` |
| 上金所黄金T+D | sina | `SGE_AUTD` |
| A股股票/指数 | sina_stock | `sh600519` / `sz000001` / `sh000001`(上证指数) |
| 商品期货主力连续 | sina_futures | `SC0`(原油) / `RB0`(螺纹) / `CU0`(铜) / `I0`(铁矿) / `AU0`(沪金) |
| 加密货币（技术演示） | binance | `BTCUSDT` / `ETHUSDT` / `SOLUSDT` |
| 电商商品售价 | generic_http | 任意服务端渲染价格的商品页/价格 API（URL + JSONPath/正则） |
| 电商商品历史价（慢慢买） | manmanbuy | 商品链接（如 `https://item.jd.com/100012043978.html`）或慢慢买商品 id |
| 什么值得买好价 | smzdm | 商品关键词（如 `action6`） |
| 礼品卡库存（Pockyt Shop） | pockyt | 礼品卡品牌名（如 `Apple Gift Card` / `Amazon US`） |
| 礼品卡库存（SEAGM） | seagm | 商品页链接或 slug（如 `apple-gift-card-us`） |

加密货币走 Binance 官方只读公共镜像（data-api.binance.vision），7x24 交易、涨跌幅按 24h 开盘基准。

**电商商品监控**（generic_http 源，WebUI 标的表单选择「通用 HTTP 数据源」后填 URL + 提取规则）：

```json
{
  "name": "Redmi 10X 4G",
  "source": "generic_http",
  "symbol": "MI_10000229",
  "interval_seconds": 600,
  "extra": {
    "url": "https://www.mi.com/buy/detail?product_id=10000229",
    "regex": "\"price\":\"([0-9.]+)\""
  }
}
```

- JSON 接口填 `json_path`（如 `data.price`），HTML/文本填 `regex`（第一个捕获组），支持自定义 headers（带 Cookie 调用三方价格接口）
- 实测可用：小米商城（服务端渲染、价格未混淆）；**京东/淘宝商品页价格由 JS 登录后加载且服务端混淆**（`"price":"4??"`），不支持直接抓取——请改用带 Cookie 的价格接口或三方比价 API

**电商商品历史价**（manmanbuy 源，免签名直连慢慢买历史价格接口）：

```json
{
  "name": "茅台飞天 500ml",
  "source": "manmanbuy",
  "symbol": "https://item.jd.com/100012043978.html",
  "interval_seconds": 600,
  "extra": { "price_field": "price", "window_days": 90 }
}
```

- `symbol` 填商品链接（京东/天猫/慢慢买自身页面）或纯数字慢慢买商品 id
- 返回：当前价（`last`）、窗口内最低/最高（`low`/`high`）、涨跌幅基准（`prev_close`，取曲线倒数第二天）
  ——历史最低在 `extra.hist_low` + `extra.hist_low_date`，价位文案在 `extra.status`（如「30天最低」）
- `extra.price_field`：`price`（默认，标价 `spmoney`）| `final`（到手价，含满减/券）
- `extra.window_days`：`low`/`high` 的统计窗口天数，默认 90，`0` = 全历史
- 逆向细节（免签通道为何可用、哪些主机已下线）见 `scripts/manmanbuy_reverse_notes.md`
- 逆向细节（免签通道为何可用、哪些主机已下线）见 `scripts/manmanbuy_reverse_notes.md`

**礼品卡补货监控**（pockyt / seagm 源，**非价格监控**——关注「有没有货」）：

```json
{
  "name": "Pockyt 苹果礼品卡",
  "source": "pockyt",
  "symbol": "Apple Gift Card",
  "interval_seconds": 300,
  "extra": {}
}
```

- 两个源都返回**有货面额数**（`last`，0 = 全部售罄）与 `extra.in_stock` / `stock_count` / `sku_total` /
  `summary` / `items`（有货面额 + 售价）/ `sold_out` / `url`
- 配对规则类型：`stock_in`（补货通知，无货→有货）+ `stock_out`（售罄通知，有货→无货），
  **边沿触发**：状态持续期间不重复推送（价格规则才是按冷却周期复发）；无需阈值
- pockyt：`symbol` 填品牌名（店铺页 `shop.pockyt.io/goods/<品牌>/all`），可选 `extra.product_name` /
  `region` / `merchant`；接口 `GET shop.pockyt.io/v1/gc/h/{merchant}/products?brand=...`（免登录免签名），
  库存看 `sub_status` 是否含 `out_of_stock`
- seagm：`symbol` 填商品页链接或 slug（页面 `seagm.com/zh-cn/<slug>`），可选 `extra.lang`；
  服务端渲染 HTML，售罄面额带 `<div class="Mark"><span class="stockout">` 标记，**标记消失 = 补货**
- 轮询建议 ≥ 120s（SEAGM 单页 ~200KB）；礼品卡页面无频率限制实测，但仍别打太密

A股代码规则：`sh`/`sz`/`bj` + 6 位数字；指数 `sh000xxx`/`sz399xxx`（单位:点）。涨跌幅按昨收自动计算。
期货代码规则：品种 + 0（主力连续），如 `SC0`/`RB0`/`CU0`/`HC0`/`J0`/`M0`/`TA0`/`AU0`/`AG0`；涨跌幅按昨结算计算；单位按品种映射（原油=元/桶、金=元/克、银=元/千克、其余=元/吨，可用标的 extra.unit 覆盖）。

## Codex 总重置及 Plus 重置提醒

Unraid 的 User Scripts 任务 `PriceBot-Codex` 每 5 分钟查询一次 [AI Reset Alert](https://airesetalert.com/) 的 `/api/events`。关注 Codex 面向所有付费用户、所有用户或 Plus 用户的额度重置。仅限 Plus 的通知单独标明「Plus 重置」，不推送重置卡和额度政策。首次运行跳过历史完成记录，监控范围变化时会重新检查当前预告并保留已有去重记录。预告和发放中合并提醒一次，网站标记完成时再提醒一次。

任务复用 PriceBot 已启用的 Bark 和 ntfy。脚本首次运行后，「监控标的」顶部的「事件监控」显示最近检查时间和状态，可点击「查看告警历史」筛选 Codex 通知。任务仍在 Unraid 的 User Scripts 暂停或恢复，不参与价格简报。每次检查（含 304）都会更新 `data/event_monitors/codex.json`，超过两个检查周期未更新时显示「检查超时」。`/app/data/codex_reset.json` 保存事件编号、各渠道进度和 ETag，清空告警记录不会重发。更新脚本时，将 `scripts/codex_reset.py` 复制到 NAS 的 PriceBot 应用数据目录下的 `scripts/`，保留现有状态文件。

```bash
#!/bin/bash
#arrayStarted=true
#clearLog=true
exec /usr/bin/flock -n /run/pricebot-codex.lock /usr/bin/docker exec -i -w /app pricebot python - \
  < /mnt/user/appdata/pricebot/scripts/codex_reset.py
```

## 项目结构

```
app/
├── core/
│   ├── config/     # 两层配置（layering 纯函数 + ConfigManager）
│   ├── sources/    # 数据源适配器注册表（sina / sina_stock / sina_futures / sge_daily / binance / smzdm / manmanbuy / pockyt / seagm / generic_http）
│   ├── monitor/    # 引擎、规则求值、SQLite 存储、交易时段、后台 loop
│   └── notify/     # 推送渠道适配器（bark / telegram / feishu / dingtalk / webhook）
├── server/         # FastAPI 路由 + SPA 挂载
└── models/         # pydantic schemas
frontend/           # React 18 + Vite + Tailwind + Radix UI
config/             # default_settings.json（默认层，进 git）
data/               # targets/rules SQLite（运行数据，持久卷）
tests/              # pytest（规则纯函数 / fake 网络层 / API 端到端）
```

## 开发

```bash
python3 -m pytest tests/ -q     # 82 个用例
python3 -m ruff check app/ tests/
cd frontend && ./node_modules/.bin/tsc --noEmit -p tsconfig.json
```

## License

MIT
