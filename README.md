# 基于大模型的综述报告辅助批改系统（教师端）

面向教师的 Web 批改平台：支持批量上传综述报告（Word），基于**可配置的评分规则 + 大模型**自动生成扣分原因与改进建议，并提供人工复核、查重检测、统计分析与报告导出等能力。前端为教师端（`/teacher/*`），无需登录即可使用。

## 功能概览

- **批改中心**
  - 批量上传（支持单文件/文件夹）并可选择“上传后立即批改”
  - 批量批改任务：后台执行、前端轮询进度、失败统计
  - 统一列表管理：教师文档、批量批改结果

- **批改工作台**
  - 文档预览：将 `.docx` 转为 HTML，支持展示批注信息
  - 章节提取与对齐：提取文档章节内容，并通过大模型进行**章节名智能匹配**（文档章节 ↔ 评分规则章节）
  - AI 自动批改：按规则逐章输出扣分、理由、建议、示例与置信度，并汇总总分与总体建议
  - 人工批改：按“启用的评分规则”动态生成评分项，可一键应用 AI 建议分数/评语，保存为动态评分结果（JSON）
  - 查重：支持对提交/批量结果进行相似度检测，并展示相似片段
  - 元数据编辑：可编辑学号/姓名/课程/作业标题/文档标题等字段
  - 导出：支持导出 PDF（以及部分场景下的 Word）

- **规则配置**
  - 新建/编辑/启用/停用评分规则（章节类型、满分、权重、优先级、描述、提示词模板）
  - 批量调整规则优先级
  - **从评分说明文件中提取规则**：上传 `.docx/.txt/.md`，通过大模型抽取为规则 JSON（可再导入/调整）
  - 规则测试：对单条规则上传测试文档，查看提示词与模型返回的结构化结果

- **大模型配置（LLM Config）**
  - 支持在数据库中配置并切换激活的模型供应商/模型名/API Base/API Key/超时/重试策略
  - 同时支持通过 `backend/.env` 配置默认 LLM（也支持针对“文件名提取/文档提取/规则提取”等专用配置项）

- **快速查重 / 快速评分**
  - 快速查重：上传 Word，与历史文档库对比；支持批量文件互相对比
  - 快速评分：基于内置的“默认评分标准”快速给出一份评分与理由（用于快速评估/演示）

- **数据统计与导出**
  - 统计分析（Analytics）：按作业维度的提交/批改/分布统计等接口
  - 导出（Export）：得分表、扣分表、批量查重报告（Word/CSV）、批量导出所有报告 ZIP 等

- **审计**
  - 审计日志：记录关键操作（用于追踪与回溯）

## 技术栈

### 后端

- **Web 框架**：FastAPI
- **数据库/ORM**：SQLite + SQLAlchemy（可通过 `DATABASE_URL` 切换 PostgreSQL/MySQL）
- **异步与网络**：httpx、后台任务（FastAPI `BackgroundTasks`）、SSE（`sse-starlette`，用于进度流）
- **文档处理**
  - Word 解析：`python-docx`
  - `.doc` → `.docx`：通过 LibreOffice（`soffice --headless`）转换（可选）
  - PDF 报告：`reportlab`
  - PDF/图像工具：`pymupdf`、`pillow`
- **数据处理**：pandas、openpyxl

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
- （可选）LibreOffice：用于 `.doc` 文件转换（如果你只上传 `.docx` 可不装）

### 后端启动（Windows 示例）

在仓库根目录执行：

```bash
cd backend
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

创建 `backend/.env`（项目会自动从该路径加载环境变量）：

```env
# 数据库（默认SQLite）
DATABASE_URL=sqlite:///./course_grading.db

# 文件上传目录
UPLOAD_DIR=./uploads
MAX_FILE_SIZE=10485760

# LLM 默认配置（用于批改等）
LLM_API_KEY=sk-your-api-key
LLM_API_BASE=https://api.deepseek.com
LLM_MODEL=deepseek-chat
LLM_TIMEOUT=60
LLM_MAX_RETRIES=3
```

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
  - 普通上传大小默认由 `MAX_FILE_SIZE` 控制（默认 10MB）
  - 快速查重接口对单文件放宽到 100MB（见接口实现）

## 架构要点（便于二次开发）

- **动态规则驱动**：评分项由 `GradingRule` 表中启用的规则集合决定，前端评分表单与后端导出/统计按规则动态构建。
- **章节智能匹配**：自动批改时会先提取文档章节，再用大模型将“文档章节名”映射到“规则章节类型”，减少不同模板/不同命名带来的不一致问题。
- **批量任务可观测**：批量批改会落库任务记录，可查询当前任务、任务进度与失败列表，前端基于轮询展示进度。

## 目录结构（简化）

```
course/
├── backend/
│   ├── app/
│   │   ├── api/                # FastAPI 路由（grading / rules / quick-check / similarity / export / files / document 等）
│   │   ├── core/               # 核心能力（文件处理、元数据与结构提取、LLM 集成、自动批改、查重、PDF生成等）
│   │   ├── models/             # ORM 模型
│   │   ├── schemas/            # Pydantic schemas
│   │   ├── utils/              # 日志、校验、异常处理等
│   │   ├── config.py           # 配置（从 backend/.env 加载）
│   │   └── main.py             # 应用入口（挂载路由与中间件）
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── layouts/            # 教师端布局与路由
│   │   ├── pages/teacher/      # 教师端页面（批改中心/工作台/统计/规则/LLM配置等）
│   │   ├── pages/QuickCheck.jsx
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

## 许可证

MIT License
