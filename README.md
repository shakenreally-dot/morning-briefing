# Shaken Workbench

工作台首页展示 AIHOT 当前热点与按北京时间排列的精选报道。侧栏可进入《晨间简报》、股市和模型榜，日报支持从日历选期。[工作台首页](https://shakenreally-dot.github.io/morning-briefing/)

## 核心架构

- **前端（Vite + React + TypeScript + Tailwind CSS + Anime.js）**：
  - 融合 `claude` 暖奶油纸底（`#faf9f5`）、陶土强调（`#cc785c`）、深炭报底（`#181715`）与实体大报双线、垂直栏线与中缝 3D 书本无缝翻页；
  - 报纸标题使用衬线字体。详情正文使用系统无衬线字体，段落间留白。
  - 日报按新闻评分选取最多十篇，头条计入总数。完整的盘中补录保存在归档，高分条目进入精选的当日时间轴。股市页按日展示收盘行情、五家券商晨会及机构观点。模型榜每类展示五个模型，保留原榜入口。
  - `npm run refresh-features` 从本站档案与 AIHOT 公开接口刷新工作台精选。AIHOT 的滚动内容随 Pages 构建发布，Git 仅保存采编程序及本站档案。
  - 内置已读标记与今日进度、键盘翻报（`←/→`、`J/K`、`T`、`S`、`R`、`/`、`?`）、站内全文检索与往期多期归档。
- **自动采编与出版管线（`scripts/`）**：
  - 信源配置包括 AIHOT 正式日报、财经报道、研究机构、公司官方发布、监管披露与国际新闻。[信源目录](config/sources.json)
  - `scripts/fetch_market_and_arena.py`：直连腾讯证券、东方财富与 Hugging Face 官方 `lmarena-ai/leaderboard-dataset`，自动检测休市日并更新三地收盘与 6 领域 Arena 榜单；
  - `scripts/daily_pipeline.py` 采集后按事件合并报道，保留各家出处与后续进展，按新闻评分和既有同分规则选出当期十篇以内的不同事件，再归入栏目。A3 要求有可追溯的机构判断和理由，并标注原研报或媒体转述。
  - `scripts/intraday.py` 从晨报截稿时刻巡查至北京时间 22:00。转载只增补出处，实质进展及重大新事件写入 `public/data/updates/`。当天的期号和晨报定稿保持稳定。
  - `public/data/editorial/` 存放经回放的旧刊阅读版，原刊保存在 `public/data/issues/`。复查旧刊使用 `python3 scripts/verify_research_editions.py --online` 和 `python3 -m unittest discover -s scripts`。

## 云端采编

北京时间每天 09:00 的 `market-morning.yml` 归档已核验的 A 股、美股、港股收盘行情，同时采集五家券商晨会和投行、机构观点。行情采集独立于模型和当日原刊，日报流程会补查尚未归档的当日行情。获取不到符合交易日和收盘时刻的数据时，保留已有快照。新浪财经晨报库提供公开刊载的机构原稿，财联社、智通财经提供分机构的晨会转述。机构观点先从东方财富研报中心、新浪财经和财经媒体固定栏目取得文章，再核实发布日期、机构判断、独立依据和可定位原文。

`daily-edition.yml` 首轮为 09:10。采集前检查 AIHOT 同日正式日报的日期和生成时间，上游迟发会在后续班次补查。财经、AI 与国际新闻在同一期汇编。`featured-sync.yml` 每小时第 7 和 37 分检查精选的新增、修改、撤选和热点换位。云端排队和构建均需要时间。可从 [Actions](https://github.com/shakenreally-dot/morning-briefing/actions) 查看实际启动与发布结果。

### Dots 云端编辑任务

小噜已用云端 GPT 完成真实新闻查证、编订、分支合并与公开页面验证。2026 年 12 月 8 日北京时间 14:27，七个云端计划登记并启用后，仓库 Actions 变量 `NEWSROOM_EDITOR` 切换为 `dots`。这个模式让 GitHub 继续采集、检查和部署。日报等待 GPT 的同日稿，盘中编辑交给 dot，Python 采集器停止调用模型 API。变量未启用时，原采编工作流继续运行。

在小噜的云端环境取最新 `main`。小噜优先调用 [AIHOT 官方只读 MCP](https://aihot.news/agent?tab=mcp) 读取当日 AI 日报、近期精选和来源链接。宿主插件暂时不可用时，用 AIHOT 公开 REST 接口取同一批数据。GitHub Actions 的采编脚本直接使用 REST 和 RSS，云端采编不依赖本机。MCP 仅帮助发现和核对条目，新闻正文、原图和视频继续沿出版方原页采集。补刊与巡查以小噜「已安排」中的实际时刻和启停状态为准。单篇试跑要分别核对小噜回执、进入 `main` 的提交、Pages 部署版本与公开阅读页。

- 晨会从 `python3 scripts/broker_mornings.py --date YYYY-MM-DD --show-sources` 检索。云端编辑用中文写清机构判断和理由，提交含 `name, sourceUrl, judgment, reason, judgmentQuote, reasonQuote` 的 JSON 数组，用同一命令的 `--review 文件` 校验入档。
- 精选巡查先运行 `python3 scripts/check_publication.py features --require-live`，再用 `python3 scripts/workbench_features.py --export-reading-queue logs/featured-review.json` 列出尚待同步的原详情 URL，逐一核对 AIHOT 原页。单篇的标题、来源、发表时间、导读、推荐理由、正文或已有译文、图片及图注按原顺序呈现。热点专题读取上游完整报道和进展。AIHOT 单篇只有导读时，保持该页原有区块，沿原文入口获取出版方全文，在同一个站内阅读页按来源接续展示。重建精选快照后，通过 `#feature/aihot-item-<ID>` 核对署名、原文链接和图注。 若采集器只收到空壳，云端编辑可以正常浏览器打开公开条目并核对正文。把当轮确认的页面 HTML 放在本轮私有目录，运行 `python3 scripts/aihot_reader_seed.py --cache logs/workbench-aihot-cache.json --item-glob "本轮私有目录/*.html"` 生成部署数据。补录须与实时精选的条目及原文链接相符；已撤下、无法核验的文章以实际上游状态为准。
- 授权正文沿用原发布方署名。AIHOT 明示的站内正文、AI 翻译和配图由详情同步，推荐理由保留在独立字段。工作台已获得 AIHOT 和已约定采编信源的内容使用授权。入选前打开原始发布页，取得正文、图片、图注和视频；英文稿完整译成中文并保留段落与媒体顺序。来源暂时不可读时记录具体地址和失败原因，供下一次补采。编辑在 `public/data/workbench/reading/YYYY-MM-DD.json` 按稿件 ID 保存 `bodyType=licensed`、`method=editor-reviewed`、原作者、来源链接和权利依据。中文译文另填 `translationByline`。可参考 12 月 8 日的央行公告与 SEC 中文译文。运行 `python3 scripts/daily_reading.py --date YYYY-MM-DD --offline` 回读编订。`bodyBlocks` 按原文顺序填写段落、列表、表格或已核权图片，`paragraphs` 提供文字阅读版本。
- 投行和机构观点用 `python3 scripts/market_research.py --date YYYY-MM-DD --show-sources` 检索。编订文件以来源 URL 为键，值遵循 `scripts/research_editor.py` 的 `OUTPUT_EXAMPLE`，经 `--review 文件` 验证正文定位词后入股市页。
- 日报先运行 `python3 scripts/aihot_daily_source.py --date YYYY-MM-DD --cutoff 带时区的本轮合刊时点`，核对上游同日刊和生成时间。若本期尚未入库，在云端临时 checkout 设置 `NEWSROOM_EDITOR=dots`，用 `python3 scripts/daily_pipeline.py --issue-date YYYY-MM-DD --cutoff-at 带时区的实际截稿时间 --skip-llm` 收集素材。实际截稿时间取本轮合刊时点和 AIHOT 生成时间中较晚的一个。编订层使用 `data/editorial-copy.json`，按来源写清「谁、发生了什么、前因和进展」，首页留三四行摘要，讲明事件本身，避免把本站采编过程写进摘要。按既定配图评分选择原图、说明图或注明日期的资料照，运行 `python3 scripts/edition_photos.py --date YYYY-MM-DD` 补查入选稿及同一事件其他来源的图片。AIHOT 稿沿用原页导读。其他稿件以记者口吻写一段导读，交代背景与进展并附来源。原文、译文及其配图按原顺序接在导读之后。运行 `python3 scripts/editorial_archive.py --from-date YYYY-MM-DD` 和 `python3 scripts/daily_reading.py --date YYYY-MM-DD`，确认日期匹配的晨会与站内阅读齐备，核对编订版和详情并随原刊、目录及归档共同提交。晨会文件缺失时可先用 `python3 scripts/broker_mornings.py --date YYYY-MM-DD --offline` 生成待核验槽位。同日已有原刊时，只更新编订层、站内阅读与出刊后进展。
- 盘中用 `scripts/intraday.py --as-of 时点 --export-review 私有材料.json` 生成待核材料。云端 GPT 按材料中的初审和独立复核要求生成 `{"asOf":"同一时点","votes":{"原文URL":{"first":{},"second":{}}}}`，再用 `--as-of 时点 --review 复核稿.json` 重取来源、核对引句并合入。私有材料保存在忽略目录 `logs/`，只提交已编订的结果。按原文链接和事件 ID 去重，转载追加来源，只有实质性新进展才新增时间线。每次提交前先同步远端，重跑受影响日期的校验。能够从公开页面打开对应条目并读到新稿，才算发表完成。

合刊时运行 `bash scripts/refresh_event_readers.sh YYYY-MM-DD`。日报主版和补充稿逐条绑定可以同页打开的出版方全文及符合刊用规则的来源图片。英文完整译成中文，保留原稿顺序与署名。刊图可以来自同一事件引用的另一家媒体，并明确标出对应报道和摄影者。缺少合格原图时可留白。专题聚合实际事件进展；逐篇报道仍可从来源入口打开。发布前运行 `python3 scripts/check_event_readers.py --require-daily-fulltext`，核对日报摘要、同页全文和配图出处。有稿仅具摘要时，校验会列出标题并暂停当次发布。精选巡查会补采暂时取不到的稿件。

## 常用命令

> 本机 Node.js v22 LTS 安装在 `~/.local/bin`（`export PATH="$HOME/.local/bin:$PATH"`）。

```bash
# 本地预览开发版 / 生产版
npm run dev                  # http://127.0.0.1:5173
npm run build && npm run preview  # http://127.0.0.1:4173

# 仅刷新三地收盘行情与 Arena 六大领域榜单
npm run update-boards

# 立即试跑一整套今日采编 + 刷新看板 + 打包静态站
bash scripts/run_daily_edition.sh --preview
```

## 早期本机部署与 API 配置参考

### 方式 A：本机 macOS 定时出刊（零云端 API 费用，自动复用本机 `127.0.0.1:8787` 模型服务）
```bash
# 一键安装每天 09:45 自动运行的 LaunchAgent（日志在 logs/daily.out.log）
bash scripts/install_launchd.sh

# 如需卸载定时任务
bash scripts/install_launchd.sh --uninstall
```
若你把本项目推送到 GitHub 并绑定 Cloudflare Pages / GitHub Pages，可在 `.env` 中设置 `AUTO_GIT_PUSH=1`，本机 09:45 跑完即自动 `git push` 触发手机与电脑端云端更新。

### 方式 B：GitHub Actions + GitHub Pages 全云端托管（无需开电脑）
1. 在本项目目录执行 `git init && git add . && git commit -m "init"` 并推送到你的 GitHub 仓库；
2. 在仓库 `Settings → Pages` 中将 Source 设为 **GitHub Actions**；
3. 在 `Settings → Secrets and variables → Actions` 添加 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`（如 DeepSeek / OpenAI / OpenRouter 等任意 OpenAI-compatible 接口）；
4. [晨报工作流](.github/workflows/daily-edition.yml) 多次核验当日定稿与公开正文，缺刊时采编，仓库已有刊期时可补部署。[日间工作流](.github/workflows/intraday.yml) 按小时检查，最后一轮截止北京时间 22:00。有变动时才发布。两条工作流共用 Pages 发布队列。
