# 基于大模型的综述报告辅助批改系统（教师端）

面向教师的 Web 批改平台：支持批量上传综述报告（Word），基于**可配置的评分规则 + 大模型**自动生成扣分原因与改进建议，并提供人工复核、查重检测、统计分析与报告导出等能力。前端为教师端（`/teacher/*`），无需登录即可使用。

## 技术文档（实现细节）

设计与源码对照说明见 **`docs/系统技术文档.md`**（评分导出、批改流水线、查重、表格提取等）。**快检 / 查重环境变量与 HTTP 参数** 见 **`backend/app/plagiarism/quick_check_parameters.md`**（与 `config.py`、`quick_check.py` 同步维护）。`docs/项目源码全览.md` 为脚本生成的源码逐文件索引，可与本文对照阅读。

## 功能概览

- **批改中心**
  - 批量上传（支持单文件/文件夹）；**上传后默认立即批改**（后端支持 `auto_grade` 参数，当前前端固定为开启）
  - 批量批改任务：后台执行、前端轮询进度、失败统计
  - 统一列表管理：教师文档、批量批改结果

- **批改工作台**
  - 文档预览：将 `.docx` 转为 HTML，支持展示批注信息
  - 章节提取与对齐：提取文档章节内容，并通过大模型进行**章节名智能匹配**（文档章节 ↔ 评分规则章节）
  - AI 自动批改：按规则逐章输出扣分、理由、建议、示例，并汇总总分与总体建议
  - 人工批改：按“启用的评分规则”动态生成评分项，可一键应用 AI 建议分数/评语，保存为动态评分结果（JSON）
  - 元数据编辑：可编辑学号/姓名/课程/作业标题/文档标题等字段
  - 导出：支持导出 **PDF**（`/export/score-result-pdf`）；Word 导出接口（`/export/score-result`）存在，教师端主路径未接入

- **规则配置**
  - 新建/编辑/启用/停用评分规则（章节类型、满分、优先级、描述、提示词模板；`weight` 已废弃，后端恒为 1.0）
  - 批量调整规则优先级
  - **从评分说明文件中提取规则**：上传 `.docx/.txt/.md`，通过大模型抽取为规则 JSON（可再导入/调整）
  - 规则测试：对单条规则上传测试文档，查看提示词与模型返回的结构化结果

- **大模型配置（LLM Config）**
  - 支持在数据库中配置并切换激活的模型供应商/模型名/API Base/API Key/超时/重试策略
  - 同时支持通过 `backend/.env` 配置默认 LLM（也支持针对“文件名提取/文档提取/规则提取”等专用配置项）

- **快速查重**（独立页面 `/teacher/quick-check`）
  - 上传 Word，与历史文档库对比；支持批量文件互相对比
  - 混合流水线与纯大模型路径可选（异步任务 + 轮询）
  - 展示相似片段与相似度明细

- **数据统计与导出**
  - 统计分析（Analytics）：扣分表/得分表 CSV、批量批改报告 ZIP 等（基于教师文档与批量批改结果）
  - 批量查重报告 Word/CSV：后端提供 `/export/batch-check-word`、`/export/batch-check-csv`，**快检页尚未接入导出按钮**

- **数据库配置**
  - 教师端页面可测试 MySQL 连通性，并将 `DATABASE_URL` 写入 `backend/.env`（修改后须重启后端）

- **个人信息**
  - `/teacher/profile`：本地使用说明页（无需登录）

- **审计（预留）**
  - 后端已提供 `/api/audit-logs` 只读接口与 `audit_logs` 表结构；业务侧尚未调用写入逻辑，前端暂无对应页面

## 技术栈

### 后端

- **Web 框架**：FastAPI
- **数据库/ORM**：SQLite + SQLAlchemy（默认 SQLite；可通过 `DATABASE_URL` 切换 **MySQL**，需安装 `pymysql` 并配置连接串；也可在教师端「数据库配置」页写入）
- **异步与网络**：httpx、后台任务（FastAPI `BackgroundTasks`）；批量批改进度为**前端轮询**；快检部分接口支持 SSE（`sse-starlette`）
- **文档处理**
  - Word 解析：`python-docx`
  - `.doc` → `.docx`：通过 LibreOffice（`soffice --headless`）转换（可选）
  - PDF 报告：`reportlab`
  - PDF/图像工具：`pymupdf`、`pillow`
- **数据处理**：pandas（统计分析 CSV 导出）

### 前端

- **框架**：React 18
- **构建工具**：Vite（开发端口默认 `3000`，并配置 `/api` 反向代理到后端 `8000`）
- **UI**：Ant Design
- **路由**：React Router
- **HTTP**：Axios
- **图表**：Recharts

## 运行项目（本地开发）

### 环境要求

- Python **3.9+**
- Node.js **16+**
- **Redis**：查重流水线与部分任务状态依赖 `PLAGIARISM_REDIS_URL`（见 `backend/.env.example`）
- （可选）**Celery worker**：`/api/v1/papers/*` 异步查重提交依赖 Redis + 运行中的 Celery（`app.plagiarism.celery_app`）；教师端主路径的 quick-check 异步接口另有实现，不必强依赖 worker
- （可选）LibreOffice：用于 `.doc` 文件转换（如果你只上传 `.docx` 可不装）

### 后端启动（Windows 示例）

