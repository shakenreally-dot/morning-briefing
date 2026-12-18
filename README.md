# Shaken Workbench

工作台首页展示 AIHOT 当前热点与按北京时间排列的精选报道。侧栏可进入《晨间简报》、股市和模型榜，日报支持从日历选期。[工作台首页](https://shakenreally-dot.github.io/morning-briefing/)

## 核心架构

- **前端（Vite + React + TypeScript + Tailwind CSS + Anime.js）**：
  - 融合 `claude` 暖奶油纸底（`#faf9f5`）、陶土强调（`#cc785c`）、深炭报底（`#181715`）与实体大报双线、垂直栏线与中缝 3D 书本无缝翻页；
  - 报纸标题使用衬线字体。详情正文使用系统无衬线字体，段落间留白。
  - 日报按新闻评分选取不同事件，十篇仅供参考，头条计入总数，点击卡片即可阅读来源全文。精选热榜默认展示前五名，可展开完整十榜。完整的盘中补录保存在归档，高分条目进入精选的当日时间轴。股市页按日展示收盘行情、五家券商晨会及机构观点。模型榜每类展示五个模型，保留原榜入口。
  - 云端小噜核对并提交精选、模型榜和公司新闻快照。GitHub Pages 从已入库数据构建工作台。
  - 内置已读标记与今日进度、键盘翻报（`←/→`、`J/K`、`T`、`S`、`R`、`/`、`?`）、站内全文检索与往期多期归档。
- **自动采编与出版管线（`scripts/`）**：
  - 信源配置包括 AIHOT 正式日报、财经报道、研究机构、公司官方发布、监管披露与国际新闻。[信源目录](config/sources.json)
  - `scripts/fetch_market_and_arena.py`：直连腾讯证券、东方财富与 Hugging Face 官方 `lmarena-ai/leaderboard-dataset`，自动检测休市日并更新三地收盘与 6 领域 Arena 榜单；
  - `scripts/daily_pipeline.py` 采集后按事件合并报道，保留各家出处与后续进展，云端使用 `scripts/newsroom_edition.py` 按报道评分和核验记录编订合刊。A3 要求有可追溯的机构判断和理由，并标注原研报或媒体转述。
  - 小噜在 17:00 用 `scripts/intraday.py` 核对当日零时以来的更新，按已刊来源去重，避免晨报临时增订导致漏稿。实质进展及重大新事件写入 `public/data/updates/`，由 `scripts/newsroom_updates.py` 配齐正文和原图。当天的期号和晨报定稿保持稳定。
  - `public/data/editorial/` 存放经回放的旧刊阅读版，原刊保存在 `public/data/issues/`。复查旧刊使用 `python3 scripts/verify_research_editions.py --online` 和 `python3 -m unittest discover -s scripts`。

## 云端采编

小噜的行情与机构采编任务负责归档 A 股、美股、港股收盘行情、五家券商晨会和机构观点。行情缺少可核实的交易日或收盘数据时保留上一份已核快照。

现行入口见 [云端采编手册](NEWSROOM.md)。北京时间 10:00 合刊，12:00、17:00 同步精选，12:47、17:53 补查。实际启停与执行记录以云端小噜为准。GitHub [Pages 部署记录](https://github.com/shakenreally-dot/morning-briefing/actions/workflows/deploy-pages.yml)仅负责静态发布与验收。

小噜先查 [AIHOT 官方只读 MCP](https://aihot.news/agent?tab=mcp)。`scripts/cloud_desk.py` 采集同日 AIHOT 正式日报、财经新闻和原始图文，提供简短候选清单。小噜批量初选后核实原件、打分、译审、上传并验证。已获授权的来源按约定保留作者、原文次序与图片。未取得正文的条目不能作为当天合刊新闻。盘中增量与晨会沿用原有专项流程。旧 GitHub 采集工作流仅在显式启用 `github-legacy` 时手动运行。

原 Google [调度脚本](scripts/cloud-trigger-gas.js)保留可恢复的触发入口。默认关闭旧派发，直接返回，不读取凭据或请求 GitHub。现行采编与部署无需 GitHub 模型密钥、本机 LaunchAgent 或 Google 派发。

## 常用命令

> 本机 Node.js v22 LTS 安装在 `~/.local/bin`（`export PATH="$HOME/.local/bin:$PATH"`）。

```bash
# 本地预览开发版 / 生产版
npm run dev                  # http://127.0.0.1:5173
npm run build && npm run preview  # http://127.0.0.1:4173

# 仅刷新三地收盘行情与 Arena 六大领域榜单
npm run update-boards

# 离线验收、列表比对和采集演练，均不会发布
python3 scripts/cloud_desk.py check
python3 scripts/cloud_desk.py check --watch-feed
python3 scripts/cloud_desk.py daily
python3 scripts/cloud_desk.py featured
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

### 现行云端小噜与 GitHub Pages 配置

1. 工作台代码与已核实的档案保存在同一仓库。
2. Pages 的部署来源选用 GitHub Actions。
3. 在仓库的 Actions 变量中设置 `NEWSROOM_EDITOR=dots`，保留现有分支保护与发布审批。
4. 云端小噜将已核实的编订版、来源全文、原图、精选和行情提交到 `main`。[Pages 工作流](.github/workflows/deploy-pages.yml) 自动校验和部署。部署需要重试时，手动运行同一 Pages 工作流。
