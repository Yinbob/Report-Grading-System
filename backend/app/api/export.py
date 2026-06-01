"""
Export API routes - Export grading results and other data
"""
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse, FileResponse, Response
from sqlalchemy.orm import Session
from app.database import get_db
from pydantic import BaseModel
from typing import Optional, Dict, Any
from docx import Document
from io import BytesIO, StringIO
from pathlib import Path
from app.config import settings
import os
import tempfile
import csv
from datetime import datetime
from urllib.parse import quote
from app.utils.logger import get_logger

router = APIRouter(prefix="/api/export", tags=["export"])
logger = get_logger("export")


class ScoreResultExportRequest(BaseModel):
    """Schema for score result export request"""
    filename: Optional[str] = "评分结果"
    score_result: Dict[str, Any]


@router.post("/score-result")
async def export_score_result(
    request: ScoreResultExportRequest,
    db: Session = Depends(get_db)
):
    """导出评分结果为Word文档"""
    try:
        import json
        from app.utils.grading_merge import merge_manual_and_ai_scores, detailed_scores_teacher_override_grading_failed

        filename = request.filename or "评分结果"
        # 清理文件名，移除路径分隔符
        import re
        filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        if '/' in filename or '\\' in filename:
            filename = os.path.basename(filename)
        
        score_result = request.score_result

        manual = score_result.get("manual_scores")
        ai = score_result.get("ai_analysis")
        course_name = score_result.get("course_name")
        if isinstance(manual, str):
            try:
                manual = json.loads(manual)
            except json.JSONDecodeError:
                manual = None
        if isinstance(ai, str):
            try:
                ai = json.loads(ai)
            except json.JSONDecodeError:
                ai = None

        merged_total = None
        if isinstance(ai, dict):
            if not isinstance(manual, dict):
                manual = {}
            merged, merged_total = merge_manual_and_ai_scores(
                db,
                manual_scores=manual,
                ai_analysis=ai,
                course_name=course_name,
            )
            detailed_scores = merged
            if not detailed_scores and score_result.get("detailed_scores") is not None:
                detailed_scores = score_result.get("detailed_scores")
                if isinstance(detailed_scores, str):
                    try:
                        detailed_scores = json.loads(detailed_scores)
                    except json.JSONDecodeError:
                        detailed_scores = {}
                if isinstance(detailed_scores, dict):
                    detailed_scores = detailed_scores_teacher_override_grading_failed(detailed_scores)
                merged_total = None
        else:
            detailed_scores = score_result.get("detailed_scores")
            if isinstance(detailed_scores, str):
                try:
                    detailed_scores = json.loads(detailed_scores)
                except json.JSONDecodeError:
                    detailed_scores = {}
            if isinstance(detailed_scores, dict):
                detailed_scores = detailed_scores_teacher_override_grading_failed(detailed_scores)
        
        # 创建Word文档
        doc = Document()
        
        # 添加标题
        doc.add_heading('文档评分结果', 0)
        
        # 添加评分分数
        score = merged_total if merged_total is not None else score_result.get("score", 0)
        if isinstance(score, (int, float)):
            doc.add_heading(f'总得分：{score:.2f}分', 1)
        else:
            doc.add_heading(f'总得分：{score}分', 1)
        
        # 添加详细评分（如果有detailed_scores）
        if detailed_scores:
            doc.add_heading('详细评分', 2)
            if isinstance(detailed_scores, dict):
                for section_type, score_info in detailed_scores.items():
                    if isinstance(score_info, dict):
                        section_score = score_info.get('score', 0)
                        max_score = score_info.get('max_score', 10)
                        comment = score_info.get('comment', '') or score_info.get('suggestion', '')
                        doc.add_paragraph(f'{section_type}：{section_score:.2f}/{max_score}分')
                        if comment:
                            doc.add_paragraph(f'评语：{comment}')
                    else:
                        doc.add_paragraph(f'{section_type}：{score_info}')
        
        # 添加评分理由
        detailed_reasoning = score_result.get("detailed_reasoning", "")
        if detailed_reasoning:
            doc.add_heading('评分理由', 2)
            # 如果是JSON字符串，尝试解析
            if isinstance(detailed_reasoning, str) and detailed_reasoning.strip().startswith('{'):
                try:
                    import json
                    parsed = json.loads(detailed_reasoning)
                    if isinstance(parsed, dict):
                        for key, value in parsed.items():
                            doc.add_paragraph(f'{key}：{value}')
                    else:
                        doc.add_paragraph(detailed_reasoning)
                except json.JSONDecodeError as e:
                    logger.warning(
                        "评分理由按 JSON 解析失败，已按纯文本分段写入: %s",
                        e,
                    )
                    paragraphs = detailed_reasoning.split('\n')
                    for para in paragraphs:
                        if para.strip():
                            doc.add_paragraph(para.strip())
            else:
                # 将评分理由按段落分割
                paragraphs = detailed_reasoning.split('\n')
                for para in paragraphs:
                    if para.strip():
                        doc.add_paragraph(para.strip())
        
        # 添加改进建议（如果有）
        suggestion = score_result.get("suggestion", "")
        if suggestion:
            doc.add_heading('改进建议', 2)
            suggestion_paras = suggestion.split('\n')
            for para in suggestion_paras:
                if para.strip():
                    doc.add_paragraph(para.strip())
        
        # 保存到内存中的BytesIO对象
        buffer = BytesIO()
        doc.save(buffer)
        buffer.seek(0)
        
        # 清理文件名用于Content-Disposition
        safe_filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        if len(safe_filename) > 100:
            safe_filename = safe_filename[:100]
        
        # 构建文件名（包含中文）
        full_filename = f"{safe_filename}_评分结果.docx"
        
        # 使用RFC 5987标准编码文件名，支持中文
        # 格式: filename="fallback"; filename*=UTF-8''encoded_name
        from urllib.parse import quote
        
        # 创建一个ASCII安全的备用文件名（用于旧浏览器兼容）
        # 将非ASCII字符替换为下划线，确保整个字符串都是ASCII
        ascii_filename = re.sub(r'[^\x00-\x7F]+', '_', full_filename)
        # 进一步清理，确保没有特殊字符
        ascii_filename = re.sub(r'[<>:"/\\|?*]', '_', ascii_filename)
        
        # 编码UTF-8文件名（URL编码后只包含ASCII字符）
        encoded_filename = quote(full_filename, safe='')
        
        # 构建Content-Disposition头（所有值都是ASCII安全的）
        # filename* 参数使用UTF-8编码，格式为: UTF-8''encoded_value
        content_disposition = f'attachment; filename="{ascii_filename}"; filename*=UTF-8\'\'{encoded_filename}'
        
        # 使用StreamingResponse返回文件内容
        return StreamingResponse(
            buffer,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={
                "Content-Disposition": content_disposition
            }
        )
    
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        error_trace = traceback.format_exc()
        from app.utils.logger import get_logger
        logger = get_logger("export")
        logger.error(f"导出评分结果失败: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"导出失败: {str(e)}"
        )


