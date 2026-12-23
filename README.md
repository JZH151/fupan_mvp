# fupan_mvp — A 股盘后复盘工具

基于 Python 3.11 + Streamlit 1.35+ + SQLite3 + AkShare 的盘后复盘 MVP。全部数据来自 AkShare 公开免费接口，不接入任何实时行情付费源。

## 运行

### 方式一：桌面 APP（无需 Python）

双击 `dist\FupanBox\FupanBox.exe`，或运行项目根目录的 `启动复盘盒子.bat`。
APP 会自动启动内置服务并打开默认浏览器；数据保存在 exe 同级的
`dist\FupanBox\data\fupan.db`，重启不会丢失。

### 方式二：源码运行

```bash
pip install -r requirements.txt
streamlit run web/app.py
```

源码与云部署已内置低限流默认配置（`FUPAN_HIST_SOURCE=tx`、`FUPAN_FETCH_HIST_OHLC=0`、
`FUPAN_MAX_CONCEPTS=80`），无需手动设置。

### 方式三：云部署（免费，电脑可关机）

**Streamlit Community Cloud**

1. 把项目推到 GitHub 公开仓库（`.gitignore` 已排除 `.venv/`、`dist/`、`build/` 和运行时数据库）。
2. 打开 <https://share.streamlit.io>，用 GitHub 登录，点 **New app**。
3. 选择仓库、分支，Main file path 填 `web/app.py`，Python version 选 3.11。
4. 点 **Deploy**，首次启动会自动建库并初始化最近 5 个交易日（约 1–3 分钟）。
5. 手机浏览器打开分配到的 `https://xxx.streamlit.app`，Chrome 菜单选「添加到主屏幕」，即可像 APP 一样全屏使用。

说明：免费层文件系统不持久，服务重启后 `data/fupan.db` 会重建，但侧边栏会自动增量刷新到最新交易日；
本地股票表 `data/stock_universe.csv` 随仓库提交，不会重复产生 29 秒的联网等待。
免费应用一段时间不访问会休眠，首次打开需等待约半分钟。

**Oracle Cloud Always Free（备选）**

如需数据持久化和国内访问速度，可申请 Oracle 永久免费 ARM 实例（4 核 24G），
安装 Python 3.11 后 `pip install -r requirements.txt`，用 `streamlit run web/app.py --server.address 0.0.0.0`
启动，手机通过公网 IP 访问。注册需要信用卡验证（不扣费）。

**手机体验**

界面内置窄屏适配：压缩顶部与卡片留白、榜单卡片换行、底部导航缩小、表格横向滑动、
metric 卡片两列排布。手机竖屏即可完成全部复盘操作。

### 重新打包 APP

```bash
pip install pyinstaller
python -m PyInstaller --noconfirm --clean --onedir --name FupanBox --paths . ^
  --add-data "web;web" --add-data "data;data" ^
  --collect-all streamlit --collect-all plotly --collect-all akshare ^
  --hidden-import streamlit.web.cli --hidden-import data_pipeline.db ^
  --hidden-import data_pipeline.fetch_daily --hidden-import data_pipeline.limit_up ^
  --hidden-import data_pipeline.board_tier --hidden-import data_pipeline.sector_heat ^
  --hidden-import data_pipeline.news --hidden-import data_pipeline.analysis ^
  --hidden-import web.app --hidden-import web.components.tier_chart ^
  --hidden-import web.components.heat_map desktop_app.py
```

