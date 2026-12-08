# Shaken Workbench

[工作台首页](https://shakenreally-dot.github.io/morning-briefing/)展示持续更新的跨领域精选事件。左侧导航进入《晨间简报》，从右上日历选期，阅读当天的头条、今日看点和分版报道。

## 核心架构

- **前端（Vite + React + TypeScript + Tailwind CSS + Anime.js）**：
  - 融合 `claude` 暖奶油纸底（`#faf9f5`）、陶土强调（`#cc785c`）、深炭报底（`#181715`）与实体大报双线、垂直栏线与中缝 3D 书本无缝翻页；
  - 英数统一罗马体（`Times New Roman` + `size-adjust: 106%` 齐高），中文统一宋体；
  - 日报保留居中报头、头条与三个纸面栏目。金融与财经合并研报，单列五家券商当日晨会。科技与国际版保留 Arena 排行和国际地图。文章详情提供导读、可核实的站内报道和来源。
  - `npm run refresh-features` 从本站档案与 AIHOT 公开接口刷新工作台精选。AIHOT 的滚动内容随 Pages 构建发布，Git 仅保存采编程序及本站档案。
  - 内置已读标记与今日进度、键盘翻报（`←/→`、`J/K`、`T`、`S`、`R`、`/`、`?`）、站内全文检索与往期多期归档。
- **自动采编与出版管线（`scripts/`）**：
  - `config/sources.json`：24 个实测可用的金融财经、AI 官方发布（OpenAI / Anthropic / Google AI / DeepMind / NVIDIA / DeepSeek / Qwen / Hugging Face 等，含已修复 403 的 SEC 官方 RSS）与精选国际信源；
  - `scripts/fetch_market_and_arena.py`：直连腾讯证券、东方财富与 Hugging Face 官方 `lmarena-ai/leaderboard-dataset`，自动检测休市日并更新三地收盘与 6 领域 Arena 榜单；
  - `scripts/daily_pipeline.py` 采集后按事件合并报道，保留各家出处与后续进展，再按栏目选稿。A3 要求有可追溯的机构判断和理由，并标注原研报或媒体转述。
  - `scripts/intraday.py` 从晨报截稿时刻巡查至北京时间 22:00。转载只增补出处，实质进展及重大新事件写入 `public/data/updates/`。当天的期号和晨报定稿保持稳定。
  - `public/data/editorial/` 存放经回放的旧刊阅读版，原刊保存在 `public/data/issues/`。复查旧刊使用 `python3 scripts/verify_research_editions.py --online` 和 `python3 -m unittest discover -s scripts`。

## 云端采编

北京时间每天 09:00 的 `market-morning.yml` 采集五家券商晨会和投行、机构观点。新浪财经晨报库提供公开刊载的机构原稿，财联社、智通财经提供分机构的晨会转述。机构观点先从东方财富研报中心、新浪财经和财经媒体固定栏目取得文章，再核实发布日期、机构判断、独立依据和可定位原文。

`daily-edition.yml` 首轮为 09:10。采集前检查 AIHOT 同日正式日报的日期和生成时间，上游迟发会在后续班次补查。财经、AI 与国际新闻在同一期汇编。`featured-sync.yml` 每小时第 7 和 37 分检查精选的新增、修改、撤选和热点换位。云端排队和构建均需要时间。可从 [Actions](https://github.com/shakenreally-dot/morning-briefing/actions) 查看实际启动与发布结果。

### Dots 云端编辑任务

将云端 GPT 采编任务连接到本仓库后，先验证一篇真实新闻可从查证、编订、提交到网页显示。再将仓库 Actions 变量 `NEWSROOM_EDITOR` 设为 `dots`。这个模式让 GitHub 继续采集、检查和部署。日报等待 GPT 的同日稿，盘中编辑交给 dot；Python 采集器停止调用模型 API。变量未启用时，原采编工作流继续运行。

- 晨会从 `python3 scripts/broker_mornings.py --date YYYY-MM-DD --show-sources` 检索。云端编辑用中文写清机构判断和理由，提交含 `name, sourceUrl, judgment, reason, judgmentQuote, reasonQuote` 的 JSON 数组，用同一命令的 `--review 文件` 校验入档。
- 精选巡查先运行 `python3 scripts/check_publication.py features --require-live`，再用 `python3 scripts/workbench_features.py --export-reading-queue logs/featured-review.json` 读取尚缺背景解读的条目。按 ID 编入 `data/aihot-reading.json`。只需解释摘要里的术语时，保留队列中的 `title`、`summaryHash` 并写入 `context`。有原始报道支持前因、经过和进展时，写入独立措辞的 `paragraphs` 与逐篇可定位的 `sources`（`name, url, locator`）。保留已有条目，重建精选快照，打开新稿核对适用的来源与署名。
- 投行和机构观点用 `python3 scripts/market_research.py --date YYYY-MM-DD --show-sources` 检索。编订文件以来源 URL 为键，值遵循 `scripts/research_editor.py` 的 `OUTPUT_EXAMPLE`，经 `--review 文件` 验证正文定位词后入股市页。
- 日报先核对 `python3 scripts/aihot_daily_source.py --date YYYY-MM-DD`。若本期尚未入库，在云端临时 checkout 设置 `NEWSROOM_EDITOR=dots`，用 `daily_pipeline.py --issue-date YYYY-MM-DD --cutoff-at 带时区的实际截稿时间 --skip-llm` 收集素材。编订层使用 `data/editorial-copy.json`，按来源写清「谁、发生了什么、前因和进展」，首页留三四行摘要，详细说明分段并附可核对的来源。运行 `scripts/editorial_archive.py --from-date YYYY-MM-DD` 和 `scripts/daily_reading.py --date YYYY-MM-DD`，核对编订版和详情并随原刊、目录及归档共同提交。同日已有原刊时，只更新编订层、站内阅读与出刊后进展。
- 盘中用 `scripts/intraday.py --as-of 时点 --export-review 私有材料.json` 生成待核材料。云端 GPT 按材料中的初审和独立复核要求生成 `{"asOf":"同一时点","votes":{"原文URL":{"first":{},"second":{}}}}`，再用 `--as-of 时点 --review 复核稿.json` 重取来源、核对引句并合入。私有材料保存在忽略目录 `logs/`，只提交已编订的结果。按原文链接和事件 ID 去重，转载追加来源，只有实质性新进展才新增时间线。每次提交前先同步远端，重跑受影响日期的校验。能够从公开页面打开对应条目并读到新稿，才算发表完成。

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
