# 创意买量拉片工作台 · UA Creative Analysis Workbench

> **An AI-Powered Game UA Video Breakdown, Batch Trend Synthesis & Good-Asset Archive Workbench**
>
> 面向游戏买量创意团队（编导 / 投放 / 审片 / 周会复盘）的一站式多模态视频拉片、批量趋势研判与好素材沉淀平台（FastAPI + Vanilla JS + FFmpeg + Whisper ASR + Gemini Multimodal API + Chrome MV3 Companion Extension）。

---

## 一、项目背景与业务痛点

在高频迭代的游戏买量（User Acquisition, UA）工作流中，创意与投放团队每天面临三大效率瓶颈：

1. **人工逐帧拉片极慢**：一条 30~60 秒买量视频需要手动暂停记录前 3 秒钩子、切镜节奏、口播文案与转化卖点，单条拆解耗时 15~25 分钟，周会复盘 20~50 条爆量素材往往占用半天以上。
2. **周报整理与跨片归纳碎片化**：单条拆解分散在不同文档里，缺乏按固定创意方向（剧情类 / 展示类 / 玩法类 / 解说混剪类 / 福利类 / IP/星广类）的占比统计、共性公式提炼与可直接贴入飞书表格/Excel 的结构化 3 列周报。
3. **好素材资产易流失、重复分析浪费算力**：团队多人反复拉取同一素材 ID、不同成员命名混乱、缺乏可检索的团队共享好素材库与星标/置顶防误删机制。

**本工作台围绕「一人部署局域网主机、全团队浏览器零配置共享」设计，将 30~50 条月度/周度素材的批量拆解、趋势聚合与周报输出压缩到分钟级。**

---

## 二、系统架构总览

```mermaid
flowchart LR
    subgraph Client["团队成员浏览器（LAN 共享 / 本机）"]
        UI["Web 工作台<br/>Vanilla HTML/CSS/JS<br/>速览小窗 · 讲片模式 · 好素材库"]
        EXT["Chrome MV3 伴侣插件 v1.2.2<br/>TOFU 源锁定 · 2 路并发流式拉片"]
    end

    subgraph Backend["FastAPI 局域网并发服务 (:8765)"]
        SEC["安全中间件<br/>Origin/Referer/X-Requested-With<br/>Loopback 管理员隔离 · 防 SSRF"]
        QUEUE["4 路并发任务池<br/>SingleTaskQueue + Ollama GPU 串行锁"]
        MEDIA["音画解析流水线<br/>FFmpeg 切镜抽帧 · 声学瞬态峰<br/>OCR 字幕 · Whisper 离线转写"]
        ROUTER["Gemini-First 视觉与趋势引擎<br/>Gemini 原生视频 API (首选)<br/>Codex / 本地 Ollama (可选回退)"]
        STORE["原子持久化存储<br/>history.json · batches.json<br/>Windows 退避重试 · 14 天日备份"]
    end

    UI <-->|"REST API / CSV / 3列TSV"| SEC
    UI <-->|"window.postMessage<br/>(严格校验 meta + 端口)"| EXT
    EXT -->|"复用登录态安全拉片 (<=140MB)"| SEC
    SEC --> QUEUE
    QUEUE --> MEDIA --> ROUTER --> STORE
```

---

## 三、核心功能模块

| 模块 | 核心能力 | 业务价值 |
| --- | --- | --- |
| **单条视频深度拉片** | 自动识别 MKT 素材 ID / 抖音链接 / 在线直链 / 本地 MP4；结合 FFmpeg 切镜抽帧、声学 SFX 峰值、OCR 烧录字幕与 Faster-Whisper 离线口播转写，生成「黄金前 3 秒 + 逐段结构 + 底层跑量逻辑」报告 | 拒绝散文影评腔，输出编导一眼能复刻的镜头视角、冲突点与转化逻辑；同素材秒级命中历史缓存（零重复消耗 API） |
| **批量诊断合集与趋势研判** | 一次粘贴最多 50 条素材 ID/链接进入 4 路后台并发队列；全部完成后自动执行跨素材趋势聚合，按 **6 大买量方向** 输出占比分布、分大类核心公式、画风/人物拓展建议与同质化预警 | 10 分钟完成周会/月度 30~50 条素材批量拆解与趋势总结 |
| **3 列周报一键复制 / CSV 导出** | 一键复制标准 3 列 TSV（`设计ID \| 素材名 \| 素材节奏逻辑`）或导出 UTF-8 BOM CSV；自动剥离双 ID 前缀并保留 4 位年份、自动中和表格公式注入 | 直接 `Ctrl+V` 贴入飞书表格 / Excel 自动分列，无需二次清洗 |
| **可拖拽速览小窗** | 在合集趋势页或矩阵卡片上点击任意素材芯片，原地弹出可拖拽悬浮窗，支持视频试播、核心剧情与节奏摘要、`上一条/下一条` 连续审片及一键切入完整拆解页 | 审片与周会讲解无需反复跳转页面 |
| **好素材永久资产库** | 统一沉淀全团队分析记录与复盘合集，支持按星标、月份、6 大方向、口播/无口播、横竖屏多维筛选，支持「将当前筛选建为趋势合集（上限 50 条）」与分页加载 | 避免优秀创意随聊天记录沉没，形成可复用的团队创意资产库 |
| **三段式标准归档命名** | 新建合集强制按 `产品-月份渠道用途-负责人` 3 段式组合（记忆常用产品与姓名、实时预览、前后端统一 80 字符上限），支持 6 类合集归档 | 彻底解决团队合集命名随意、按月检索困难的问题 |
| **Chrome MV3 浏览器伴侣 (`v1.2.2`)** | 共用成员当前 Chrome 登录态自动检索与流式拉取企业素材平台 / 抖音原片；内置弹窗显式绑定工作台地址与重置控制 | 团队成员无需共享账号密码，零配置接入局域网工作台 |

