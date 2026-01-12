# 数据库重置脚本说明

## 功能

`reset_db_with_users.py` 脚本用于重置数据库，但会保留以下数据：
- ✅ 用户账号和密码
- ✅ 大模型配置信息（LLM Config）

## 使用方法

```bash
cd backend
python reset_db_with_users.py --yes
```

## 执行流程

1. **备份数据库**：将现有数据库备份到 `course_grading.db.backup`
2. **读取保留数据**：
   - 读取所有用户账号信息
   - 读取所有大模型配置信息
3. **删除数据库**：删除现有数据库文件
4. **重新创建表**：使用最新的模型定义重新创建所有表（包含新字段）
5. **恢复数据**：
   - 恢复用户账号（自动映射新旧用户ID）
   - 恢复大模型配置（根据用户ID映射）

## 注意事项

- ⚠️ **此操作会删除除用户账号和大模型配置外的所有数据**
- ⚠️ 执行前会自动备份数据库到 `course_grading.db.backup`
- ⚠️ 如果用户角色是 `ADMIN`，会自动转换为 `TEACHER`（因为系统只支持 `STUDENT` 和 `TEACHER`）

## 前端错误处理

前端已经实现了完善的错误处理机制：

1. **API 错误拦截**：
   - 401 错误：自动刷新 token
   - 403 错误：记录警告，不自动跳转
   - 其他错误：返回给调用方处理

2. **数据为空处理**：
   - 使用可选链操作符 `?.` 安全访问数据
   - 在数据为空时设置默认值（空数组、null等）
   - 显示友好的错误提示

3. **关键页面错误处理**：
   - `GradingWorkspace.jsx`：检查数据是否存在，404时显示警告而非错误
   - `SubmissionDetail.jsx`：分别处理不同API调用，失败时保留现有数据
   - `LLMConfig.jsx`：配置加载失败时显示空列表

## 验证

重置后验证：
```bash
# 检查字段是否存在
python -c "from sqlalchemy import inspect; from app.database import engine; inspector = inspect(engine); cols = [c['name'] for c in inspector.get_columns('grading_results')]; print('manual_scores_json exists:', 'manual_scores_json' in cols)"

# 测试查询
python -c "from app.database import SessionLocal; from app.models.grading import GradingResult; db = SessionLocal(); result = db.query(GradingResult).first(); print('OK'); db.close()"
```

