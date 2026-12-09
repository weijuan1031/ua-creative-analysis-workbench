# 创意买量拉片工作台 · UA Creative Analysis Workbench (`v2.0.0`)

> **An AI-Powered Multi-Team Game UA Video Breakdown, Performance Attribution Dashboard & Good-Asset Archive Workbench**
>
> 面向 40+ 人规模游戏买量创意与投放团队（创意组 / 设计组 / 渠道投放 / 管理复盘）的一站式多模态视频拉片、投放数据真实回本归因、批量趋势研判与好素材资产沉淀平台（FastAPI + SQLite WAL + Vanilla JS + FFmpeg + Whisper ASR + Gemini Multimodal API + Chrome MV3 Dual-Backend Companion Extension `v1.2.7`）。

---

## 一、v2.0.0 重大更新亮点

- **40 人多业务小组隔离与三级权限体系**：支持 `创意组 / 设计组 / 投放（头条）/ 投放（腾讯）/ 管理/其他` 5 个业务小组，管理员后台统一分发/重置小组专属邀请码；单条诊断与批量复盘合集（含投放数据看板）全面支持 **仅自己可见（私人）/ 组内分享（可选多组）/ 全组公开（汇报用）** 随时切换。
- **SQLite WAL 持久化、每日热备与 30 天冷热分层**：从单文件 JSON 升级为并发安全的 SQLite WAL 存储（`BEGIN IMMEDIATE` 事务保护 + 每日在线热备 + 文件权限收紧），支持 30 天冷热 MP4 视频缓存清理（仅释放旧未标星/未公开视频原片，所有拆解报告、关键帧、好素材与公开合集永久留存）。
- **6 路按人公平轮转并发队列 + Gemini 多 Key 轮询池**：多人同时提交大批量任务时按提交人公平轮转调度，杜绝单人塞满队列；支持多 Gemini API Key 自动轮询容错。
- **飞书表格免导出粘贴 & 多 Sheet Excel 投放数据看板**：支持直接从飞书表格/Excel 框选复制粘贴（自动解析 HTML `rowspan`/`colspan` 与多区块如 `小游戏`/`IOS` 拆分勾选）或上传多 Sheet `.xlsx`/`.csv`，自动按 **AI 实看内容类型** 聚合真实消耗、加权次留/3留/7留、真实期内回本与 ARPU，自动剥离「撞大 R / 极小样本」水分并支持点击代表原片同屏播放。
- **Chrome MV3 双后台伴侣 `v1.2.7`**：同时支持内部 MKT 与宙斯（Zeus）双资产后台复用个人 Chrome 登录态拉片（互不踢号）；内置**双层防登录弹窗风暴熔断**（掉登录仅弹 1 窗并自动暂停队列，登录后一键重试恢复）；支持网页顶栏与插件弹窗双入口一键下载 `.zip` 与直跳 `chrome://extensions`。
- **可输入且团队自动沉淀的「产品」下拉组件**：新建批量合集支持选择常用游戏或直接输入任意新游戏名，提交后自动去重写入团队共享产品库供全组复用；后台来源二选一与拆解模式三选一强校验。

---

## 二、系统架构总览

```mermaid
flowchart LR
    subgraph Client["40+ 团队成员浏览器（LAN 共享 / 本机）"]
        UI["Web 工作台<br/>Vanilla HTML/CSS/JS<br/>权限隔离 · 投放看板 · 速览小窗 · 好素材库"]
        EXT["Chrome MV3 双后台伴侣 v1.2.7<br/>TOFU + HMAC 源绑定 · 防登录弹窗熔断<br/>一键更新 & 直跳 chrome://extensions"]
    end

    subgraph Backend["FastAPI 局域网并发服务 (:8765)"]
        SEC["安全与认证层<br/>PBKDF2 会话认证 · 小组邀请码<br/>三级可见度鉴权 · CSRF / 防 SSRF"]
        QUEUE["6 路按人公平轮转队列<br/>Per-User Fair Round-Robin<br/>Ollama GPU 串行保护"]
        MEDIA["音画解析流水线<br/>FFmpeg 切镜抽帧 · 声学瞬态峰<br/>OCR 字幕 · Whisper 离线转写"]
        METRICS["投放数据解析与归因引擎<br/>飞书 HTML/TSV 多区块拆分 · 多 Sheet XLSX<br/>去大 R 水分 · AI 标签聚合归因"]
        ROUTER["Gemini-First 多 Key 视觉引擎<br/>Gemini 原生视频 API 轮询池 (首选)<br/>Codex / 本地 Ollama (可选回退)"]
        STORE["SQLite WAL 持久化层<br/>records · batches · batch_metrics_store<br/>每日在线热备 · 30 天冷热 MP4 清理"]
    end

    UI <-->|"REST API / TSV / CSV"| SEC
    UI <-->|"window.postMessage<br/>(严格校验源与版本)"| EXT
    EXT -->|"复用登录态双后台拉片 (<=140MB)"| SEC
    SEC --> QUEUE
    SEC --> METRICS
    QUEUE --> MEDIA --> ROUTER --> STORE
    METRICS --> STORE
```

