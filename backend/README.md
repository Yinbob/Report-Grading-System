# Backend Setup Guide

实现细节与全站路由、查重流水线说明见仓库根目录 **`docs/系统技术文档.md`**；快检/查重 **HTTP 与 `.env` 参数** 见 **`app/plagiarism/quick_check_parameters.md`**（相对本目录为 `app/plagiarism/...`）。

## 初始化数据库

### 方法1：从backend目录运行（推荐）
```bash
cd backend
python init_db.py
```

### 方法2：使用模块方式运行
```bash
cd backend
python -m app.utils.init_db
```

### 方法3：从项目根目录运行
```bash
# Windows
cd backend

# Linux/Mac
cd backend && python init_db.py
```

## 启动服务器

### 方法1：使用run.py
```bash
cd backend
python run.py
```

### 方法2：使用uvicorn直接运行
```bash
cd backend
uvicorn app.main:app --reload --port 8000
```

## 环境配置

1. 创建 `.env` 文件（参考 `.env.example`）
2. 安装依赖：`pip install -r requirements.txt`（含查重流水线与 pytest；仅批改可跳过 Redis/Celery，但 pip 仍会安装 torch 等查重相关包）
3. 初始化数据库：`python init_db.py`
4. 启动服务器：`python run.py`

## 测试账号

初始化后会创建以下测试账号：
- **管理员**: username=`admin`, password=`admin123`
- **教师**: username=`teacher`, password=`teacher123`
- **学生**: username=`student`, password=`student123`

运行方法：
cd backend
python init_db.py
source venv/bin/activate
python3 run.py

