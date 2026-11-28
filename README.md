# 晨间简报 · 现代暖纸大报（完整自动化版）

集「现代暖纸大报阅读体验」与「每日全自动采编、LLM 编稿、股市收盘与 Arena 榜单更新、静态云端发布」于一体的个人新闻出版系统。

## 核心架构

- **前端（Vite + React + TypeScript + Tailwind CSS + Anime.js）**：
  - 融合 `claude` 暖奶油纸底（`#faf9f5`）、陶土强调（`#cc785c`）、深炭报底（`#181715`）与实体大报双线、垂直栏线与中缝 3D 书本无缝翻页；
  - 英数统一罗马体（`Times New Roman` + `size-adjust: 106%` 齐高），中文统一宋体；
  - 四大版面按你的阅读权重编排：`A1 头版要闻` → `A2 金融与财经`（顶附 **A股/美股/港股昨日收盘与休市识别看板**）→ `B1 人工智能与科技`（顶附 **Arena 六大领域盲测排行**）→ `C1 国际与时政`（长尾自动收束至双栏简讯栏）；
  - 内置已读标记与今日进度、键盘翻报（`←/→`、`J/K`、`T`、`S`、`R`、`/`、`?`）、站内全文检索与往期多期归档。
- **自动采编与出版管线（`scripts/`）**：
  - `config/sources.json`：24 个实测可用的金融财经、AI 官方发布（OpenAI / Anthropic / Google AI / DeepMind / NVIDIA / DeepSeek / Qwen / Hugging Face 等，含已修复 403 的 SEC 官方 RSS）与精选国际信源；
  - `scripts/fetch_market_and_arena.py`：直连腾讯证券、东方财富与 Hugging Face 官方 `lmarena-ai/leaderboard-dataset`，自动检测休市日并更新三地收盘与 6 领域 Arena 榜单；
  - `scripts/daily_pipeline.py`：并行抓取 → 跨期 URL 去重与配额控制（金融/AI 优先、政治 `≤ 6` 条）→ OpenAI-compatible LLM 并发精编中文标题/导语/时间线/关键数据卡 → 实拍图本地化防污压缩 → 增量归档至 `public/data/issues.json`。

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
4. 内置工作流 [.github/workflows/daily-edition.yml](.github/workflows/daily-edition.yml) 将于每天 **北京时间 09:45（UTC 01:45）** 自动采编、构建并发布到你的专属网址，也支持随时在 Actions 页点击「Run workflow」手动出刊。
