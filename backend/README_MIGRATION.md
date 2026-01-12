# 数据库迁移说明

## 迁移内容

本次迁移需要更新数据库结构以支持以下功能：
1. **LLM配置多配置支持**：允许一个用户创建多个LLM配置
2. **查重功能**：添加查重结果存储字段

## 需要修改的表

### 1. `user_llm_configs` 表

**变更：**
- ✅ 添加 `config_name` 字段（VARCHAR，默认值：'默认配置'）
- ⚠️ 移除 `user_id` 字段的 `UNIQUE` 约束

**SQLite 特殊说明：**
SQLite 不支持直接删除约束，需要重建表。如果表中已有数据，请使用 `migrate_sqlite_manual.sql` 脚本。

### 2. `submission_versions` 表

**变更：**
- ✅ 添加 `similarity_check_json` 字段（TEXT，可为空）

## 迁移方法

### 方法1：使用 Python 迁移脚本（推荐）

```bash
cd course/backend
python migrate_add_similarity_and_llm_config.py
```

此脚本会：
- 自动检测数据库类型（SQLite/PostgreSQL/MySQL）
- 检查字段是否存在，避免重复添加
- 安全地执行迁移

### 方法2：手动执行 SQL（SQLite）

如果使用 SQLite 且需要移除 `user_id` 的 unique 约束：

```bash
sqlite3 course_grading.db < migrate_sqlite_manual.sql
```

**注意：** 执行前请备份数据库！

### 方法3：重新初始化数据库（仅开发环境）

如果数据库中没有重要数据，可以删除数据库文件后重新初始化：

```bash
cd course/backend
# 备份现有数据库（可选）
cp course_grading.db course_grading.db.backup

# 删除数据库文件
rm course_grading.db  # Linux/Mac
# 或
del course_grading.db  # Windows

# 重新初始化
python init_db.py
```

## 验证迁移

迁移完成后，可以通过以下方式验证：

### 1. 检查表结构

**SQLite:**
```sql
.schema user_llm_configs
.schema submission_versions
```

**PostgreSQL:**
```sql
\d user_llm_configs
\d submission_versions
```

### 2. 检查字段是否存在

**SQLite:**
```sql
PRAGMA table_info(user_llm_configs);
PRAGMA table_info(submission_versions);
```

**PostgreSQL:**
```sql
SELECT column_name, data_type 
FROM information_schema.columns 
WHERE table_name = 'user_llm_configs';
```

### 3. 测试功能

1. 启动应用
2. 登录教师账号
3. 访问"大模型配置"页面，尝试创建多个配置
4. 访问批改工作台，测试查重功能

## 回滚（如果需要）

如果迁移出现问题，可以：

1. **恢复备份的数据库文件**
2. **手动删除添加的字段**（如果已添加）：
   ```sql
   -- SQLite 不支持删除列，需要重建表
   -- PostgreSQL/MySQL:
   ALTER TABLE user_llm_configs DROP COLUMN config_name;
   ALTER TABLE submission_versions DROP COLUMN similarity_check_json;
   ```

## 常见问题

### Q: 迁移脚本报错 "表不存在"
A: 这是正常的，如果表不存在，会在下次运行 `init_db.py` 时自动创建。可以先运行 `init_db.py` 创建表，然后再运行迁移脚本。

### Q: SQLite 如何移除 unique 约束？
A: SQLite 不支持直接删除约束，需要重建表。使用 `migrate_sqlite_manual.sql` 脚本，或忽略此约束（应用层已支持多个配置）。

### Q: 迁移后现有数据会丢失吗？
A: 不会。迁移脚本只添加字段，不会删除数据。但建议在执行前备份数据库。

### Q: 可以跳过迁移吗？
A: 如果数据库是新创建的（没有数据），可以跳过迁移，直接运行 `init_db.py`，新表会自动包含所有字段。

## 联系支持

如果迁移过程中遇到问题，请：
1. 检查错误信息
2. 确认数据库类型和版本
3. 查看日志文件
4. 联系技术支持

