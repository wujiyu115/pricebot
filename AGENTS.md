# AGENTS.md

## 项目概述

PriceBot：国内金价（上金所 AU9999 / 黄金T+D）监控推送系统。技术栈与同门 StreamCap 一致：FastAPI + 后台线程事件循环 + React18/Vite/Tailwind/Radix SPA（后端伺服 dist）。

## 验证层级（真实环境，禁止只跑类型检查就宣布完成）

1. **模块级**：`python3 -m pytest tests/ -q`（280 用例：规则求值/防抖状态机是纯函数、fake 网络层见 `tests/helpers.py`——FakeSource/FakeNotifier 注册表注入，不打真网）
2. **API 级**：`python3 main.py --port 6106` 起服务，curl 走真实 HTTP；错误路径也要测（不存在的 id → 404、未知 source → 422、settings 版本冲突 → 409）
3. **UI 级（前端改动必做）**：Playwright headless Chromium 走真实交互。chromium 可执行文件用 `~/.cache/ms-playwright/chromium-1234/chrome-linux64/chrome`（`launch(executable_path=...)`，包内要求的 headless_shell 版本不在缓存里）。参考脚本模式：`/tmp/pricebot_ui_test.py`（已跑通全链路：仪表盘渲染真实金价 → 规则对话框创建 → 触发告警 → 删除联动，原生 confirm 用 `page.on("dialog", ...)`）

### 已知可用的真实测试数据

