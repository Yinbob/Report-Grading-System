<<<<<<< HEAD
# 基于大模型的综述报告批改系统

## 项目简介

本系统是一个专门针对《学科前沿》等课程综述报告批改的智能化平台，通过大模型技术辅助教师批改，减轻教师工作负担，统一批改标准，为学生提供即时、细致的反馈。

## 技术栈

### 后端
- **框架**: FastAPI
- **数据库**: SQLite (可切换为 PostgreSQL/MySQL)
- **ORM**: SQLAlchemy
- **认证**: JWT
- **文件处理**: python-docx
- **数据分析**: pandas

### 前端
- **框架**: React 18
- **构建工具**: Vite
- **UI组件库**: Ant Design
- **路由**: React Router
- **HTTP客户端**: Axios
- **图表**: Recharts

## 项目结构

```
course/
├── backend/                 # 后端代码
│   ├── app/
│   │   ├── api/            # API路由
│   │   ├── core/           # 核心服务模块
│   │   │   ├── auth/       # 认证授权
│   │   │   ├── file_processor/  # 文件处理
│   │   │   ├── metadata_extractor/  # 元数据提取
│   │   │   ├── llm_integration/     # 大模型集成
│   │   │   ├── auto_grading/        # 自动批改
│   │   │   └── workflow/            # 工作流管理
│   │   ├── models/         # 数据库模型
│   │   ├── schemas/        # Pydantic schemas
│   │   ├── config.py       # 配置文件
│   │   ├── database.py     # 数据库连接
│   │   └── main.py         # 应用入口
│   └── requirements.txt    # Python依赖
├── frontend/               # 前端代码
│   ├── src/
│   │   ├── components/     # 公共组件
│   │   ├── pages/         # 页面组件
│   │   │   ├── student/   # 学生端页面
│   │   │   └── teacher/   # 教师端页面
│   │   ├── layouts/       # 布局组件
│   │   ├── contexts/       # React Context
│   │   ├── services/      # API服务
│   │   └── App.jsx        # 根组件
│   ├── package.json
│   └── vite.config.js
└── README.md
```

## 功能特性

### 学生端功能
- ✅ 查看所属班级和课程
- ✅ 查看作业列表
- ✅ 提交作业（支持版本管理）
- ✅ 查看批改结果和详细反馈
- ✅ 查看历史提交记录

### 教师端功能
- ✅ 管理班级（创建、查看、编辑）
- ✅ 发布作业到指定班级
- ✅ 批改作业（支持AI辅助和手动批改）
- ✅ 配置评分规则和提示词
- ✅ 查看统计数据并导出CSV
- ✅ 管理学生作业提交状态

### 核心功能
- ✅ AI自动批改（基于大模型）
- ✅ 8个评分指标体系
- ✅ 批改工作流管理
- ✅ 文件上传和版本管理
- ✅ 元数据自动提取
- ✅ 成绩统计和可视化
- ✅ CSV导出功能

## 快速开始

### 环境要求

- Python 3.9+
- Node.js 16+
- npm 或 yarn

### 后端设置

1. 进入后端目录：
```bash
cd backend
```

2. 创建虚拟环境（推荐）：
```bash
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
```

3. 安装依赖：
```bash
pip install -r requirements.txt
```

4. **配置大模型 API Key（重要）**：
   
   复制环境变量示例文件：
   ```bash
   cp env.example .env
   ```
   
   编辑 `.env` 文件，设置你的大模型 API Key：
   ```env
   LLM_API_KEY=sk-your-api-key-here
   LLM_API_BASE=https://api.deepseek.com
   LLM_MODEL=deepseek-chat
   ```
   
   **支持的平台**：
   - DeepSeek: https://platform.deepseek.com/ （推荐，性价比高）
   - OpenAI: https://platform.openai.com/
   - 其他兼容 OpenAI API 格式的平台
   
   ⚠️ **注意**：如果没有配置 `LLM_API_KEY`，自动批改功能将无法使用，系统会提示错误信息。

5. 初始化数据库：
```bash
python -c "from app.database import Base, engine; Base.metadata.create_all(bind=engine)"
```

6. 运行后端服务：
```bash
uvicorn app.main:app --reload --port 8000
```

### 前端设置

1. 进入前端目录：
```bash
cd frontend
```

2. 安装依赖：
```bash
npm install
```

3. 运行开发服务器：
```bash
npm run dev
```

前端将在 http://localhost:3000 运行

## API文档

启动后端服务后，访问以下地址查看API文档：
- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

## 数据库模型

### 核心表结构

- **users**: 用户表（学生、教师）
- **classes**: 班级表
- **class_students**: 班级-学生关联表
- **class_teachers**: 班级-教师关联表
- **assignments**: 作业表
- **assignment_classes**: 作业-班级关联表
- **submissions**: 提交表
- **submission_versions**: 提交版本表
- **grading_results**: 批改结果表
- **grading_rules**: 评分规则表
- **grading_history**: 批改历史表