---

## 四、工程质量与安全设计亮点

本项目经过**多模型红队对抗审计 + 独立回归复审（3 项 P0、14 项 P1、12 项 P2 全量清零）**，重点加固了以下生产级工程能力：

1. **多引擎 Gemini-First 优先级与额度防越权**：默认及兼容模式优先走 **Gemini 原生视频 API**（支持完整 MP4 音画直传与高 `maxOutputTokens` 趋势聚合），避免意外消耗其他高价模型 Key；局域网非本机客户端严禁绕过主机策略强切计费引擎。
2. **素材指纹防误删架构**：严格分离 `video_id`、`design_id` 与 `file_sha256`；当两条视频文件哈希不同或 `video_id` 不同时立即短路判异，根除「同设计单横竖屏多版本互相覆盖并物理删片」的隐患。
3. **Windows 生产环境持久化抗占用**：针对 Windows 杀软扫描/句柄占用导致的瞬时 `PermissionError`，读写封装 5 次指数退避原子替换，严格区分瞬时 IO 占用（抛错保护）与 JSON 损坏（隔离备份），每日快照在覆盖写入**之前**原子落盘并仅按 `YYYY-MM-DD` 清理。
4. **Chrome 扩展 TOFU 源锁定与防越权**：`bridge.js` 严格限定显式端口（`8765`/`8766`）与页面 `<meta name="xj-workbench" content="1" />` 验真；`background.js` 基于 `new URL().hostname` 严格域名校验与 `/api/meta` 工作台指纹验证，防止内网任意页面劫持上报地址或借用 Cookie 跨站抓数。
5. **全链路 Web 与数据安全纵深防御**：
   - `DELETE` 接口强制校验同源 `Origin`/`Referer` 或 `X-Requested-With: XMLHttpRequest`，并对星标好素材（`starred`）与置顶合集（`pinned`）返回 `409` 防误删保护；
   - `/api/meta` 自动脱敏代理账密（`user:pass@`）并对局域网非回环访客裁剪宿主机路径与私有拓扑；
   - 3 列 TSV/CSV 全面中和 `= + - @` 表格公式注入、转义英文双引号防吞列、清洗全列换行与制表符；
   - 服务端与扩展全路径强制 140MB / 200MB 流式体积上限、防 SSRF 逐跳公网 IP 校验、Windows 防火墙收敛至 `remoteip=localsubnet` 与 `icacls` 收紧凭证文件 ACL。
6. **状态机自愈与前端并发稳健性**：合集建组严格「先落盘、后入队」，服务重启自动自愈孤立 `queued/processing` 条目与僵死趋势生成态；前端跨视图请求引入单调递增序号防乱序覆盖、全局 2 路信号量限流扩展拉片并发、轮询刷新保留用户阅读 Tab 状态。

---

## 五、5 分钟快速启动指南

### 环境要求
- Python `3.10+`（推荐 `3.11`）
- 可用网络环境与 **Google AI Studio Gemini API Key**（可选本地/局域网 Ollama `qwen3-vl:8b` 或 OpenAI 兼容视觉接口）
- Chrome 浏览器（如需使用浏览器伴侣自动拉取内部素材平台视频）

### 1. 克隆并安装依赖

```bash
git clone https://github.com/weijuan1031/ua-creative-analysis-workbench.git
cd ua-creative-analysis-workbench

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium   # 可选：用于无头抓片与登录态管理
```

### 2. 配置环境变量（参考 `.env.example`）

