# Shaken Workbench

工作台首页展示 AIHOT 当前热点与按北京时间排列的精选报道。侧栏可进入《晨间简报》、股市和模型榜，日报支持从日历选期。[工作台首页](https://shakenreally-dot.github.io/morning-briefing/)

## 核心架构

- **前端（Vite + React + TypeScript + Tailwind CSS + Anime.js）**：
  - 融合 `claude` 暖奶油纸底（`#faf9f5`）、陶土强调（`#cc785c`）、深炭报底（`#181715`）与实体大报双线、垂直栏线与中缝 3D 书本无缝翻页；
  - 报纸标题使用衬线字体。详情正文使用系统无衬线字体，段落间留白。
  - 日报按新闻评分选取不同事件，含头条至多十篇，点击卡片即可阅读来源全文。精选热榜默认展示前五名，可展开完整十榜。完整的盘中补录保存在归档，高分条目进入精选的当日时间轴。股市页按日展示A 股和港股收盘行情、五家券商晨会及机构观点。模型榜每类展示五个模型，保留原榜入口。
  - 云端小噜核对并提交精选、晨报和股市数据。GitHub Pages 从已入库数据构建工作台。
  - 内置已读标记与今日进度、键盘翻报（`←/→`、`J/K`、`T`、`S`、`R`、`/`、`?`）、站内全文检索与往期多期归档。
- **自动采编与出版管线（`scripts/`）**：
  - 信源配置包括 AIHOT 正式日报、财经报道、研究机构、公司官方发布、监管披露与国际新闻。[信源目录](config/sources.json)
  - `scripts/market_shift.py` 逐市场核实收盘和休市，采集 A 股午评、收评和板块异动。
  - `scripts/daily_pipeline.py` 采集后按事件合并报道，保留各家出处与后续进展，云端使用 `scripts/newsroom_edition.py` 按报道评分和核验记录编订合刊。A3 要求有可追溯的机构判断和理由，并标注原研报或媒体转述。
  - 小噜在 15:00 和 21:00 先同步精选，再按中美财经事件的重要性补充时间轴。
  - `public/data/editorial/` 存放经回放的旧刊阅读版，原刊保存在 `public/data/issues/`。复查旧刊使用 `python3 scripts/verify_research_editions.py --online` 和 `python3 -m unittest discover -s scripts`。

## 云端采编

北京时间每日 09:30 分别更新精选、股市、晨报。15:00 和 21:00 共用一项增量任务。以[四项定时任务](SHIFTS.md)和[采编手册](NEWSROOM.md)为准。GitHub [Pages 部署记录](https://github.com/shakenreally-dot/morning-briefing/actions/workflows/deploy-pages.yml)只记录静态部署与验收。

原 Google [调度脚本](scripts/cloud-trigger-gas.js)保留可恢复的触发入口。默认关闭旧派发，直接返回，不读取凭据或请求 GitHub。现行采编与部署无需 GitHub 模型密钥、本机 LaunchAgent 或 Google 派发。

## 常用命令

> 本机 Node.js v22 LTS 安装在 `~/.local/bin`（`export PATH="$HOME/.local/bin:$PATH"`）。

```bash
# 本地预览开发版 / 生产版
npm run dev                  # http://127.0.0.1:5173
npm run build && npm run preview  # http://127.0.0.1:4173

# 查看晨报采集计划和离线检查
python3 scripts/workbench_run.py daily --plan
python3 scripts/check_publication.py archive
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