@router.post("/score-result-pdf")
async def export_score_result_pdf(
    request: ScoreResultExportRequest,
    db: Session = Depends(get_db)
):
    """导出评分结果为PDF文档"""
    try:
        from app.core.pdf_generator.generator import PDFReportGenerator
        import json
        
        filename = request.filename or "评分结果"
        # 清理文件名，移除路径分隔符
        import re
        filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        if '/' in filename or '\\' in filename:
            filename = os.path.basename(filename)
        
        score_result = request.score_result

        from app.utils.grading_merge import merge_manual_and_ai_scores, detailed_scores_teacher_override_grading_failed

        manual = score_result.get("manual_scores")
        ai = score_result.get("ai_analysis")
        course_name = score_result.get("course_name")
        if isinstance(manual, str):
            try:
                manual = json.loads(manual)
            except json.JSONDecodeError:
                manual = None
        if isinstance(ai, str):
            try:
                ai = json.loads(ai)
            except json.JSONDecodeError:
                ai = None

        pdf_detailed_scores = {}
        merged_total = None
        detailed_scores_dict = {}

        if isinstance(ai, dict):
            if not isinstance(manual, dict):
                manual = {}
            merged, merged_total = merge_manual_and_ai_scores(
                db,
                manual_scores=manual,
                ai_analysis=ai,
                course_name=course_name,
            )
            for section_name, info in merged.items():
                if not isinstance(info, dict):
                    continue
                entry = {
                    'score': float(info.get('score', 0) or 0),
                    'max_score': float(info.get('max_score', 10) or 10),
                    'deduction': float(info.get('deduction', 0) or 0),
                    'reason': info.get('reason', '') or '',
                    'suggestion': info.get('suggestion', '') or '',
                }
                if info.get('grading_failed'):
                    entry['grading_failed'] = True
                pdf_detailed_scores[section_name] = entry
            if not pdf_detailed_scores and score_result.get("detailed_scores") is not None:
                detailed_scores_raw = score_result.get("detailed_scores", {})
                if isinstance(detailed_scores_raw, str):
                    try:
                        detailed_scores_dict = json.loads(detailed_scores_raw)
                    except json.JSONDecodeError:
                        detailed_scores_dict = {}
                else:
                    detailed_scores_dict = detailed_scores_raw
                if isinstance(detailed_scores_dict, dict):
                    detailed_scores_dict = detailed_scores_teacher_override_grading_failed(detailed_scores_dict)
                else:
                    detailed_scores_dict = detailed_scores_dict or {}
                merged_total = None
        else:
            # 解析detailed_scores（可能是JSON字符串或字典）
            detailed_scores_raw = score_result.get("detailed_scores", {})
            if isinstance(detailed_scores_raw, str):
                try:
                    detailed_scores_dict = json.loads(detailed_scores_raw)
                except json.JSONDecodeError:
                    detailed_scores_dict = {}
            else:
                detailed_scores_dict = detailed_scores_raw
            if isinstance(detailed_scores_dict, dict):
                detailed_scores_dict = detailed_scores_teacher_override_grading_failed(detailed_scores_dict)
            else:
                detailed_scores_dict = detailed_scores_dict or {}
        
        # 构建PDF生成器需要的格式（无 manual+ai 合并时）
        if not pdf_detailed_scores and isinstance(detailed_scores_dict, dict):
            for section_name, score_info in detailed_scores_dict.items():
                grading_failed = False
                if isinstance(score_info, dict):
                    max_score = score_info.get('max_score', 10)
                    reason = score_info.get('reason', '') or score_info.get('comment', '')
                    suggestion = score_info.get('suggestion', '')
                    grading_failed = bool(score_info.get('grading_failed', False))
                    if grading_failed:
                        try:
                            score = float(max_score)
                        except (TypeError, ValueError):
                            score = 0.0
                        deduction = 0.0
                    else:
                        if score_info.get('score') is not None and score_info.get('score') != '':
                            score = score_info.get('score', 0)
                            deduction = score_info.get('deduction', max_score - score)
                        elif score_info.get('score_deduction') is not None:
                            deduction = score_info.get('score_deduction', 0)
                            score = max(0, max_score - deduction)
                        else:
                            score = 0
                            deduction = score_info.get('deduction', max_score - score)
                else:
                    # 如果score_info不是字典，尝试转换
                    score = float(score_info) if isinstance(score_info, (int, float)) else 0
                    max_score = 10
                    reason = ''
                    suggestion = ''
                    deduction = max_score - score
                
                # 直接使用section_name作为key，保持原始章节名称
                try:
                    score = float(score)
                except (TypeError, ValueError):
                    score = 0.0
                try:
                    max_score = float(max_score)
                except (TypeError, ValueError):
                    max_score = 10.0
                try:
                    deduction = float(deduction)
                except (TypeError, ValueError):
                    deduction = max_score - score
                score = max(0.0, min(score, max_score))
                deduction = max(0.0, max_score - score)

                entry = {
                    'score': score,
                    'max_score': max_score,
                    'deduction': deduction,
                    'reason': reason,
                    'suggestion': suggestion
                }
                if grading_failed:
                    entry['grading_failed'] = True
                pdf_detailed_scores[section_name] = entry
        
        # 构建grading_data
        grading_data = {
            'total_score': merged_total if merged_total is not None else score_result.get("score", 0),
            'detailed_scores': pdf_detailed_scores,
            'overall_comment': '',
            'improvement_suggestions': score_result.get("suggestion", "")
        }
        
        # 生成PDF
        pdf_dir = Path(settings.UPLOAD_DIR) / "pdf_reports"
        pdf_dir.mkdir(parents=True, exist_ok=True)
        
        # 使用临时文件
        with tempfile.NamedTemporaryFile(delete=False, suffix='.pdf', dir=pdf_dir) as tmp_file:
            pdf_path = tmp_file.name
        
        generator = PDFReportGenerator()
        generator.generate_grading_report(
            output_path=pdf_path,
            student_name=filename.split('-')[-1].replace('.docx', '') if '-' in filename else filename.replace('.docx', ''),
            student_id=filename.split('-')[1] if '-' in filename and len(filename.split('-')) > 1 else '',
            assignment_title=filename.replace('.docx', ''),
            course_name=filename.split('-')[0] if '-' in filename else '',
            grading_result=grading_data,
            submission_date=None
        )
        
        # 清理文件名用于Content-Disposition
        safe_filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        if len(safe_filename) > 100:
            safe_filename = safe_filename[:100]
        
        # 构建文件名（包含中文）
        full_filename = f"{safe_filename}_评分结果.pdf"
        
        # 使用RFC 5987标准编码文件名，支持中文
        from urllib.parse import quote
        
        # 创建一个ASCII安全的备用文件名（用于旧浏览器兼容）
        ascii_filename = re.sub(r'[^\x00-\x7F]+', '_', full_filename)
        ascii_filename = re.sub(r'[<>:"/\\|?*]', '_', ascii_filename)
        
        # 编码UTF-8文件名
        encoded_filename = quote(full_filename, safe='')
        
        # 构建Content-Disposition头
        content_disposition = f'attachment; filename="{ascii_filename}"; filename*=UTF-8\'\'{encoded_filename}'
        
        # 返回PDF文件
        return FileResponse(
            path=pdf_path,
            filename=full_filename,
            media_type='application/pdf',
            headers={
                "Content-Disposition": content_disposition
            }
        )
    
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        error_trace = traceback.format_exc()
        from app.utils.logger import get_logger
        logger = get_logger("export")
        logger.error(f"导出PDF评分结果失败: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"导出PDF失败: {str(e)}"
        )