- 新浪 `SGE_AU9999` / `SGE_AUTD` 夜盘长期有效；字段布局见 `app/core/sources/sina.py` 顶部注释（**2026-10 实测**：f11=最新价、f9/f10=买一/卖一、f5=昨收、f16=时间戳）
- 新浪 A股 `sh600519`/`sz000001`/`sh000001`(上证指数)：字段布局见 `app/core/sources/sina_stock.py` 顶部注释（f3=最新价、f2=昨收、f6/f7=买一/卖一、f8=成交量(股)、f9=成交额(元)）；指数买一/卖一为 0，适配器归一化为 None；sh000xxx/sz399xxx 系指数，单位=「点」；**港股 `hk00700`（hk+5位数字）与美股 `usaapl`（us+ticker）也走此源**：港股请求 `rt_hk00700` 前缀（f6=最新价、f3=昨收、f9/f10=买一/卖一、f11=成交额(港元)、f12=成交量(股)、f8=涨跌幅%、f17/f18=日期/时间且日期为 YYYY/MM/DD），单位「港元」；美股请求 `gb_aapl` 前缀（GBK，ticker 须去掉 smartbox 交易所后缀 .oq/.n/.am/.ps，gb_ 不接受带后缀；f1=最新价、f2=涨跌幅%、f4=涨跌额、f5=今开、f6=高、f7=低、f10=成交量，**昨收=f1-f4 推导，无买卖盘无成交额**，2026-10 与腾讯行情 `qt.gtimg.cn/q=usAAPL` 交叉对照验证），单位「美元」
- 股票名称/拼音搜索：`GET /api/targets/search?q=腾讯`（前端标的对话框内置，sina_stock 源展示）。上游是腾讯财经联想接口 `smartbox.gtimg.cn/s3/?v=2&q=<kw>&t=all`：响应 `v_hint="..."`，`^` 分隔记录、`~` 分隔字段（market~code~名称~拼音~类型），**名称是字面 `\uXXXX` 转义**（2026-10 hexdump 实测，非 GBK）；类型 GP-A=A股、GP=港股/美股正股、ZS=指数、QZ=权证、jj/KJ=基金；空结果返回 `v_hint="N"`；美股 code 带交易所后缀（aapl.oq/brk.b.n），解析时去掉后缀。解析器 `app/core/search.py::parse_smartbox`（纯函数，只留 sh/sz/bj GP-A/ZS + hk 5位数字 GP + us GP；美股按名称含 etf 过滤杠杆/期权 ETF——smartbox 美股全是 GP 类型无法按 type 区分）
- 电商商品价：京东/淘宝商品页价格服务端**掩码混淆**（2026-10 实测 `"price":"4??"` + 登录态由 JS 组装），服务端直抓不可行；小米商城 `www.mi.com/buy/detail?product_id=X` 服务端**同样已不可直抓**（2026-10 复测：价格不再明文内嵌，仅 headless Chrome 渲染后可从 `.price` 取到，测试例 product_id=50001315→「6999元起」）——需要无头浏览器渲染的电商标的暂无源支持，好价类监控走 smzdm 源
- 什么值得买好价（smzdm 源）：App v11.1.95 签名接口逆向复现（详见 `scripts/smzdm_reverse_notes.md`，PoC `scripts/smzdm_sign_poc.py`）。**默认走 App 搜索接口** `GET s-api.smzdm.com/sou/list_v10`（参数 keyword/limit/offset/search_tab=good_price/sid=毫秒+4位随机数，好价行 article_channel_type=="youhui"，字段 article_price/page_price(¥原价)/publish_date_lt(秒时间戳)/article_mall(字符串)）——任意关键词精确匹配且结果确定；`extra.mode="home"` 可切回首页推荐流（按 device_id 个性化轮换，冷门关键词基本不会出现，仅热门品类）。sign=参数排序拼接 `k=v&...&key=<KEY>` 去空格后 MD5 大写；KEY=`apr1$AwP!wRRT$gJ/q.X24poeBInlUJC`（liblib_zdm_key.so 内 0x215a0 明文）；公共参数 `f/v/weixin/time(13位ms)/basic_v/zhuanzai_ab` 入 query 且参与签名；device_id 等**走 Cookie 头**（32 位 hex，内容任意）。**MD5 是协议规定勿改 SHA**。symbol 语义是商品关键词（非代码），标题匹配做去空格+小写归一化（`action6` 命中「Action 6」）；返回最新好价（last=成交价、prev_close=原价去¥）
- 慢慢买商品历史价（manmanbuy 源）：APK `com.manmanbuy.bijia` 是爱加密壳 + React Native Hermes bundle（HBC v90，56,977 函数），用 hermes-dec 反编译（详见 `scripts/manmanbuy_reverse_notes.md`）。**关键结论：new-api 主机（`apapia-search-weblogic` 的 `/japi/*`）强制 token 校验返回 `{"code":10006,"msg":"token校验失败"}`，token 来自 native `libmmbKey.so` 设备指纹，不可复现；但旧 aspx 通道 `apapia-history-simple.manmanbuy.com/ChromeWidgetServices/WidgetServices.ashx` 校验被关闭**——只需表单 `methodName=getBiJiaInfo&p_url=<商品URL>`，无 sign/token/Cookie/Referer 要求。`apapia.manmanbuy.com` 与 `apapia-history.manmanbuy.com` 的同路径**已被 WAF 302 到 www.aliyun.com**，只剩 `-simple` 主机可用。响应 46 字段：`spmoney` 当前标价、`lowerPrice` 历史最低、`jiagequshi` 日线曲线（**字符串** `[Date.UTC(y,m,d),price,""]`，**月份 0-based**，同日多点保留最后）、`zk_scname` 商城、`currentPriceStatus` 价位状态。未收录商品返回 `spmoney:"0"` + 空 title + `lowerDate=/Date(-62135596800000-0000)/`（DateTime.MinValue）而非 4xx。同主机的 `getHistoryTrend` **被单独限流**（稳定 `code:7700` 访问太频繁），只用 `getBiJiaInfo`（连打 30 次无限流）。覆盖度实测 20/20（京东/天猫，慢慢买 web 好价流反查）；淘宝/天猫需已收录，拼多多基本不收录。symbol 语义是商品链接（或纯数字 bjid）；`extra.price_field="final"` 取到手价曲线、`window_days` 控制 low/high 窗口
- Binance 公共镜像 `data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT`：JSON 接口（非 GBK 串）；`api.binance.com` 主站及 OKX/CoinGecko 在本网络实测不可达（2026-10），镜像可达；Gate 备选 `api.gateio.ws/api/v4/spot/tickers`；CryptoCompare 已需 API key
- 新浪国内期货 主力连续（`SC0`/`RB0`/`CU0` 等，品种+0）：**必须 `nf_` 前缀请求**（`list=nf_SC0`），不带前缀的 28 字段旧格式返回的是 2024 年静态历史数据（已踩坑）；月份合约（SC2501）此接口不支持；nf_ 布局见 `app/core/sources/sina_futures.py` 顶部注释（f8=最新价、f10=昨结=涨跌幅基准、f6/f7=买一/卖一、f13=持仓、f14=成交量）；单位按品种映射（SC=元/桶、AU=元/克、AG=元/千克、其余缺省元/吨），target.extra["unit"] 可覆盖
- 上金所官网 `POST https://www.sge.com.cn/graph/Dailyhq`，form `instid=Au99.99`（注意 URL 编码：`Au(T+D)` 必须编码成 `Au%28T%2BD%29`，query string 里 `+` 会变空格）
- Pockyt Shop 礼品卡库存（pockyt 源，2026-12 实测）：PC 站是 Vue SPA（首页 3.4KB 空壳），数据走
  `GET https://shop.pockyt.io/v1/gc/h/8ILXWsvC/products?brand=<品牌>`——商户号 `8ILXWsvC` 硬编码在
  `/static/index-*.js`（变量 `YsA`），**免登录/免签名/无 Cookie**；品牌参数服务端过滤，`size/page` 实测无效
  （一次返回该品牌全部商品）。库存看 `sub_status`（逗号分隔标签）：含 `out_of_stock` 即无货，在售只含
  `unionpay_disabled`/`wechat_pay_disabled`。**接口只给面额区间不给价格**（`mini_amount`/`max_amount`）。
  品牌名要写全（`Amazon US` 能搜到，`Amazon Gift Card` 返回 `ret_code=FAILED, ret_msg="no records"`）；
  `/brands` 接口返回空列表，取品牌名只能从全量 `products` 响应里 `brand` 字段收集。
