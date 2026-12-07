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

## 每日 09:45 自动出刊与云端托管（任选一种或组合使用）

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
