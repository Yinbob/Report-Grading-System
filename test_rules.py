#!/usr/bin/env python3
"""检查评分规则数据"""
import sys
sys.path.append('backend')

from app.database import SessionLocal
from app.models.grading import GradingRule
import json

def check_rules():
    db = SessionLocal()
    try:
        rules = db.query(GradingRule).filter(GradingRule.is_active == True).all()
        print(f'找到 {len(rules)} 个活跃评分规则')

        for rule in rules:
            print(f'规则ID: {rule.id}')
            print(f'  名称: {rule.name}')
            print(f'  章节类型: {rule.section_type}')
            print(f'  满分: {rule.max_score}')
            print(f'  课程: {rule.course_name}')
            print(f'  权重: {rule.weight}')
            print()

    except Exception as e:
        print(f'查询出错: {e}')
    finally:
        db.close()

if __name__ == '__main__':
    check_rules()