- SEAGM 礼品卡库存（seagm 源，2026-12 实测）：服务端渲染 HTML（单页 ~200KB，curl 直取，无 Cloudflare 挑战），
  每个面额一个 `<div class="SKU_type" data-sku="<id>">` 块；**售罄**面额块内有
  `<div class="Mark"><span class="stockout">售罄</span></div>`（同时 `<input disabled>` + `SKU_notification`
  订阅框），在售面额无此标记 → **标记消失即补货**。价格在 `<div class="price">` 里，折扣时两段
  `<b class="price_origional">` + `<b class="price_discount">`（取后者为实际售价）；价格带千分位（`¥ 1,061.05`）。
- SGE 交易时段参考 `app/core/monitor/trading_hours.py`（夜盘跨零点归属前一晚）；A股时段 `cn_stock`：9:15 集合竞价起 - 11:30 / 13:00-15:00；港股时段 `hk_stock`：9:30-12:00 / 13:00-16:00；美股时段 `us_stock`：北京时间 21:30-次日05:00（夏/冬令时并集，凌晨归属前一夜、周二~周六算交易）；期货时段 `cn_futures`：日盘 9:00-11:30/13:30-15:00 + 夜盘 21:00-02:30（品种并集，周五晚有夜盘→周六凌晨算交易，周日晚无夜盘→周一凌晨不算）

## 项目特有陷阱

- **非价格（库存类）监控**：Quote 体系是价格导向的，库存类标的约定用 **`last` = 有货面额数**
  （0 = 全部售罄）+ `unit=""` + `extra.kind="stock"`（另带 `in_stock`/`stock_count`/`sku_total`/`summary`/
  `items`/`sold_out`/`url`）。规则侧用 `stock_in` / `stock_out`（`STOCK_RULE_TYPES`），语义是
  **边沿触发**：同一轮「成立」期间只推一次（靠 `RuleState.episode_fired`），**不能用「上一轮也成立」判断**
  ——`confirm_count > 1` 时会卡在 pending 永不触发（已踩过）。价格规则不受影响，仍按 cooldown 复发。
  新增库存类 UI 展示（仪表盘/简报/告警文案）必须判 `quote.extra["kind"] == "stock"`，否则会把面额数量当价格印成 `0.00`。

- **轮询节奏漂移（2026-10 生产实测+修复）**：`_tick` 里 `now - last_poll >= interval` 是临界比较。若在 gather 内按各 fetch 启动先后**逐个**打 `last_poll`，快源与慢 0.x 秒的源在同一轮拿到的毫秒差，会让快源每轮恰好踩线通过、慢源差几十毫秒被挤掉一轮——**稳定漂移成 2 倍轮询间隔**（30s 配置下黄金 30s、期货/币 60s，采样数据：gold :15/:45 vs 慢源 :16 每分钟一次）。修复：`_tick` 用 tick 起点的**同一时间戳统一打点**全部 due 标的，`_poll_target` 不再打点（手动刷新 `refresh_now` 自己打）。回归测试见 `tests/test_engine.py::TestUnifiedTickStamps`（不变量：同一 tick 的 last_poll 集合去重后长度为 1）