## 评分指标体系

系统采用8个评分指标：

1. **专业术语** (10分)
2. **发展历史** (10分)
3. **理论介绍** (10分)
4. **应用案例** (10分)
5. **未来趋势** (10分)
6. **参考文献** (10分)
7. **结构规范** (10分)
8. **语言表达** (10分)

**总分**: 80分

## 大模型集成

系统支持多种大模型API，默认使用DeepSeek。

### 配置说明

1. **创建 `.env` 文件**（在 `backend/` 目录下）：
   ```bash
   cp env.example .env
   ```

2. **设置 API Key**：
   ```bash
   LLM_API_KEY=sk-your-api-key-here
   LLM_API_BASE=https://api.deepseek.com
   LLM_MODEL=deepseek-chat
   ```

3. **支持的模型提供商**：
   - **DeepSeek** (推荐): https://platform.deepseek.com/
     - API Base: `https://api.deepseek.com`
     - Model: `deepseek-chat`
   - **OpenAI**: https://platform.openai.com/
     - API Base: `https://api.openai.com`
     - Model: `gpt-3.5-turbo` 或 `gpt-4`
   - **其他兼容 OpenAI API 格式的平台**

### 使用说明

- 如果没有配置 `LLM_API_KEY`，系统会在尝试使用自动批改时提示错误
- API Key 通过环境变量或 `.env` 文件加载
- 系统会自动验证 API Key 是否配置，并提供友好的错误提示

## 部署说明

### 生产环境部署

1. **后端部署**：
   - 使用 Gunicorn + Uvicorn workers
   - 配置 Nginx 反向代理
   - 使用 PostgreSQL 数据库
   - 设置环境变量

2. **前端部署**：
   - 构建生产版本：`npm run build`
   - 部署到 Nginx 或静态文件服务器
   - 配置 API 代理

### Docker 部署（可选）

可以创建 Dockerfile 和 docker-compose.yml 进行容器化部署。

## 开发指南

### 添加新功能

1. **后端**：
   - 在 `app/models/` 中添加数据模型
   - 在 `app/schemas/` 中添加 Pydantic schemas
   - 在 `app/api/` 中添加API路由
   - 在 `app/core/` 中添加核心业务逻辑

2. **前端**：
   - 在 `src/pages/` 中添加新页面
   - 在 `src/services/` 中添加API调用
   - 更新路由配置

### 代码规范

- 后端：遵循 PEP 8 Python代码规范
- 前端：使用 ESLint 和 Prettier
- 提交信息：使用清晰的提交信息

## 常见问题

### Q: 如何配置大模型API？
A: 在 `.env` 文件中设置 `LLM_API_KEY` 和 `LLM_API_BASE`。

### Q: 支持哪些文件格式？
A: 目前仅支持 `.docx` 格式的Word文档。

### Q: 如何添加新的评分规则？
A: 在教师端的"规则配置"页面添加新规则，配置提示词模板。

### Q: 数据库可以切换吗？
A: 可以，修改 `DATABASE_URL` 配置即可，支持 SQLite、PostgreSQL、MySQL。

## 许可证

MIT License

## 贡献

欢迎提交 Issue 和 Pull Request！

## 联系方式

如有问题，请提交 Issue 或联系项目维护者。

=======
# zsbgpgxt

#### 介绍
{**以下是 Gitee 平台说明，您可以替换此简介**
Gitee 是 OSCHINA 推出的基于 Git 的代码托管平台（同时支持 SVN）。专为开发者提供稳定、高效、安全的云端软件开发协作平台
无论是个人、团队、或是企业，都能够用 Gitee 实现代码托管、项目管理、协作开发。企业项目请看 [https://gitee.com/enterprises](https://gitee.com/enterprises)}

#### 软件架构
软件架构说明


#### 安装教程

1.  xxxx
2.  xxxx
3.  xxxx

#### 使用说明

1.  xxxx
2.  xxxx
3.  xxxx

#### 参与贡献

1.  Fork 本仓库
2.  新建 Feat_xxx 分支
3.  提交代码
4.  新建 Pull Request


#### 特技

1.  使用 Readme\_XXX.md 来支持不同的语言，例如 Readme\_en.md, Readme\_zh.md
2.  Gitee 官方博客 [blog.gitee.com](https://blog.gitee.com)
3.  你可以 [https://gitee.com/explore](https://gitee.com/explore) 这个地址来了解 Gitee 上的优秀开源项目
4.  [GVP](https://gitee.com/gvp) 全称是 Gitee 最有价值开源项目，是综合评定出的优秀开源项目
5.  Gitee 官方提供的使用手册 [https://gitee.com/help](https://gitee.com/help)
6.  Gitee 封面人物是一档用来展示 Gitee 会员风采的栏目 [https://gitee.com/gitee-stars/](https://gitee.com/gitee-stars/)
>>>>>>> 34c62dda7c9bb74a42727d60d54c9f1e162233d6
