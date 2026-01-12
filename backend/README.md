# Backend Setup Guide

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
python init_db.py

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
2. 安装依赖：`pip install -r requirements.txt`
3. 初始化数据库：`python init_db.py`
4. 启动服务器：`python run.py`

## 测试账号

初始化后会创建以下测试账号：
- **管理员**: username=`admin`, password=`admin123`
- **教师**: username=`teacher`, password=`teacher123`
- **学生**: username=`student`, password=`student123`