- **跨 event loop**：监控引擎跑在后台线程的 loop；API 端点操作引擎一律 `services.run_bg(coro)`（内部 run_coroutine_threadsafe + wrap_future），别直接 await 引擎协程
- **配置引用脱钩**：`apply_user_patch` 走 `deep_merge` 生成**新的嵌套 dict 对象**，构造时按引用捕获配置 dict 会与新配置脱钩（已踩过：渠道启用了但引擎看不见）。引擎/通知管理器必须用 **getter 惰性读取**（`MonitorEngine._get_config` / `NotificationManager._get_notify_config`）
- **配置稀疏性**：只有 `user_settings.json`（用户层）落盘；默认层 `config/default_settings.json` 进 git。`PUT /api/settings` 要带 `config_hash` 版本号，不匹配 409
- **cooldown=0 是合法值**（无冷却），反序列化禁用 `or` 短路取默认（已修过 `Rule.from_dict` 的坑）
- **触发后 streak 归零**：防抖语义是触发后需**重新**连续确认 confirm_count 次才会再次触发（冷却是另一道闸）
- **sqlite 是阻塞 IO**：API 读历史走 `asyncio.to_thread`；写只在后台 loop 线程
- **企业微信群机器人**：`POST {webhook_url}` markdown 消息（上限 4096 字节，超长截断）；成功判定 `errcode == 0`；无效 key 返回 `errcode 93000`（2026-10 实测）；qyapi.weixin.qq.com 本机/NAS 直连可达无需代理
- **ntfy JSON 发布的 priority 必须是整数**（1-5）：字符串别名（"high" 等）只支持 HTTP 头/CLI，JSON 体传字符串会得到**误导性的 400 "request body must be valid JSON"**（2026-10 实测踩坑，`NtfyNotifier` 已做别名→整数映射）。ntfy.sh 本机/NAS 双端直连可达（无需代理）；JSON 体里 tags 用官方 shortcode（`chart_with_upwards_trend` 不是 `chart_increasing`）；中文标题/正文正常；topic 即密码，建议带随机后缀；NAS 可自托管（`server` 配置项）
- **Bark 无 device_keys 时 send 返回 ok=False**（不算异常）；测试推送需先启用渠道（`PUT /api/channels/{name}` enabled=true）
- **vendored UI 组件**（`frontend/src/components/ui/*`，拷贝自 StreamCap 的 shadcn 组件）：`.pi-lens.json` 已 ignore；以 `tsc -b && vite build` 为准。已知 pi-lens turn-end 探针会按 `/home/ejoy/package.json`（家目录全局清单）解析前端 import，与 frontend/node_modules 无关——若报 Cannot find module 'sonner' 等，先查 `/home/ejoy/node_modules` 是否缺包（家目录是 bun 管理：改完 `cd /home/ejoy && bun install` 复核；**别用 npm 在家目录装包**，会按陈旧 package-lock 修剪，曾误删 sharp/onnxruntime-node）

## Unraid 生产容器更新流程（目标机 tank）

- SSH：`ssh -i ~/.ssh/id_rsa_nas root@192.168.31.139`
- 镜像 `ghcr.io/wujiyu115/pricebot:latest`（**注意是 GHCR 不是 Docker Hub**，早期文档误记为 `wujiyu115/pricebot`），模板 `/boot/config/plugins/dockerMan/templates-user/my-pricebot.xml`（`<Repository>` 已指向 ghcr.io）；CI 同时推 `:{github.sha}` tag 供回滚
- 持久化：`/mnt/user/appdata/pricebot/config:/app/config`（user_settings.json）、`data`（SQLite+targets/rules）、`logs`；端口 `6106`
- 流程：push main → CI（`.github/workflows/docker.yml` 多架构构建 + 冒烟测试，约 3.5 分钟）→ NAS `docker pull ghcr.io/wujiyu115/pricebot:latest` → **严禁裸 docker run**，用 `/usr/local/emhttp/plugins/dynamix.docker.manager/scripts/rebuild_container pricebot`（保留 template 绑定）→ `docker start pricebot` → 自检：
  ```
  docker ps --filter name=pricebot   # Up ... (healthy)
  curl http://localhost:6106/api/dashboard   # engine.running=true 且 quotes 有真实价格
  docker logs --tail 30 pricebot
  ```
- 回滚：CI 每次推 `:{github.sha}` tag，改模板 `<Repository>` 指定旧 sha 再 rebuild_container
- 重建前确认无进行中的轮询（监控引擎随时可重启，无状态丢失风险——状态都在 SQLite/JSON 里）

## 配置分层速查

`GET /api/settings` 三个字段：`default_settings`（镜像默认层）、`user_overrides`（稀疏用户层）、`user_settings`（合并生效值）。新增设置项往 `config/default_settings.json` 加键即可，不会顶掉生产已改过的用户值。