打包产物在 `dist\FupanBox\`（约 263 MB，含 Python 运行时与全部依赖）。

首次启动会自动建库（`data/fupan.db`，WAL 模式）、建表，并拉取最近 5 个有交易数据的交易日做初始化。初始化包含：

- 涨停池 / 昨日涨停池 / 炸板池（`stock_zt_pool_em`、`stock_zt_pool_previous_em`、`stock_zt_pool_zbgc_em`）
- 全市场日终快照（`stock_zh_a_spot_em`，东财限流时自动退回腾讯 `stock_zh_a_spot_tx`，仅最新交易日）
- 涨停股与昨涨停股的 OHLC（`stock_zh_a_hist_tx` 前复权，按日缓存，含高开溢价）
- 概念板块列表、板块成分、板块历史行情（`stock_board_concept_name_em`、`stock_board_concept_cons_em`、`stock_board_concept_hist_em`、同花顺概念详情）
- 龙虎榜明细与机构买卖统计（`stock_lhb_detail_em`、`stock_lhb_jgmmtj_em`）
- 同花顺个股与概念资金流（`stock_fund_flow_individual_ths`、`stock_fund_flow_concept_ths`，即时口径，仅最新交易日）
- 上市日期（`stock_info_sz_name_code` / `stock_info_sh_name_code` / `stock_info_bj_name_code`，缺失时按个股接口兜底）

如需进一步调整首次初始化耗时，可设置环境变量覆盖默认值：

```powershell
$env:FUPAN_MAX_CONCEPTS = "120"   # 只拉前 120 个概念板块成分，默认 80
$env:FUPAN_INIT_DAYS = "5"        # 初始化交易日数量，默认 5
$env:FUPAN_FETCH_HIST_OHLC = "0"  # 跳过逐股历史 OHLC 拉取（默认已跳过）
$env:FUPAN_HIST_SOURCE = "tx"     # 历史行情优先腾讯源（默认）
```

AkShare 1.20.45+ 已将 `tool_trade_date_hist_sina` 改名为 `calendar_trade_date_hist_sina`、
`stock_zh_a_hist` 改名为 `stock_zh_a_hist_em`，代码已做双向兼容。若遇到东方财富
push2 临时限流，初始化会记录告警并继续，稍后点击侧边栏「重新拉取并初始化」即可补齐。

侧边栏「重新拉取并初始化」按钮可强制刷新。

## 页面

- **涨停池**：可排序表格 + 封单金额柱状图；过滤 ST、退市、上市不足 5 日新股。
- **连板梯队**：概念胶囊筛选 + 最近 3 个交易日的连板推进对比表（含概念/原因），并附晋级率、断板/反包事件。
- **题材轮动**：跨日题材强度矩阵（同排名横向对比 3 个交易日），题材生命周期（启动/发酵/高潮/退潮/沉寂）与个股角色标签（龙头/中军/补涨/跟风/炸板），板块全量成分股明细（可在「全部成分 / 当日涨停」间切换、按涨跌幅或连板数筛选、搜索代码/名称）与热力图。
- **大数据**：涨停封单额 / 成交额 / 板块封单榜、龙虎榜净买与机构净买、同花顺个股主力净额与概念资金净额。
- **昨涨停表现**：昨涨停今日真实溢价、晋级/断板走势、高开溢价 vs 收盘涨跌幅、表现分布与盈亏效应，明细可联动个股 K 线并导出 CSV。
- **情绪周期**：市场温度分（0~100）、冰点/退潮/启动/发酵/高潮阶段、成因拆解与历史温度曲线；首页同步展示温度胶囊。
- **策略回测**：首板打板 / 连板接力 / 强势梯队三种策略，支持多个卖点（次日开盘/收盘/最高、持有 2/3 日）；按封板强度估算打板可成交概率并折算期望收益，附滑点压力测试、收益曲线（全额成交/概率折算对比上证指数）、胜率、盈亏比、最大回撤与逐笔明细；另保留历史快照还原。
- **消息面**：财联社 / 东方财富 / 同花顺 / 新浪财经快讯聚合，题材关键词打标、搜索过滤、榜单式卡片（可展开详情）与悬浮刷新；每张卡片可展开「可能影响成份股」，按标题/摘要提及的个股与本地同花顺概念成分匹配题材标签，附最新价涨跌幅并直达个股详情。
- **分析框架**：按「宏观 → 资金 → 行业 → 公司 → 技术」五层顺序分析，并用市场情绪校验，逐层给出指标状态、得分与综合决策建议。
- **自选股**：按代码/名称添加自选，支持分组、备注、当日涨停/连板/题材/龙虎榜与主力净额，以及加入以来涨跌幅与 CSV 导出；个股详情页可一键加入或移除。
- **复盘笔记**：按交易日与主题（复盘总结 / 明日计划 / 交易反思）保存 Markdown 笔记与标签，支持关键词检索、历史预览、CSV 导出与删除。
- **多股对比**：2~5 只股票的日线归一化走势、区间统计、日收益相关性热力图与当日分时对比（新浪 1 分钟），可导出统计与分时 CSV；个股详情页可加入对比列表。
- **自定义看板**：自由组合市场温度、涨停与梯队、题材热度、龙虎榜、市场宽度、自选股快照、复盘笔记等模块，配置持久化到本地数据库。
- **我的**：数据概况、交易日切换、刷新入口与全部页面导航。
- **个股详情**：点涨停池、连板梯队、题材轮动、大数据或消息面中的个股即可打开；显示腾讯前复权日线 K 线（MA5/10/20 + 成交量）与该股近期涨停记录，支持加入自选与多股对比。也可在详情页输入代码或名称检索。

界面采用消息面 App 风格：顶部全局搜索（可搜题材、个股、快讯并直达对应页面）、榜单卡片、题材胶囊标签、跨日对比表、资金条形榜与底部七栏导航。主要表格均支持导出 CSV（UTF-8 BOM，Excel 中文不乱码），图表支持导出 PNG。

每个复盘页面顶部都有最近 3 个交易日的胶囊切换与「↻ 同步」按钮；同步会联网拉取最新交易日并自动把复盘日切换到最新，侧边栏「更多交易日」可选任意历史日期。

## 数据口径

- **涨停判定**：以 AkShare 涨停股池为权威名单，结合涨跌幅与涨停价阈值双重校验；`limit_up` 同时保留首次与最后封板时间。
- **概念成分**：`concept_member_daily` 按交易日保存概念全量成分快照，由东方财富全量名单、同花顺概念涨幅榜与本地历史成分合并；历史交易日不展示抓取当时的实时涨跌幅，仅展示当日本地日终行情。
- **一字板**：当日开盘价 = 最高价 = 最低价 = 收盘价且涨停；历史数据缺失 OHLC 时用「09:30 前首次封板 + 零炸板 + 低换手」兜底推断。
- **连板数**：按交易日历跨日比对涨停池连续涨停天数，并与接口返回的连板数取较大值。
- **断板**：昨日涨停、今日未涨停。
- **反包**：近 5 个交易日内曾涨停，随后至少一个交易日未涨停，今日再次涨停。
- **晋级率**：从 N 板晋级到 N+1 板的比例 = 今日 N+1 板家数 / 昨日 N 板家数。
- **热度分**：`0.6 * min(涨停家数 * 12, 100) + 0.4 * min(max(涨幅中位数, 0) * 8, 100)`，截断到 0–100。
- **昨涨停真实溢价**：取东方财富「昨日涨停池」在复盘日的平均涨跌幅；`premium_rate` 为小数比率（如 +1.85% 记为 0.0185），另可统计中位溢价、高开率、高开红盘率与大面率。
- **情绪温度**：涨停家数(25%) + 连板高度(20%) + 首板晋级率(20%) + 昨涨停今日平均溢价(20%，-5%~+5% 线性映射) + 炸板率反向(15%)，缺失项自动归一化；「连板延续」即昨涨停今仍涨停比例作为辅助观察项，不计分。≥75 高潮、≥60 发酵、≥45 启动、≥30 退潮、否则冰点，并结合较前一日升降修正。
- **题材生命周期**：按题材连续涨停天数、涨停家数变化、热度变化与题材内最高连板划分启动/发酵/高潮/退潮/沉寂；**个股角色**按题材内连板高度、封板时间、成交额与炸板状态标注龙头/中军/补涨/跟风/炸板，均可由本地数据复算。
- **回测口径**：信号只用 T 日收盘后数据；按 T 日涨停收盘价买入，按所选卖点规则（次日开盘/收盘/最高、持有 2/3 日）卖出，扣除 0.1% 双边成本与额外滑点；一字跌停无法按开盘价卖出时顺延次日收盘。可成交概率按封板强度（一字板、开板次数、封单占成交额比例、尾盘封板时间）估算，每日组合按卖出日等权，另输出概率折算仓位后的期望收益与滑点压力测试。未精确模拟涨停排队与停牌。
- **情绪口径升级**：旧库若为代理赚钱效应口径，首次运行会自动按真实溢价口径重算全部交易日的情绪指标（`sentiment_version` 版本标记）。
- **自选股与笔记**：自选股/复盘笔记保存在本地 `watchlist`、`review_note` 表；自选股「加入以来」以加入日收盘价为基准，最新价与涨跌幅取腾讯前复权日线。
- **分时对比**：新浪 1 分钟不复权行情，仅保留近 9 个交易日；复盘日不在窗口内时自动退化为最新可用交易日并提示。

## 目录结构

```
fupan_mvp/
├── data_pipeline/
│   ├── __init__.py
│   ├── fetch_daily.py      # AkShare 数据拉取与初始化
│   ├── ths_concept.py      # 同花顺概念详情与全量成分快照
│   ├── limit_up.py         # 涨停池计算
│   ├── board_tier.py       # 连板梯队算法
│   ├── sector_heat.py      # 题材热度统计
│   ├── sentiment.py        # 市场情绪周期引擎
│   ├── prev_zt.py          # 昨涨停今日表现与高开溢价
│   ├── theme_role.py       # 题材生命周期与个股角色标签
│   ├── lhb.py              # 龙虎榜与机构席位统计
│   ├── fund_flow.py        # 同花顺个股/概念资金流
│   ├── market_data.py      # 指数/宽度/个股日线缓存与质量校验
│   ├── stock_kline.py      # 腾讯前复权 K 线
│   ├── backtest.py         # 策略回测引擎（多卖点/成交概率/滑点压力）
│   ├── watchlist.py        # 自选股分组、备注与行情快照
│   ├── notes.py            # 复盘笔记存取与检索
│   ├── intraday.py         # 新浪分钟线、分时均价与多股对比
│   ├── news.py             # 消息面聚合与题材打标
│   ├── analysis.py         # 五层分析框架
│   └── db.py               # SQLite 读写封装
├── web/
│   ├── app.py              # Streamlit 主入口 + 公共主题/侧边栏
│   ├── pages/
│   │   ├── 01_涨停池.py
│   │   ├── 02_连板梯队.py
│   │   ├── 03_题材轮动.py
│   │   ├── 04_历史回测.py
│   │   ├── 05_消息面.py
│   │   ├── 06_分析框架.py
│   │   ├── 07_大数据.py
│   │   ├── 08_我的.py
│   │   ├── 09_个股详情.py
│   │   ├── 10_情绪周期.py
│   │   ├── 11_自动选股.py
│   │   ├── 12_昨涨停表现.py
│   │   ├── 13_自选股.py
│   │   ├── 14_复盘笔记.py
│   │   ├── 15_多股对比.py
│   │   └── 16_自定义看板.py
│   └── components/
│       ├── tier_chart.py
│       ├── heat_map.py
│       ├── kline_chart.py  # 蜡烛图 + 均线 + 成交量
│       └── ui.py           # 跨日对比表 / 胶囊 / 资金条形榜 HTML 组件
├── data/                   # 运行时生成 fupan.db
├── requirements.txt
└── README.md
```

## 已知限制

- AkShare 接口字段会随版本变化，代码对各接口的主要别名字段做了兼容；若接口改名或限流，初始化会记录失败项并继续，页面显示已有数据。
- 非最新交易日默认只有涨停池个股的日终 OHLC；「昨涨停表现」页可按需补齐昨涨停股当日 OHLC 计算高开溢价。未涨停个股的逐日全量行情不落库，因此题材涨幅中位数优先取板块历史行情，缺失时用当日可用成分股样本计算。
- 同花顺资金流为即时口径，仅最新交易日有数据；龙虎榜按交易日抓取，历史日期需联网补齐。
- 回测的可成交概率为基于封板强度的经验估算，并非真实排队撮合；分时数据仅覆盖新浪最近约 9 个交易日，历史分时需等后续接入更长期分钟数据源。
- 本工具仅用于盘后复盘研究，不构成任何投资建议。
