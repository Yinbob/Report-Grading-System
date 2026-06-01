"""
Analytics and statistics API routes
"""
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from datetime import datetime as dt
import pandas as pd
import io
from app.database import get_db
from app.utils.common import normalize_upload_basename
from app.utils.logger import get_logger

router = APIRouter(prefix="/api/analytics", tags=["analytics"])
logger = get_logger("analytics")


def _teacher_doc_ids_with_batch_link(db: Session) -> set:
    """已有 batch_grading_results 行关联的教师文档，不再从 metadata 重复导出。"""
    from app.models.grading import BatchGradingResult

    rows = (
        db.query(BatchGradingResult.teacher_document_id)
        .filter(BatchGradingResult.teacher_document_id.isnot(None))
        .distinct()
        .all()
    )
    return {r[0] for r in rows if r[0] is not None}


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

    linked_teacher_ids = _teacher_doc_ids_with_batch_link(db)

    for doc in teacher_docs:
        try:
            if doc.id in linked_teacher_ids:
                continue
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
        except Exception as e:
            logger.warning(
                "导出扣分表：跳过教师文档 id=%s filename=%s，元数据异常: %s",
                getattr(doc, "id", None),
                getattr(doc, "filename", None),
                e,
            )
            continue
    
    # 获取BatchGradingResult的批改结果
    batch_results = db.query(BatchGradingResult).filter(
        BatchGradingResult.ai_analysis_json.isnot(None)
    ).all()
    
    for batch_result in batch_results:
        try:
            ai_analysis = json.loads(batch_result.ai_analysis_json) if batch_result.ai_analysis_json else {}
            manual_scores = None
            if getattr(batch_result, "manual_scores_json", None):
                try:
                    manual_scores = json.loads(batch_result.manual_scores_json)
                except (json.JSONDecodeError, TypeError):
                    manual_scores = None
            if manual_scores:
                from app.core.grading_score import _upgrade_legacy_manual_scores
                manual_scores = _upgrade_legacy_manual_scores(manual_scores)

            from app.utils.grading_merge import merge_manual_and_ai_scores

            detailed_scores, _ = merge_manual_and_ai_scores(
                db,
                manual_scores=manual_scores,
                ai_analysis=ai_analysis,
                course_name=batch_result.course_name,
            )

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
                'filename': normalize_upload_basename(batch_result.filename),
                'student_name': batch_result.student_name or '-',
                'student_id': batch_result.student_id or '-',
                'course_name': batch_result.course_name or '-',
                'detailed_scores': detailed_scores
            })
        except Exception as e:
            logger.error(f"处理批改结果失败: {normalize_upload_basename(batch_result.filename)}, 错误: {str(e)}")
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

    linked_teacher_ids = _teacher_doc_ids_with_batch_link(db)

    for doc in teacher_docs:
        try:
            if doc.id in linked_teacher_ids:
                continue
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
        except Exception as e:
            logger.warning(
                "导出得分表：跳过教师文档 id=%s filename=%s，元数据异常: %s",
                getattr(doc, "id", None),
                getattr(doc, "filename", None),
                e,
            )
            continue
    
    # 获取BatchGradingResult的批改结果
    batch_results = db.query(BatchGradingResult).filter(
        BatchGradingResult.ai_analysis_json.isnot(None)
    ).all()
    
    for batch_result in batch_results:
        try:
            ai_analysis = json.loads(batch_result.ai_analysis_json) if batch_result.ai_analysis_json else {}
            manual_scores = None
            if getattr(batch_result, "manual_scores_json", None):
                try:
                    manual_scores = json.loads(batch_result.manual_scores_json)
                except (json.JSONDecodeError, TypeError):
                    manual_scores = None
            if manual_scores:
                from app.core.grading_score import _upgrade_legacy_manual_scores
                manual_scores = _upgrade_legacy_manual_scores(manual_scores)

            from app.utils.grading_merge import merge_manual_and_ai_scores

            detailed_scores, merged_total = merge_manual_and_ai_scores(
                db,
                manual_scores=manual_scores,
                ai_analysis=ai_analysis,
                course_name=batch_result.course_name,
            )

            if not detailed_scores and 'ai_analysis' in ai_analysis:
                nested_ai = ai_analysis['ai_analysis']
                detailed_scores = nested_ai.get('detailed_scores', {})

            all_results.append({
                'filename': normalize_upload_basename(batch_result.filename),
                'student_name': batch_result.student_name or '-',
                'student_id': batch_result.student_id or '-',
                'course_name': batch_result.course_name or '-',
                'total_score': merged_total if detailed_scores else (batch_result.total_score or 0),
                'detailed_scores': detailed_scores
            })
        except Exception as e:
            logger.error(f"处理批改结果失败: {normalize_upload_basename(batch_result.filename)}, 错误: {str(e)}")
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

    linked_teacher_ids = _teacher_doc_ids_with_batch_link(db)

    for doc in teacher_docs:
        try:
            if doc.id in linked_teacher_ids:
                continue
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
        except Exception as e:
            logger.warning(
                "批量导出报告：跳过教师文档 id=%s filename=%s，元数据异常: %s",
                getattr(doc, "id", None),
                getattr(doc, "filename", None),
                e,
            )
            continue
    
    # 获取BatchGradingResult的批改结果
    batch_results = db.query(BatchGradingResult).filter(
        BatchGradingResult.total_score > 0
    ).all()
    
    for batch_result in batch_results:
        try:
            ai_analysis = json.loads(batch_result.ai_analysis_json) if batch_result.ai_analysis_json else {}
            manual_scores = None
            if batch_result.manual_scores_json:
                try:
                    manual_scores = json.loads(batch_result.manual_scores_json)
                except (json.JSONDecodeError, TypeError):
                    manual_scores = None
            if manual_scores:
                from app.core.grading_score import _upgrade_legacy_manual_scores
                manual_scores = _upgrade_legacy_manual_scores(manual_scores)

            from app.utils.grading_merge import merge_manual_and_ai_scores

            detailed_scores, merged_total = merge_manual_and_ai_scores(
                db,
                manual_scores=manual_scores,
                ai_analysis=ai_analysis,
                course_name=batch_result.course_name,
            )

            grading_result = {
                'total_score': merged_total if detailed_scores else (batch_result.total_score or 0),
                'detailed_scores': detailed_scores,
                'overall_comment': batch_result.overall_comment or '',
                'improvement_suggestions': batch_result.improvement_suggestions or ''
            }
            
            _bn = normalize_upload_basename(batch_result.filename)
            all_results.append({
                'type': 'batch_result',
                'id': batch_result.id,
                'filename': _bn,
                'student_name': batch_result.student_name or '学生',
                'student_id': batch_result.student_id or '',
                'course_name': batch_result.course_name or '课程',
                'assignment_title': _bn.replace('.docx', '').replace('.pdf', ''),
                'grading_result': grading_result,
                'created_at': batch_result.created_at
            })
        except Exception as e:
            logger.error(
                "批量导出报告：跳过批改结果 id=%s filename=%s，错误: %s",
                getattr(batch_result, "id", None),
                getattr(batch_result, "filename", None),
                e,
                exc_info=True,
            )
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