# 数据库迁移说明：添加 manual_scores_json 字段

## 迁移内容

本次迁移为 `grading_results` 表添加了 `manual_scores_json` 字段，用于存储基于动态规则的评分结果。

## 字段说明

- **表名**: `grading_results`
- **字段名**: `manual_scores_json`
- **类型**: TEXT
- **可空**: 是（允许为 NULL）
- **描述**: 存储动态评分结果的JSON字符串

## 数据格式

字段存储的JSON格式：
```json
{
  "section_type1": {
    "score": 8.5,
    "max_score": 10.0,
    "comment": "评语内容",
    "rule_id": 1
  },
  "section_type2": {
    "score": 9.0,
    "max_score": 10.0,
    "comment": "评语内容",
    "rule_id": 2
  }
}
```

## 迁移方法

### 自动迁移（推荐）

运行迁移脚本：
```bash
cd backend
python migrate_add_manual_scores.py
```

### 手动迁移（SQLite）

如果自动迁移失败，可以手动执行SQL：

```sql
ALTER TABLE grading_results 
ADD COLUMN manual_scores_json TEXT;
```

### 验证迁移

检查字段是否已添加：
```bash
cd backend
python -c "from sqlalchemy import inspect, create_engine; from app.config import settings; engine = create_engine(settings.DATABASE_URL, connect_args={'check_same_thread': False}); inspector = inspect(engine); cols = [c['name'] for c in inspector.get_columns('grading_results')]; print('manual_scores_json exists:', 'manual_scores_json' in cols)"
```

## 向后兼容

- 字段允许为 NULL，现有数据不受影响
- 旧的固定字段（score_terminology, score_history 等）仍然保留
- 系统同时支持旧格式和新格式

## 回滚

如果需要移除字段（SQLite不支持直接删除列，需要重建表）：

```sql
-- PostgreSQL/MySQL:
ALTER TABLE grading_results DROP COLUMN manual_scores_json;

-- SQLite需要重建表（不推荐，除非必要）
```