class BatchCheckResultExportRequest(BaseModel):
    """Schema for batch check result export request"""
    batch_results: Dict[str, Any]


@router.post("/batch-check-word")
async def export_batch_check_word(
    request: BatchCheckResultExportRequest,
    db: Session = Depends(get_db)
):
    """导出批量查重结果为Word格式，包含详细的相似文档和相似片段信息"""
    try:
        from app.utils.logger import get_logger
        logger = get_logger("export")
        
        batch_results = request.batch_results
        
        if not batch_results:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="没有可导出的查重结果"
            )
        
        logger.info(f"开始导出批量查重结果（Word），文件数: {len(batch_results)}")
        
        doc = Document()
        
        # 添加标题
        doc.add_heading('批量查重报告', 0)
        doc.add_paragraph(f'生成时间：{datetime.now().strftime("%Y年%m月%d日 %H:%M:%S")}')
        doc.add_paragraph('')
        
        # ========== 第一部分：查重汇总表 ==========
        doc.add_heading('一、查重汇总表', 1)
        
        # 创建汇总表格
        table = doc.add_table(rows=1, cols=5)
        table.style = 'Light Grid Accent 1'
        
        # 表头
        header_cells = table.rows[0].cells
        header_cells[0].text = '序号'
        header_cells[1].text = '文件名'
        header_cells[2].text = '检查文档数'
        header_cells[3].text = '相似文档数（>30%）'
        header_cells[4].text = '最高相似度'
        
        # 设置表头样式
        for cell in header_cells:
            cell.paragraphs[0].runs[0].bold = True
        
        # 填充数据
        for idx, (filename, result) in enumerate(batch_results.items(), 1):
            # 支持两种数据格式：
            # 1. 直接是查重结果对象（包含 results 和 total_docs_checked）
            # 2. 字典格式（包含 results 和 total_docs_checked）
            if isinstance(result, dict):
                check_result = result
            else:
                # 如果不是字典，尝试转换为字典
                check_result = result if hasattr(result, '__dict__') else {}
            
            total_checked = check_result.get('total_docs_checked', 0) if isinstance(check_result, dict) else 0
            results = check_result.get('results', []) if isinstance(check_result, dict) else []
            similar_docs = [r for r in results if isinstance(r, dict) and r.get('similarity', 0) > 30]
            max_similarity = max([r.get('similarity', 0) for r in results if isinstance(r, dict)], default=0)
            
            row_cells = table.add_row().cells
            row_cells[0].text = str(idx)
            row_cells[1].text = str(filename)
            row_cells[2].text = str(total_checked)
            row_cells[3].text = str(len(similar_docs))
            row_cells[4].text = f"{max_similarity:.2f}%"
        
        doc.add_paragraph('')
        doc.add_page_break()
        
        # ========== 第二部分：详细查重报告 ==========
        doc.add_heading('二、详细查重报告', 1)
        
        for idx, (filename, result) in enumerate(batch_results.items(), 1):
            if isinstance(result, dict):
                check_result = result
            else:
                check_result = result if hasattr(result, '__dict__') else {}
            
            results = check_result.get('results', []) if isinstance(check_result, dict) else []
            similar_docs = [r for r in results if isinstance(r, dict) and r.get('similarity', 0) > 30]
            
            # 添加文档标题
            doc.add_heading(f'{idx}. {filename}', 2)
            doc.add_paragraph(f'共检查历史文档：{check_result.get("total_docs_checked", 0) if isinstance(check_result, dict) else 0} 份')
            doc.add_paragraph(f'相似文档数（相似度>30%）：{len(similar_docs)} 份')
            doc.add_paragraph('')
            
            if similar_docs:
                # 添加相似文档列表
                doc.add_heading('相似文档列表', 3)
                
                for doc_idx, similar_doc in enumerate(similar_docs, 1):
                    doc_filename = similar_doc.get("filename", "未知文件")
                    doc_similarity = similar_doc.get("similarity", 0)
                    doc.add_paragraph(f'{doc_idx}. {doc_filename} - 相似度：{doc_similarity:.2f}%')
                    
                    # 添加相似片段详情
                    similar_segments = similar_doc.get('similar_segments', [])
                    if similar_segments:
                        doc.add_heading(f'相似片段详情（共{len(similar_segments)}处）', 4)
                        
                        for seg_idx, segment in enumerate(similar_segments, 1):
                            if isinstance(segment, dict):
                                seg_similarity = segment.get("similarity", 0)
                                doc.add_paragraph(f'片段 {seg_idx} - 相似度：{seg_similarity:.2f}%')
                                
                                # 新文档片段
                                text1_segment = segment.get('text1_segment', '')
                                if text1_segment:
                                    doc.add_paragraph('新文档片段：', style='Intense Quote')
                                    doc.add_paragraph(text1_segment)
                                
                                # 历史文档片段
                                text2_segment = segment.get('text2_segment', '')
                                if text2_segment:
                                    doc.add_paragraph('历史文档片段：', style='Intense Quote')
                                    doc.add_paragraph(text2_segment)
                                
                                doc.add_paragraph('')
            else:
                doc.add_paragraph('未发现相似度高于30%的文档。')
            
            # 添加分隔
            if idx < len(batch_results):
                doc.add_paragraph('')
                doc.add_paragraph('-' * 50)
                doc.add_paragraph('')
        
        # 保存到内存中的BytesIO对象
        buffer = BytesIO()
        doc.save(buffer)
        buffer.seek(0)
        
        # 构建文件名
        export_filename = f"批量查重报告_{datetime.now().strftime('%Y%m%d_%H%M%S')}.docx"
        
        # 清理文件名用于Content-Disposition
        import re
        safe_filename = re.sub(r'[<>:"/\\|?*]', '_', export_filename)
        ascii_filename = re.sub(r'[^\x00-\x7F]+', '_', safe_filename)
        encoded_filename = quote(export_filename, safe='')
        
        content_disposition = f'attachment; filename="{ascii_filename}"; filename*=UTF-8\'\'{encoded_filename}'
        
        logger.info(f"批量查重导出Word成功，文件大小: {len(buffer.getvalue())} 字节")
        
        return StreamingResponse(
            buffer,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={
                "Content-Disposition": content_disposition
            }
        )
    
    except HTTPException:
        raise
    except Exception as e:
        from app.utils.logger import get_logger
        logger = get_logger("export")
        logger.error(f"导出批量查重结果（Word）失败: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"导出失败: {str(e)}"
        )


