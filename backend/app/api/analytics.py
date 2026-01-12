"""
Analytics and statistics API routes
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import func
from datetime import datetime as dt
import pandas as pd
import io
from app.database import get_db
from app.models.assignment import Assignment
from app.models.submission import Submission
from app.models.grading import GradingResult
from app.utils.logger import get_logger
# 已删除 ClassStudent, AssignmentClass 相关导入

router = APIRouter(prefix="/api/analytics", tags=["analytics"])
logger = get_logger("analytics")


@router.get("/assignment/{assignment_id}/summary")
async def get_assignment_summary(
    assignment_id: int,
    db: Session = Depends(get_db)
):
    """Get assignment statistics summary"""
    assignment = db.query(Assignment).filter(Assignment.id == assignment_id).first()
    if not assignment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assignment not found"
        )
    
    # 已删除班级功能，total_students 设为0
    total_students = 0
    
    # Get submission stats - 使用预加载和数据库聚合优化性能
    from app.models.submission import SubmissionStatus
    
    # 预加载grading_result关系，避免N+1查询
    submissions_query = db.query(Submission).options(
        selectinload(Submission.grading_result)
    ).filter(
        Submission.assignment_id == assignment_id
    )
    
    # 使用数据库聚合计算提交数量（更高效）
    submitted_count = submissions_query.filter(
        Submission.status.in_([
            SubmissionStatus.SUBMITTED,
            SubmissionStatus.GRADED,
            SubmissionStatus.COMPLETED
        ])
    ).count()
    
    # 使用JOIN查询已批改的数量（更高效）
    graded_count = db.query(Submission).join(GradingResult).filter(
        Submission.assignment_id == assignment_id
    ).count()
    
    # Get average score
    grading_results = db.query(GradingResult).join(Submission).filter(
        Submission.assignment_id == assignment_id,
        GradingResult.is_published == True
    ).all()
    
    avg_score = sum([gr.total_score for gr in grading_results]) / len(grading_results) if grading_results else 0
    
    return {
        "total_students": total_students,
        "submitted_count": submitted_count,
        "not_submitted_count": total_students - submitted_count,
        "graded_count": graded_count,
        "average_score": round(avg_score, 2),
        "submission_rate": round(submitted_count / total_students * 100, 2) if total_students > 0 else 0
    }


@router.get("/assignment/{assignment_id}/grade-distribution")
async def get_grade_distribution(
    assignment_id: int,
    db: Session = Depends(get_db)
):
    """Get grade distribution"""
    grading_results = db.query(GradingResult).join(Submission).filter(
        Submission.assignment_id == assignment_id,
        GradingResult.is_published == True
    ).all()
    
    # Create distribution bins
    bins = [0, 60, 70, 80, 90, 100]
    labels = ['0-59', '60-69', '70-79', '80-89', '90-100']
    distribution = {label: 0 for label in labels}
    
    for gr in grading_results:
        score = gr.total_score
        if score < 60:
            distribution['0-59'] += 1
        elif score < 70:
            distribution['60-69'] += 1
        elif score < 80:
            distribution['70-79'] += 1
        elif score < 90:
            distribution['80-89'] += 1
        else:
            distribution['90-100'] += 1
    
    return distribution


@router.post("/export/grades")
async def export_grades(
    assignment_id: int,
    db: Session = Depends(get_db)
):
    """Export grades to CSV"""
    assignment = db.query(Assignment).filter(Assignment.id == assignment_id).first()
    if not assignment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assignment not found"
        )
    
    # Get all submissions with grading results - 预加载关系避免N+1查询
    submissions = db.query(Submission).options(
        selectinload(Submission.versions),
        selectinload(Submission.grading_result)
    ).filter(
        Submission.assignment_id == assignment_id
    ).all()
    
    # Build data
    data = []
    for submission in submissions:
        row = {
            '学号': '',  # 已移除学生关系
            '姓名': '学生',  # 已移除学生关系
            '状态': submission.status.value,
                '提交时间': submission.versions[-1].submitted_at.strftime('%Y-%m-%d %H:%M:%S') if submission.versions and len(submission.versions) > 0 else '',
        }
        
        if submission.grading_result:
            gr = submission.grading_result

            # 优先使用动态评分结果（manual_scores_json）
            if gr.manual_scores_json:
                try:
                    import json
                    manual_scores = json.loads(gr.manual_scores_json)

                    # 映射常见章节类型到CSV列名
                    section_mapping = {
                        '专业术语列表': '专业术语',
                        'terminology': '专业术语',
                        '发展历史': '发展历史',
                        'history': '发展历史',
                        '相关理论、技术及算法介绍': '理论介绍',
                        'theory': '理论介绍',
                        '应用案例及分析': '应用案例',
                        'application': '应用案例',
                        '相关技术的未来发展趋势及我的评价': '未来趋势',
                        'trends': '未来趋势',
                        '参考文献': '参考文献',
                        'references': '参考文献'
                    }

                    # 初始化各科目的分数（优先使用教师评分，没有则使用AI评分）
                    scores = {
                        '专业术语': '',
                        '发展历史': '',
                        '理论介绍': '',
                        '应用案例': '',
                        '未来趋势': '',
                        '参考文献': ''
                    }

                    # 首先尝试从AI评分中获取默认值
                    ai_scores = {}
                    if gr.ai_analysis_json:
                        try:
                            from app.models.grading import GradingRule
                            ai_analysis = json.loads(gr.ai_analysis_json)
                            ai_sections = ai_analysis.get('sections', {})
                            for section_name, section_data in ai_sections.items():
                                if isinstance(section_data, dict):
                                    deduction = section_data.get('score_deduction', 0)
                                    max_score = section_data.get('max_score')
                                    
                                    # 如果没有max_score，从规则中获取
                                    if max_score is None or max_score == '':
                                        rule = None
                                        
                                        # 先尝试精确匹配course_name
                                        if assignment.course_name:
                                            rule = db.query(GradingRule).filter(
                                                GradingRule.section_type == section_name,
                                                GradingRule.course_name == assignment.course_name,
                                                GradingRule.is_active == True
                                            ).first()
                                        
                                        # 如果找不到特定课程的规则，查找通用规则（course_name为None）
                                        if not rule:
                                            rule = db.query(GradingRule).filter(
                                                GradingRule.section_type == section_name,
                                                GradingRule.course_name.is_(None),
                                                GradingRule.is_active == True
                                            ).first()
                                        
                                        # 如果还是找不到，尝试不限制course_name（兼容性处理）
                                        if not rule:
                                            rule = db.query(GradingRule).filter(
                                                GradingRule.section_type == section_name,
                                                GradingRule.is_active == True
                                            ).first()
                                        
                                        if rule and rule.max_score:
                                            max_score = rule.max_score
                                    
                                    # 如果仍然没有max_score，使用默认值10分
                                    if max_score is None or max_score == '':
                                        logger.warning(f"无法找到章节 '{section_name}' 的评分规则，使用默认满分10分")
                                        max_score = 10.0  # 获取失败时使用默认值10分
                                    
                                    ai_score = max(0, max_score - deduction)

                                    # 映射到CSV列名
                                    csv_column = None
                                    if section_name in section_mapping:
                                        csv_column = section_mapping[section_name]
                                    else:
                                        for orig_key, csv_key in section_mapping.items():
                                            if section_name in orig_key or orig_key in section_name:
                                                csv_column = csv_key
                                                break

                                    if csv_column:
                                        ai_scores[csv_column] = ai_score
                        except:
                            pass

                    # 使用AI评分作为默认值
                    scores.update(ai_scores)

                    # 从教师手动评分中提取分数（覆盖AI评分）
                    for section_key, score_data in manual_scores.items():
                        csv_column = None
                        if section_key in section_mapping:
                            csv_column = section_mapping[section_key]
                        else:
                            # 尝试反向查找
                            for orig_key, csv_key in section_mapping.items():
                                if section_key == orig_key or section_key in orig_key:
                                    csv_column = csv_key
                                    break

                        if csv_column and csv_column in scores:
                            manual_score = score_data.get('score', '') if isinstance(score_data, dict) else score_data
                            scores[csv_column] = manual_score

                    row.update(scores)

                except (json.JSONDecodeError, TypeError) as e:
                    logger.warning(f"解析动态评分失败，使用传统字段: {e}")
                    # 回退到传统字段
                    row.update({
                        '专业术语': gr.score_terminology,
                        '发展历史': gr.score_history,
                        '理论介绍': gr.score_theory,
                        '应用案例': gr.score_application,
                        '未来趋势': gr.score_trends,
                        '参考文献': gr.score_references,
                    })
            else:
                # 使用传统固定字段
                row.update({
                    '专业术语': gr.score_terminology,
                    '发展历史': gr.score_history,
                    '理论介绍': gr.score_theory,
                    '应用案例': gr.score_application,
                    '未来趋势': gr.score_trends,
                    '参考文献': gr.score_references,
                })

            row.update({
                '总分': gr.total_score,
                '批改时间': gr.published_at.strftime('%Y-%m-%d %H:%M:%S') if gr.published_at else '',
            })
        else:
            row.update({
                '专业术语': '',
                '发展历史': '',
                '理论介绍': '',
                '应用案例': '',
                '未来趋势': '',
                '参考文献': '',
                '总分': '',
                '批改时间': '',
            })
        
        data.append(row)
    
    # Create DataFrame
    df = pd.DataFrame(data)
    
    # Convert to CSV
    output = io.StringIO()
    df.to_csv(output, index=False, encoding='utf-8-sig')
    output.seek(0)
    
    return StreamingResponse(
        io.BytesIO(output.getvalue().encode('utf-8-sig')),
        media_type='text/csv',
        headers={
            'Content-Disposition': f'attachment; filename="grades_{assignment_id}_{dt.now().strftime("%Y%m%d")}.csv"'
        }
    )


# 已删除班级性能统计路由


@router.post("/export/deduction-table")
async def export_deduction_table(
    db: Session = Depends(get_db)
):
    """导出扣分表CSV"""
    import json
    from app.models.grading import BatchGradingResult, GradingRule
    from app.models.teacher_document import TeacherDocument

    # 获取评分规则，用于获取真实的满分
    grading_rules = db.query(GradingRule).filter(GradingRule.is_active == True).all()
    rules_dict = {rule.section_type: rule.max_score for rule in grading_rules}

    # 获取所有批改结果
    all_results = []
    
    # 获取TeacherDocument的批改结果
    teacher_docs = db.query(TeacherDocument).filter(
        TeacherDocument.metadata_json.isnot(None),
        TeacherDocument.metadata_json != ''
    ).all()
    
    for doc in teacher_docs:
        try:
            metadata = json.loads(doc.metadata_json) if doc.metadata_json else {}
            grading_result = metadata.get('grading_result')
            if grading_result:
                detailed_scores = grading_result.get('detailed_scores', {})
                all_results.append({
                    'filename': doc.filename,
                    'student_name': doc.student_name or doc.author or '-',
                    'student_id': doc.student_id or '-',
                    'course_name': doc.course_name or '-',
                    'detailed_scores': detailed_scores
                })
        except:
            continue
    
    # 获取BatchGradingResult的批改结果
    batch_results = db.query(BatchGradingResult).filter(
        BatchGradingResult.ai_analysis_json.isnot(None)
    ).all()
    
    for batch_result in batch_results:
        try:
            ai_analysis = json.loads(batch_result.ai_analysis_json) if batch_result.ai_analysis_json else {}
            # detailed_scores 直接在 ai_analysis 中，不是在 sections 里
            detailed_scores = ai_analysis.get('detailed_scores', {})

            # 如果 detailed_scores 为空，尝试从 sections 构建
            if not detailed_scores:
                sections = ai_analysis.get('sections', {})
                for section_name, section_info in sections.items():
                    if isinstance(section_info, dict):
                        # 从 sections 中构建 detailed_scores
                        # score_deduction 是扣分
                        deduction = section_info.get('score_deduction', 0)
                        # 从评分规则中获取真实的满分，不允许硬编码默认值
                        max_score = rules_dict.get(section_name)
                        
                        # 如果rules_dict中找不到，直接查询规则（考虑通用规则）
                        if max_score is None:
                            rule = db.query(GradingRule).filter(
                                GradingRule.section_type == section_name,
                                GradingRule.course_name.is_(None),
                                GradingRule.is_active == True
                            ).first()
                            
                            # 如果还是找不到，尝试不限制course_name
                            if not rule:
                                rule = db.query(GradingRule).filter(
                                    GradingRule.section_type == section_name,
                                    GradingRule.is_active == True
                                ).first()
                            
                            if rule and rule.max_score:
                                max_score = rule.max_score
                        
                        if max_score is None:
                            logger.warning(f"无法找到章节 '{section_name}' 的评分规则，使用默认满分10分")
                            max_score = 10.0  # 获取失败时使用默认值10分
                        score = max(0, max_score - deduction)  # 确保分数不小于0
                        detailed_scores[section_name] = {
                            'score': score,
                            'max_score': max_score,
                            'deduction': deduction,
                            'reason': section_info.get('reason', ''),
                            'suggestion': section_info.get('suggestion', '')
                        }

            # 如果仍然没有 detailed_scores，尝试从数据库的评分规则构建
            if not detailed_scores:
                # 从数据库读取所有活跃的评分规则，为每个规则初始化一个空的评分项
                try:
                    from app.models.grading import GradingRule
                    # 根据课程名称查询规则，如果没有课程名称则查询通用规则
                    if batch_result.course_name:
                        # 先尝试匹配特定课程的规则
                        rules = db.query(GradingRule).filter(
                            GradingRule.course_name == batch_result.course_name,
                            GradingRule.is_active == True
                        ).all()
                        
                        # 如果找不到特定课程的规则，查找通用规则（course_name为None）
                        if not rules:
                            rules = db.query(GradingRule).filter(
                                GradingRule.course_name.is_(None),
                                GradingRule.is_active == True
                            ).all()
                    else:
                        # 没有课程名称，查找通用规则
                        rules = db.query(GradingRule).filter(
                            GradingRule.course_name.is_(None),
                            GradingRule.is_active == True
                        ).all()
                    
                    # 为每个规则初始化一个空的评分项
                    for rule in rules:
                        max_score = rule.max_score or 0
                        score = 0  # 如果没有评分数据，默认得分为0
                        deduction = max_score - score  # 扣分 = 满分 - 得分
                        detailed_scores[rule.section_type] = {
                            'score': score,
                            'max_score': max_score,
                            'deduction': deduction,
                            'reason': '',
                            'suggestion': ''
                        }
                except Exception as e:
                    logger.warning(f"从数据库读取评分规则失败: {str(e)}")
                    pass

            all_results.append({
                'filename': batch_result.filename,
                'student_name': batch_result.student_name or '-',
                'student_id': batch_result.student_id or '-',
                'course_name': batch_result.course_name or '-',
                'detailed_scores': detailed_scores
            })
        except Exception as e:
            logger.error(f"处理批改结果失败: {batch_result.filename}, 错误: {str(e)}")
            continue
    
    # 构建扣分表数据
    deduction_data = []
    section_names = set()
    
    for result in all_results:
        row = {
            '文件名': result['filename'],
            '学生姓名': result['student_name'],
            '学号': result['student_id'],
            '课程': result['course_name']
        }
        detailed_scores = result.get('detailed_scores', {})
        for section_name, score_info in detailed_scores.items():
            if isinstance(score_info, dict):
                deduction = score_info.get('deduction', 0)
                row[section_name + '_扣分'] = deduction
                section_names.add(section_name)
        deduction_data.append(row)
    
    # 创建DataFrame
    df = pd.DataFrame(deduction_data)
    
    # 确保所有章节列都存在
    for section_name in section_names:
        col_name = section_name + '_扣分'
        if col_name not in df.columns:
            df[col_name] = 0
    
    # 转换为CSV
    output = io.StringIO()
    df.to_csv(output, index=False, encoding='utf-8-sig')
    output.seek(0)
    
    # 使用RFC 5987标准编码文件名
    from urllib.parse import quote
    filename = f'扣分表_{dt.now().strftime("%Y%m%d")}.csv'
    encoded_filename = quote(filename)
    
    return StreamingResponse(
        io.BytesIO(output.getvalue().encode('utf-8-sig')),
        media_type='text/csv',
        headers={
            'Content-Disposition': f'attachment; filename="deduction_table.csv"; filename*=UTF-8\'\'{encoded_filename}'
        }
    )


@router.post("/export/score-table")
async def export_score_table(
    db: Session = Depends(get_db)
):
    """导出得分表CSV"""
    import json
    from app.models.grading import BatchGradingResult, GradingRule
    from app.models.teacher_document import TeacherDocument

    # 获取评分规则，用于获取真实的满分
    grading_rules = db.query(GradingRule).filter(GradingRule.is_active == True).all()
    rules_dict = {rule.section_type: rule.max_score for rule in grading_rules}

    # 获取所有批改结果
    all_results = []
    
    # 获取TeacherDocument的批改结果
    teacher_docs = db.query(TeacherDocument).filter(
        TeacherDocument.metadata_json.isnot(None),
        TeacherDocument.metadata_json != ''
    ).all()
    
    for doc in teacher_docs:
        try:
            metadata = json.loads(doc.metadata_json) if doc.metadata_json else {}
            grading_result = metadata.get('grading_result')
            if grading_result:
                detailed_scores = grading_result.get('detailed_scores', {})

                all_results.append({
                    'filename': doc.filename,
                    'student_name': doc.student_name or doc.author or '-',
                    'student_id': doc.student_id or '-',
                    'course_name': doc.course_name or '-',
                    'total_score': grading_result.get('total_score', 0),
                    'detailed_scores': detailed_scores
                })
        except:
            continue
    
    # 获取BatchGradingResult的批改结果
    batch_results = db.query(BatchGradingResult).filter(
        BatchGradingResult.ai_analysis_json.isnot(None)
    ).all()
    
    for batch_result in batch_results:
        try:
            ai_analysis = json.loads(batch_result.ai_analysis_json) if batch_result.ai_analysis_json else {}

            # detailed_scores 直接在根级别
            detailed_scores = ai_analysis.get('detailed_scores', {})

            # 如果 detailed_scores 为空，尝试从 sections 构建
            if not detailed_scores:
                sections = ai_analysis.get('sections', {})
                for section_name, section_info in sections.items():
                    if isinstance(section_info, dict):
                        # 从 sections 中构建 detailed_scores
                        # 注意：sections 中存储的是原始的LLM返回结果
                        # score_deduction 是扣分，score 需要计算
                        deduction = section_info.get('score_deduction', 0)

                        # 从评分规则中获取真实的满分，不允许硬编码默认值
                        max_score = rules_dict.get(section_name)
                        
                        # 如果rules_dict中找不到，直接查询规则（考虑通用规则）
                        if max_score is None:
                            rule = db.query(GradingRule).filter(
                                GradingRule.section_type == section_name,
                                GradingRule.course_name.is_(None),
                                GradingRule.is_active == True
                            ).first()
                            
                            # 如果还是找不到，尝试不限制course_name
                            if not rule:
                                rule = db.query(GradingRule).filter(
                                    GradingRule.section_type == section_name,
                                    GradingRule.is_active == True
                                ).first()
                            
                            if rule and rule.max_score:
                                max_score = rule.max_score
                        
                        if max_score is None:
                            logger.warning(f"无法找到章节 '{section_name}' 的评分规则，使用默认满分10分")
                            max_score = 10.0  # 获取失败时使用默认值10分

                        # 计算得分：满分减去扣分
                        score = max(0, max_score - deduction)

                        detailed_scores[section_name] = {
                            'score': score,
                            'max_score': max_score,
                            'deduction': deduction,
                            'reason': section_info.get('reason', ''),
                            'suggestion': section_info.get('suggestion', '')
                        }

            # 如果仍然没有 detailed_scores，尝试从 ai_analysis 中获取
            if not detailed_scores and 'ai_analysis' in ai_analysis:
                nested_ai = ai_analysis['ai_analysis']
                detailed_scores = nested_ai.get('detailed_scores', {})

            all_results.append({
                'filename': batch_result.filename,
                'student_name': batch_result.student_name or '-',
                'student_id': batch_result.student_id or '-',
                'course_name': batch_result.course_name or '-',
                'total_score': batch_result.total_score or 0,
                'detailed_scores': detailed_scores
            })
        except Exception as e:
            logger.error(f"处理批改结果失败: {batch_result.filename}, 错误: {str(e)}")
            continue
    
    # 构建得分表数据
    score_data = []
    section_names = set()
    
    for result in all_results:
        row = {
            '文件名': result['filename'],
            '学生姓名': result['student_name'],
            '学号': result['student_id'],
            '课程': result['course_name'],
            '总分': result.get('total_score', 0)
        }
        detailed_scores = result.get('detailed_scores', {})
        for section_name, score_info in detailed_scores.items():
            if isinstance(score_info, dict):
                score = score_info.get('score', 0)
                row[section_name + '_得分'] = score
                section_names.add(section_name)
        score_data.append(row)
    
    # 创建DataFrame
    df = pd.DataFrame(score_data)
    
    # 确保所有章节列都存在
    for section_name in section_names:
        score_col = section_name + '_得分'
        if score_col not in df.columns:
            df[score_col] = 0
    
    # 转换为CSV
    output = io.StringIO()
    df.to_csv(output, index=False, encoding='utf-8-sig')
    output.seek(0)
    
    # 使用RFC 5987标准编码文件名
    from urllib.parse import quote
    filename = f'得分表_{dt.now().strftime("%Y%m%d")}.csv'
    encoded_filename = quote(filename)
    
    return StreamingResponse(
        io.BytesIO(output.getvalue().encode('utf-8-sig')),
        media_type='text/csv',
        headers={
            'Content-Disposition': f'attachment; filename="score_table.csv"; filename*=UTF-8\'\'{encoded_filename}'
        }
    )


@router.post("/export/all-reports")
async def export_all_reports(
    db: Session = Depends(get_db)
):
    """批量导出所有文档的评分报告为ZIP文件"""
    import zipfile
    from pathlib import Path
    from app.core.pdf_generator.generator import PDFReportGenerator
    from app.config import settings
    import tempfile
    import os
    import json
    from app.models.grading import BatchGradingResult
    from app.models.teacher_document import TeacherDocument
    
    # 获取所有批改结果
    all_results = []
    
    # 获取TeacherDocument的批改结果
    teacher_docs = db.query(TeacherDocument).filter(
        TeacherDocument.metadata_json.isnot(None),
        TeacherDocument.metadata_json != ''
    ).all()
    
    for doc in teacher_docs:
        try:
            metadata = json.loads(doc.metadata_json) if doc.metadata_json else {}
            grading_result = metadata.get('grading_result')
            if grading_result:
                all_results.append({
                    'type': 'teacher_document',
                    'id': doc.id,
                    'filename': doc.filename,
                    'student_name': doc.student_name or doc.author or '学生',
                    'student_id': doc.student_id or '',
                    'course_name': doc.course_name or '课程',
                    'assignment_title': doc.title or '作业',
                    'grading_result': grading_result,
                    'created_at': doc.created_at
                })
        except:
            continue
    
    # 获取BatchGradingResult的批改结果
    batch_results = db.query(BatchGradingResult).filter(
        BatchGradingResult.total_score > 0
    ).all()
    
    for batch_result in batch_results:
        try:
            ai_analysis = json.loads(batch_result.ai_analysis_json) if batch_result.ai_analysis_json else {}
            ai_sections = ai_analysis.get('sections', {})

            # 优先使用manual_scores_json（动态评分），如果没有则使用AI分析结果
            detailed_scores = {}

            if batch_result.manual_scores_json:
                # 使用动态评分规则
                try:
                    manual_scores = json.loads(batch_result.manual_scores_json)
                    for section_type, score_data in manual_scores.items():
                        if isinstance(score_data, dict):
                            score = score_data.get('score', 0)
                            max_score = score_data.get('max_score')
                            
                            # 如果没有max_score，尝试从规则获取
                            if max_score is None or max_score == '':
                                try:
                                    from app.models.grading import GradingRule
                                    # 先尝试精确匹配course_name，如果找不到则查找通用规则（course_name为None）
                                    rule = None
                                    
                                    if batch_result.course_name:
                                        # 先尝试匹配特定课程的规则
                                        rule = db.query(GradingRule).filter(
                                            GradingRule.section_type == section_type,
                                            GradingRule.course_name == batch_result.course_name,
                                            GradingRule.is_active == True
                                        ).first()
                                    
                                    # 如果找不到特定课程的规则，查找通用规则（course_name为None）
                                    if not rule:
                                        rule = db.query(GradingRule).filter(
                                            GradingRule.section_type == section_type,
                                            GradingRule.course_name.is_(None),
                                            GradingRule.is_active == True
                                        ).first()
                                    
                                    # 如果还是找不到，尝试不限制course_name（兼容性处理）
                                    if not rule:
                                        rule = db.query(GradingRule).filter(
                                            GradingRule.section_type == section_type,
                                            GradingRule.is_active == True
                                        ).first()
                                    
                                    if not rule:
                                        logger.warning(f"无法找到章节 '{section_type}' 的评分规则，使用默认满分10分")
                                        max_score = 10.0  # 获取失败时使用默认值10分
                                    elif not rule.max_score:
                                        logger.warning(f"评分规则 '{rule.name}' 的满分未设置，使用默认满分10分")
                                        max_score = 10.0  # 获取失败时使用默认值10分
                                    else:
                                        max_score = rule.max_score
                                except Exception as e:
                                    logger.warning(f"获取章节 '{section_type}' 的满分失败: {str(e)}，使用默认满分10分")
                                    max_score = 10.0  # 获取失败时使用默认值10分
                            
                            comment = score_data.get('comment', '')

                            # 验证和修正score值：如果score > max_score，说明score和deduction可能被交换了
                            try:
                                score_float = float(score) if score is not None else 0.0
                                max_score_float = float(max_score) if max_score is not None else 10.0
                                
                                # 如果score大于max_score，说明score字段可能存储的是扣分值，需要修正
                                if score_float > max_score_float:
                                    # score和deduction被交换了，修正它们
                                    deduction_value = score_float
                                    score_float = max_score_float - deduction_value
                                    score = score_float
                                
                                # 确保score在合理范围内
                                score = max(0, min(score_float, max_score_float))
                                max_score = max_score_float
                            except (ValueError, TypeError):
                                # 如果转换失败，使用原始值
                                pass

                            # 获取对应的AI分析数据（如果存在）
                            ai_section = ai_sections.get(section_type, {})
                            reason = ai_section.get('reason', '') if ai_section else ''
                            suggestion = ai_section.get('suggestion', '') if ai_section else ''

                            # 计算扣分：扣分 = 满分 - 得分
                            deduction = max_score - score

                            detailed_scores[section_type] = {
                                'score': score,
                                'max_score': max_score,
                                'deduction': deduction,
                                'reason': reason,
                                'suggestion': suggestion
                            }
                except (json.JSONDecodeError, TypeError):
                    # 如果解析失败，回退到AI分析结果
                    pass

            # 如果没有动态评分或解析失败，使用AI分析结果（向后兼容）
            if not detailed_scores and ai_sections:
                for section_type, section_data in ai_sections.items():
                    if isinstance(section_data, dict):
                        # 从GradingRule获取max_score，不允许硬编码默认值
                        max_score = None
                        try:
                            from app.models.grading import GradingRule
                            # 优先从section_data获取，如果没有则从规则获取
                            max_score = section_data.get('max_score')
                            
                            # 如果section_data中没有max_score，必须从规则中获取
                            if max_score is None or max_score == '':
                                # 先尝试精确匹配course_name，如果找不到则查找通用规则（course_name为None）
                                rule = None
                                
                                if batch_result.course_name:
                                    # 先尝试匹配特定课程的规则
                                    rule = db.query(GradingRule).filter(
                                        GradingRule.section_type == section_type,
                                        GradingRule.course_name == batch_result.course_name,
                                        GradingRule.is_active == True
                                    ).first()
                                
                                # 如果找不到特定课程的规则，查找通用规则（course_name为None）
                                if not rule:
                                    rule = db.query(GradingRule).filter(
                                        GradingRule.section_type == section_type,
                                        GradingRule.course_name.is_(None),
                                        GradingRule.is_active == True
                                    ).first()
                                
                                # 如果还是找不到，尝试不限制course_name（兼容性处理）
                                if not rule:
                                    rule = db.query(GradingRule).filter(
                                        GradingRule.section_type == section_type,
                                        GradingRule.is_active == True
                                    ).first()
                                
                                if not rule:
                                    logger.warning(f"无法找到章节 '{section_type}' 的评分规则，使用默认满分10分")
                                    max_score = 10.0  # 获取失败时使用默认值10分
                                elif not rule.max_score:
                                    logger.warning(f"评分规则 '{rule.name}' 的满分未设置，使用默认满分10分")
                                    max_score = 10.0  # 获取失败时使用默认值10分
                                else:
                                    max_score = rule.max_score
                        except Exception as e:
                            logger.warning(f"获取章节 '{section_type}' 的满分失败: {str(e)}，使用默认满分10分")
                            max_score = 10.0  # 获取失败时使用默认值10分

                        # 正确处理得分和扣分：score是实际得分，score_deduction是扣分数量
                        score = section_data.get('score')
                        score_deduction = section_data.get('score_deduction', 0)
                        
                        # 如果score字段存在且有效，直接使用
                        # 如果score字段不存在或无效，但有score_deduction，则计算实际得分
                        if score is None or score == '':
                            # 没有score字段，尝试从score_deduction计算
                            if score_deduction and score_deduction > 0:
                                score = max_score - score_deduction
                            else:
                                score = 0
                        else:
                            # score字段存在，直接使用（即使为0也是实际得分）
                            pass
                        
                        # 确保score和max_score是数值类型
                        try:
                            score = float(score) if score is not None else 0.0
                            max_score = float(max_score) if max_score is not None else None
                            
                            if max_score is None:
                                logger.warning(f"章节 '{section_type}' 的满分无效，使用默认满分10分")
                                max_score = 10.0  # 获取失败时使用默认值10分
                        except (ValueError, TypeError) as e:
                            logger.warning(f"章节 '{section_type}' 的分数数据无效: {str(e)}，使用默认满分10分")
                            score = 0.0
                            max_score = 10.0  # 获取失败时使用默认值10分

                        reason = section_data.get('reason', '')
                        suggestion = section_data.get('suggestion', '')

                        # 计算扣分：扣分 = 满分 - 得分
                        deduction = max_score - score

                        detailed_scores[section_type] = {
                            'score': score,
                            'max_score': max_score,
                            'deduction': deduction,
                            'reason': reason or section_data.get('comment', ''),
                            'suggestion': suggestion or section_data.get('suggestion', '')
                        }

            grading_result = {
                'total_score': batch_result.total_score or 0,
                'detailed_scores': detailed_scores,
                'overall_comment': batch_result.overall_comment or '',
                'improvement_suggestions': batch_result.improvement_suggestions or ''
            }
            
            all_results.append({
                'type': 'batch_result',
                'id': batch_result.id,
                'filename': batch_result.filename,
                'student_name': batch_result.student_name or '学生',
                'student_id': batch_result.student_id or '',
                'course_name': batch_result.course_name or '课程',
                'assignment_title': batch_result.filename.replace('.docx', '').replace('.pdf', ''),
                'grading_result': grading_result,
                'created_at': batch_result.created_at
            })
        except:
            continue
    
    if not all_results:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="没有找到批改结果"
        )
    
    # 创建临时ZIP文件
    temp_dir = Path(tempfile.gettempdir())
    zip_path = temp_dir / f"all_reports_{dt.now().strftime('%Y%m%d_%H%M%S')}.zip"
    
    pdf_generator = PDFReportGenerator()
    
    try:
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            for result in all_results:
                try:
                    grading_result = result['grading_result']
                    
                    # 生成PDF
                    temp_pdf = temp_dir / f"report_{result['type']}_{result['id']}.pdf"
                    pdf_generator.generate_grading_report(
                        output_path=str(temp_pdf),
                        student_name=result['student_name'],
                        student_id=result['student_id'],
                        assignment_title=result['assignment_title'],
                        course_name=result['course_name'],
                        grading_result=grading_result,
                        submission_date=result['created_at'].strftime('%Y-%m-%d %H:%M:%S') if result.get('created_at') else None
                    )
                    
                    # 添加到ZIP（使用安全的文件名）
                    safe_filename = result['filename'].replace('/', '_').replace('\\', '_').replace(':', '_')
                    safe_student_name = result['student_name'].replace('/', '_').replace('\\', '_').replace(':', '_')
                    zip_filename = f"{safe_student_name}_{safe_filename}_评分结果.pdf"
                    zip_file.write(temp_pdf, zip_filename)
                    
                    # 删除临时PDF
                    if temp_pdf.exists():
                        os.remove(temp_pdf)
                except Exception as e:
                    import traceback
                    logger.error(f"生成报告失败: {result.get('filename', 'unknown')}, 错误: {str(e)}", exc_info=True)
                    continue
        
        # 读取ZIP文件内容
        with open(zip_path, 'rb') as f:
            zip_content = f.read()
        
        # 删除临时ZIP文件
        if zip_path.exists():
            os.remove(zip_path)
        
        # 使用RFC 5987标准编码文件名
        from urllib.parse import quote
        filename = f'所有评分报告_{dt.now().strftime("%Y%m%d")}.zip'
        encoded_filename = quote(filename)
        
        # 返回ZIP文件
        return StreamingResponse(
            io.BytesIO(zip_content),
            media_type='application/zip',
            headers={
                'Content-Disposition': f'attachment; filename="all_reports.zip"; filename*=UTF-8\'\'{encoded_filename}'
            }
        )
    except Exception as e:
        # 清理临时文件
        if zip_path.exists():
            os.remove(zip_path)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to export reports: {str(e)}"
        )