---

## 三、核心功能模块

| 模块 | 核心能力 | 业务价值 |
| --- | --- | --- |
| **40 人多组权限与账号管理** | PBKDF2 密码认证、5 组专属邀请码注册激活、单条/合集三级可见度（私人 / 指定多组 / 全组公开）一键切换、管理员成员与存储面板 | 支撑多小组并行测片与汇报直投，既保数据隔离又不阻断跨组复用 |
| **单条视频深度拉片** | 支持 MKT / 宙斯设计 ID、抖音链接、本地 MP4 拖拽；结合 FFmpeg 切镜抽帧、前 3 秒声浪瞬态、OCR 字幕与 Whisper 转写，输出结构化拆解与悬浮审片台 | 拒绝散文影评腔，输出编导可直接复刻的镜头视角、钩子与转化逻辑；历史已拆 0.1 秒秒调 |
| **批量诊断合集与趋势研判** | 一次粘贴最多 50 条素材 ID/链接进入 6 路公平并发队列；可输入并自动沉淀团队产品名；自动生成 6 大买量方向占比、分大类核心公式与拓展建议 | 分钟级完成周会/月度 30~50 条素材批量拆解与趋势汇总 |
| **飞书/Excel 投放数据看板** | 免导出直接粘贴飞书表格（自动拆分多区块勾选）或传多 Sheet Excel；自动剔除撞大 R 噪点并可切全量口径；按 AI 实看标签汇总真实回本并挂接代表原片同屏播放 | 彻底打通「投放数据表格」与「素材原片拉片」，汇报不切屏 |
| **3 列周报一键复制 / CSV 导出** | 一键复制标准 3 列 TSV（`设计ID \| 素材名 \| 素材节奏逻辑`）或导出 UTF-8 BOM CSV；自动清洗换行与中和表格公式注入 | 直接粘贴进飞书多维表格 / Excel 自动分列 |
| **好素材资产库与防误删** | 按星标、6 大流派、月份、口播/实机、横竖屏与权限范围多维筛选；支持将筛选结果一键建新趋势合集；标星好素材与置顶合集自带防误删锁定 | 避免优秀创意随聊天记录流失，沉淀团队长期资产 |
| **Chrome MV3 双后台伴侣 (`v1.2.7`)** | 复用个人 Chrome 的 MKT 与宙斯双后台登录态拉片；内置掉登录单窗熔断与 60 秒冷却；顶栏/插件弹窗双入口一键下载升级与直跳扩展页 | 团队成员免共享账号、互不踢号、升级零门槛 |

---

## 四、快速开始

### 1. 环境准备
- Python 3.9+（推荐 3.11），系统安装 `ffmpeg` / `ffprobe`
- 拷贝 `.env.example` 参考配置环境变量（如需对接自有企业素材平台，可配置 `MKT_ALLOWED_HOST`、`ZEUS_ALLOWED_HOST`、`ZEUS_CDN_HOST`）

### 2. 安装依赖与启动

```bash
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 本机单人启动
python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8765

# 局域网 6 并发团队模式
XIANJIAN_ALLOW_LAN=1 XIANJIAN_WORKERS=6 XIANJIAN_ENABLE_BATCH=1 \
  python3 -m uvicorn app.main:app --host 0.0.0.0 --port 8765
```

- **Windows 快捷脚本**：双击 `start_windows_background.bat` 无黑框常驻，停服用 `stop_windows_background.bat`。
- **macOS 快捷脚本**：双击 `start_macos_local.command` 或 `start_macos_lan.command`。
- **首次初始化管理员**：访问 `http://127.0.0.1:8765` 完成首个管理员账号注册后，即可在右上角「成员与存储管理」中复制各业务小组邀请码分发给团队成员。

---

## 五、团队使用指南与安全设计

- 完整团队操作 SOP 请参阅 [TEAM_SOP.md](./TEAM_SOP.md)。
- **安全边界**：本开源脱敏版已移除所有真实企业域名、内网 IP、密钥、业务游戏专有词典与运行数据；所有默认示例域名均为 `*.example.com`，API Key 与登录态仅保存在本地 `data/` 目录（已被 `.gitignore` 严格忽略）。