@router.post("/batch-check-csv")
async def export_batch_check_csv(
    request: BatchCheckResultExportRequest,
    db: Session = Depends(get_db)
):
    """导出批量查重结果为CSV格式，包含汇总信息"""
    try:
        from app.utils.logger import get_logger
        logger = get_logger("export")
        
        batch_results = request.batch_results
        
        if not batch_results:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="没有可导出的查重结果"
            )
        
        logger.info(f"开始导出批量查重结果（CSV），文件数: {len(batch_results)}")
        
        # 创建CSV内容
        output = StringIO()
        writer = csv.writer(output)
        
        # 写入表头
        headers = [
            "序号",
            "文件名",
            "检查文档数",
            "相似文档数（>30%）",
            "最高相似度",
            "最高相似文档",
            "风险等级"
        ]
        writer.writerow(headers)
        
        # 写入数据行
        for idx, (filename, result) in enumerate(batch_results.items(), 1):
            # 支持两种数据格式
            if isinstance(result, dict):
                check_result = result
            else:
                check_result = result if hasattr(result, '__dict__') else {}
            
            total_checked = check_result.get('total_docs_checked', 0) if isinstance(check_result, dict) else 0
            results = check_result.get('results', []) if isinstance(check_result, dict) else []
            similar_docs = [r for r in results if isinstance(r, dict) and r.get('similarity', 0) > 30]
            max_similarity = max([r.get('similarity', 0) for r in results if isinstance(r, dict)], default=0)
            
            # 找到最高相似度的文档
            max_similar_doc = None
            if results:
                max_similar_doc = max(
                    [r for r in results if isinstance(r, dict)],
                    key=lambda x: x.get('similarity', 0),
                    default={}
                )
            max_similar_filename = max_similar_doc.get('filename', '无') if max_similar_doc else '无'
            
            # 确定风险等级
            if max_similarity > 70:
                risk_level = '高风险'
            elif max_similarity > 50:
                risk_level = '中风险'
            elif max_similarity > 30:
                risk_level = '低风险'
            else:
                risk_level = '无风险'
            
            # 写入行数据
            row = [
                idx,
                filename,
                total_checked,
                len(similar_docs),
                f"{max_similarity:.2f}%",
                max_similar_filename,
                risk_level
            ]
            writer.writerow(row)
        
        # 获取CSV内容
        csv_content = output.getvalue()
        output.close()
        
        # 转换为字节（使用UTF-8 BOM以支持Excel正确显示中文）
        csv_bytes = '\ufeff' + csv_content
        csv_bytes_encoded = csv_bytes.encode('utf-8-sig')
        
        logger.info(f"批量查重导出CSV成功，文件大小: {len(csv_bytes_encoded)} 字节")
        
        # 构建文件名
        export_filename = f"批量查重汇总表_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        
        # 清理文件名用于Content-Disposition
        import re
        safe_filename = re.sub(r'[<>:"/\\|?*]', '_', export_filename)
        ascii_filename = re.sub(r'[^\x00-\x7F]+', '_', safe_filename)
        encoded_filename = quote(export_filename, safe='')
        
        content_disposition = f'attachment; filename="{ascii_filename}"; filename*=UTF-8\'\'{encoded_filename}'
        
        return Response(
            content=csv_bytes_encoded,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": content_disposition
            }
        )
    
    except HTTPException:
        raise
    except Exception as e:
        from app.utils.logger import get_logger
        logger = get_logger("export")
        logger.error(f"导出批量查重结果（CSV）失败: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"导出失败: {str(e)}"
        )

