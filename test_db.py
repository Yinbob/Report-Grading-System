#!/usr/bin/env python3
"""检查数据库中的批改结果"""
import sys
sys.path.append('backend')

from app.database import SessionLocal
from app.models.grading import GradingResult
import json

def check_grading_results():
    db = SessionLocal()
    try:
        results = db.query(GradingResult).all()
        print(f'找到 {len(results)} 个批改结果')

        for r in results[:3]:  # 只显示前3个
            print(f'ID: {r.id}, total_score: {r.total_score}, manual_scores_json: {bool(r.manual_scores_json)}')

            # 如果有manual_scores_json，显示内容
            if r.manual_scores_json:
                try:
                    scores = json.loads(r.manual_scores_json)
                    print(f'  动态评分数据: {list(scores.keys())}')
                except:
                    print('  动态评分数据解析失败')

        # 检查是否有任何批改结果
        if results:
            print('\n第一个批改结果详情:')
            first = results[0]
            print(f'  ID: {first.id}')
            print(f'  总分: {first.total_score}')
            print(f'  有AI分析: {bool(first.ai_analysis_json)}')
            print(f'  有动态评分: {bool(first.manual_scores_json)}')

            if first.manual_scores_json:
                try:
                    scores = json.loads(first.manual_scores_json)
                    print('  动态评分内容:')
                    for section, data in scores.items():
                        print(f'    {section}: {data}')
                except Exception as e:
                    print(f'  解析动态评分失败: {e}')

    finally:
        db.close()

if __name__ == '__main__':
    check_grading_results()