在仓库根目录执行：

```bash
cd backend
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

创建 `backend/.env`（应用从 `backend/.env` 加载配置，见 `app/config.py`）：

1. **复制** `backend/.env.example` 为 `backend/.env`。示例文件中已列出查重流水线**必填**的 `PLAGIARISM_*` 等变量；若缺少这些项，应用无法启动。
2. 需要**自动批改**时，在 `.env` 中设置或取消注释 LLM 相关项，例如：

```env
LLM_API_KEY=sk-your-api-key
LLM_API_BASE=https://api.deepseek.com
LLM_MODEL=deepseek-chat
LLM_TIMEOUT=60
LLM_MAX_RETRIES=3
# 可选：章节批改温度、同章并行调用次数（默认见 config.py）
# LLM_GRADING_TEMPERATURE=0
# GRADE_SECTION_VOTE_ATTEMPTS=1
```

数据库、上传目录等也可在 `.env` 中覆盖；未设置时使用 `config.py` 中的默认值（SQLite 库文件位于 `backend` 目录下）。

启动服务（任选其一）：

```bash
python run.py
# 或
uvicorn app.main:app --reload --port 8000
```

### 前端启动

```bash
cd frontend
npm install
npm run dev
```

前端地址：`http://localhost:3000`  
后端接口：`http://localhost:8000`（前端通过 Vite 代理访问 `/api`）

## API 文档

后端启动后可访问：

- Swagger UI：`http://localhost:8000/docs`
- ReDoc：`http://localhost:8000/redoc`

## 文件格式与关键约束

- **批改/查重上传**：主要面向 `.docx`（也支持上传 `.doc`，但需要安装 LibreOffice 才能自动转换）
- **规则提取上传**：支持 `.docx/.txt/.md`
- **上传大小**
  - **批改中心批量上传**（`/submissions/batch-upload`）与 **快速查重** 使用 **`MAX_FILE_SIZE`**（`backend/.env` / `config.py`，默认 10MB；前端批改中心亦在客户端校验 10MB）。
  - **历史文档入库**（`history_docs.py`）对单次上传另有 **100MB** 硬编码上限。
  - 独立接口 **`/api/batch/*`**（`batch.py`，非教师端主上传路径）单文件上限亦为 **100MB**，与上两项独立。

## 架构要点（便于二次开发）

- **动态规则驱动**：评分项由 `GradingRule` 表中启用的规则集合决定，前端评分表单与后端导出/统计按规则动态构建。
- **总分计算**：当前各章节得分**直接相加**；规则表中的 `weight` 字段在批改/合并路径下**不再参与加权**（见 `app/core/grading_score.py`、`app/utils/grading_merge.py`）。
- **批改 LLM**：可通过 `LLM_GRADING_TEMPERATURE`、`GRADE_SECTION_VOTE_ATTEMPTS` 等调节行为（见 `backend/app/config.py`）。当 `GRADE_SECTION_VOTE_ATTEMPTS`>1 时，同一章会并行多次调用模型；`grading_failed` 的轮次不参与聚合，对有效轮次的扣分：**2 次取算术平均**，**≥3 次取中位数**（见 `app/core/llm_integration/client.py`）。
- **章节智能匹配**：自动批改时会先提取文档章节，再用大模型将“文档章节名”映射到“规则章节类型”，减少不同模板/不同命名带来的不一致问题。
- **批量任务可观测**：批量批改会落库任务记录，可查询当前任务、任务进度与失败列表，前端基于轮询展示进度。

## 目录结构（简化）

```
course/
├── backend/
│   ├── app/
│   │   ├── api/                # FastAPI 路由（submissions / grading / rules / batch / quick_check / export / files / document_preview / analytics / llm_config / audit_logs / history_docs / database_connection / papers_v1 / tools_chat 等）
│   │   ├── core/               # 核心能力（文件处理、元数据与结构提取、LLM 集成、自动批改、查重、PDF生成等）
│   │   ├── models/             # ORM 模型
│   │   ├── schemas/            # Pydantic schemas
│   │   ├── utils/              # 日志、合并与文本工具、异常处理等
│   │   ├── config.py           # 配置（从 backend/.env 加载）
│   │   └── main.py             # 应用入口（挂载路由与中间件）
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── layouts/            # 教师端布局与路由
│   │   ├── pages/teacher/      # 批改中心/工作台/统计/规则/LLM配置/数据库配置等
│   │   ├── pages/QuickCheck.jsx
│   │   ├── pages/Profile.jsx
│   │   └── services/api.js     # Axios 实例（baseURL=/api）
│   └── vite.config.js          # 代理 /api -> http://localhost:8000
└── README.md
```

## 常见问题

### 1) 自动批改提示“没有启用的评分规则”

请先在“规则配置”页面创建并启用至少 1 条规则；系统的评分项来自规则表，未启用规则时无法批改。

### 2) 上传 `.doc` 报错或转换失败

`.doc` 需要 LibreOffice 的 `soffice` 命令可用（并在 PATH 中）。推荐做法是直接将文件另存为 `.docx` 后上传。

### 3) 前端请求后端 404 / 跨域

本项目默认依赖 Vite 代理：前端通过 `/api/*` 访问后端。请确认后端运行在 `8000`，且 `frontend/vite.config.js` 的代理目标正确。