```bash
# 本机单人模式（默认）
export XIANJIAN_ALLOW_LAN=0
export XIANJIAN_ENABLE_BATCH=1
export XIANJIAN_WORKERS=4
export XIANJIAN_PORT=8765
export MKT_ALLOWED_HOST=mkt.example.com   # 如需对接企业内部素材平台，替换为真实内网域名
export PYTHONUTF8=1

uvicorn app.main:app --host 127.0.0.1 --port 8765
```

浏览器访问 `http://127.0.0.1:8765`，点击右上角 **「引擎设置」** 填入 Gemini API Key（仅本机 `127.0.0.1` 管理员可修改配置，局域网同事不可见且不可改），即可拖入本地 MP4 或点击示例芯片体验完整拉片流程。

### 3. Windows / macOS 一键启动脚本

- **Windows 局域网前台并发启动**：双击 `start_windows_lan.bat`
- **Windows 无黑框后台常驻（含开机自启）**：双击 `start_windows_background.bat`（停止请运行 `stop_windows_background.bat`）
- **macOS 局域网并发启动**：双击 `start_macos_lan.command`（单机请运行 `start_macos_local.command`）
- **可选：Windows 显卡主机部署 Ollama + Qwen3-VL**：运行 `setup_windows_ollama.bat`

### 4. 加载 Chrome 伴侣插件（可选）

1. 在 Chrome 地址栏打开 `chrome://extensions`，开启右上角 **「开发者模式」**；
2. 点击 **「加载已解压的扩展程序」**，选择项目根目录下的 `chrome_extension/` 文件夹（或从工作台页面下载 `static/mkt_companion_ext.zip` 解压后加载）；
3. 如需对接企业内部素材管理平台，请同步将 `chrome_extension/background.js` 中的 `mkt.example.com` 替换为你的企业内部域名，并在扩展弹窗中点击 **「绑定当前工作台」**。

---

## 六、项目目录结构

```text
ua-creative-analysis-workbench/
├── app/
│   ├── main.py                 # FastAPI 路由、安全中间件、指纹去重、合集状态机、CSV 导出
│   ├── batch_manager.py        # 6 大类自动归类、Gemini-First 批量趋势聚合、原子持久化
│   ├── media_processor.py      # FFmpeg 切镜抽帧、声学 SFX 峰检测、OCR 与 Faster-Whisper ASR
│   ├── gemini_api_reserved.py  # Gemini 原生视频直传 API 与代理脱敏客户端
│   ├── codex_vision_client.py  # OpenAI 兼容多图视觉客户端（可选备用）
│   ├── ollama_client.py        # 本地/局域网 Ollama Qwen3-VL 客户端（可选备用）
│   ├── job_queue.py            # 4 路并发线程池与 Ollama GPU 串行锁
│   ├── ingest.py               # 链接识别、防 SSRF 校验与流式下载
│   ├── browser_fetcher.py      # Playwright 会话管理与安全流式拉片
│   ├── knowledge_base.py       # 买量命名解析、合规词检测与基准对比
│   ├── llm_analyzer.py         # 离线逻辑报告、Prompt 构建与报告导入解析
│   └── xianjian_kb.py          # 可自定义的游戏买量视觉词典与反散文写作规范（Demo 模板）
├── static/
│   ├── index.html              # 工作台单页应用骨架
│   ├── app.js                  # 交互状态机、速览小窗、好素材库、3 列周报 TSV
│   ├── style.css               # 亮/暗双主题样式系统
│   └── mkt_companion_ext.zip   # 与 chrome_extension/ 100% 同步的扩展安装包
├── chrome_extension/           # Chrome MV3 浏览器伴侣扩展源码 (v1.2.2)
├── knowledge/
│   └── demo_game_kb.json       # 公开演示用仙侠 RPG 示例知识库模板 (Example / Demo)
├── data/.gitkeep               # 运行时数据目录占位（已 .gitignore 排除所有实际数据与密钥）
├── .env.example                # 环境变量配置示例
├── TEAM_SOP.md                 # 团队日常使用 SOP 参考文档
└── requirements.txt            # Python 依赖清单
```

---

## 七、免责与脱敏说明

- 本仓库为公开技术作品集展示版本，已完成全面脱敏处理；
- `knowledge/demo_game_kb.json`、示例素材 ID（`100001`、`100002`）、示例域名（`mkt.example.com`）、示例内网地址（`192.168.1.100`）及行业指标基准均为**演示用虚拟占位数据（Example / Demo）**，不包含任何真实公司机密、真实投放数据、真实员工信息或有效 API 密钥；
- 使用第三方平台链接抓片功能时，请严格遵守目标平台服务条款与企业内部数据合规要求，工具内置合规约束，绝不绕过任何验证码或访问控制。
