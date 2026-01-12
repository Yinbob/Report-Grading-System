"""
文档预览API
"""
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.user import User
from app.models.submission import SubmissionVersion
from app.models.teacher_document import TeacherDocument
from app.core.document_converter.converter import DocumentConverter
from app.models.grading import GradingResult, BatchGradingResult
import json

router = APIRouter(prefix="/api/document", tags=["document"])


@router.get("/submissions/{version_id}/preview", response_class=HTMLResponse)
async def preview_submission(
    version_id: int,
    db: Session = Depends(get_db)
):
    """预览提交的文档（转换为HTML）"""
    version = db.query(SubmissionVersion).filter(SubmissionVersion.id == version_id).first()
    if not version:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission version not found"
        )
    
    # 检查权限
    submission = version.submission
    if None.value == "student" and submission.student_id != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    # 获取批注（如果有批改结果）
    annotations = []
    grading_result = submission.grading_result
    if grading_result and grading_result.ai_analysis_json:
        try:
            ai_analysis = json.loads(grading_result.ai_analysis_json)
            # 从AI分析中提取批注
            detailed_scores = ai_analysis.get('sections', {})
            para_idx = 0
            for section_type, section_data in detailed_scores.items():
                examples = section_data.get('examples', [])
                reason = section_data.get('reason', '')
                for example in examples:
                    annotations.append({
                        'text': example,
                        'type': section_type,
                        'paragraph_index': para_idx,
                        'reason': reason
                    })
                    para_idx += 1
        except:
            pass
    
    # 转换为HTML
    try:
        converter = DocumentConverter()
        result = converter.docx_to_html(version.file_path, annotations)
        return HTMLResponse(content=result['html'])
    except ValueError as e:
        # 文件格式错误或文件不存在
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"无法预览文档: {str(e)}"
        )
    except Exception as e:
        # 其他未知错误
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"预览文档时发生错误: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"预览文档时发生错误: {str(e)}"
        )


@router.get("/submissions/{version_id}/sections")
async def get_document_sections(
    version_id: int,
    db: Session = Depends(get_db)
):
    """获取文档章节信息"""
    version = db.query(SubmissionVersion).filter(SubmissionVersion.id == version_id).first()
    if not version:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission version not found"
        )
    
    # 检查权限
    submission = version.submission
    if None.value == "student" and submission.student_id != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    
    # 提取章节
    from app.core.metadata_extractor.extractor import MetadataExtractor
    extractor = MetadataExtractor()
    sections = await extractor.extract_sections(version.file_path, filename=version.file_name, process_images=False)
    
    # 格式化返回
    section_names = {
        'terminology': '专业术语',
        'history': '发展历史',
        'theory': '理论介绍',
        'application': '应用案例',
        'trends': '未来趋势',
        'references': '参考文献'
    }
    
    result = []
    for key, content in sections.items():
        # 查找对应的规则以获取名称
        from app.models.grading import GradingRule
        rule = db.query(GradingRule).filter(
            GradingRule.section_type == key,
            GradingRule.is_active == True
        ).first()
        section_name = rule.name if rule else section_names.get(key, key)
        
        result.append({
            'key': key,
            'name': section_name,
            'content': content,  # 完整内容
            'content_length': len(content),
            'preview': content[:200] + '...' if len(content) > 200 else content
        })
    
    return {'sections': result}


@router.get("/teacher/{document_id}/preview", response_class=HTMLResponse)
async def preview_teacher_document(
    document_id: int,
    db: Session = Depends(get_db)
):
    """预览教师上传的文档（转换为HTML）"""
    doc = db.query(TeacherDocument).filter(TeacherDocument.id == document_id).first()
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found"
        )
    
    # 检查权限：只能查看自己上传的文档
    if doc.uploaded_by != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="您没有权限访问此文档"
        )
    
    # 转换为HTML
    try:
        converter = DocumentConverter()
        result = converter.docx_to_html(doc.file_path, [])
        return HTMLResponse(content=result['html'])
    except ValueError as e:
        # 文件格式错误或文件不存在
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"无法预览文档: {str(e)}"
        )
    except Exception as e:
        # 其他未知错误
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"预览文档时发生错误: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"预览文档时发生错误: {str(e)}"
        )


@router.get("/teacher/{document_id}/sections")
async def get_teacher_document_sections(
    document_id: int,
    db: Session = Depends(get_db)
):
    """获取教师文档章节信息（包含完整内容）"""
    doc = db.query(TeacherDocument).filter(TeacherDocument.id == document_id).first()
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found"
        )
    
    # 检查权限：只能查看自己上传的文档
    if doc.uploaded_by != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="您没有权限访问此文档"
        )
    
    # 提取章节（包含完整内容）
    from app.core.metadata_extractor.extractor import MetadataExtractor
    extractor = MetadataExtractor()
    sections = await extractor.extract_sections(doc.file_path, filename=doc.filename, process_images=False)
    
    # 格式化返回（包含完整内容）
    result = []
    for key, content in sections.items():
        # 查找对应的规则以获取名称
        from app.models.grading import GradingRule
        rule = db.query(GradingRule).filter(
            GradingRule.section_type == key,
            GradingRule.is_active == True
        ).first()
        section_name = rule.name if rule else key

        result.append({
            'key': key,
            'name': section_name,
            'content': content,  # 完整内容
            'content_length': len(content),
            'preview': content[:200] + '...' if len(content) > 200 else content
        })

    return {'sections': result}


@router.get("/batch-results/{batch_result_id}/preview", response_class=HTMLResponse)
async def preview_batch_result(
    batch_result_id: int,
    db: Session = Depends(get_db)
):
    """预览批量批改结果文档（转换为HTML）"""
    batch_result = db.query(BatchGradingResult).filter(BatchGradingResult.id == batch_result_id).first()
    if not batch_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch result not found"
        )

    if not batch_result.file_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Batch result has no file path"
        )

    # 获取批注（如果有AI分析结果）
    annotations = []
    if batch_result.ai_analysis_json:
        try:
            ai_analysis = json.loads(batch_result.ai_analysis_json)
            # 从AI分析中提取批注
            detailed_scores = ai_analysis.get('sections', {})
            para_idx = 0
            for section_type, section_data in detailed_scores.items():
                examples = section_data.get('examples', [])
                reason = section_data.get('reason', '')
                for example in examples:
                    annotations.append({
                        'text': example,
                        'type': section_type,
                        'paragraph_index': para_idx,
                        'reason': reason
                    })
                    para_idx += 1
        except:
            pass

    # 转换为HTML
    try:
        converter = DocumentConverter()
        result = converter.docx_to_html(batch_result.file_path, annotations)
        return HTMLResponse(content=result['html'])
    except ValueError as e:
        # 文件格式错误或文件不存在
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"无法预览文档: {str(e)}"
        )
    except Exception as e:
        # 其他未知错误
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"预览文档时发生错误: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"预览文档时发生错误: {str(e)}"
        )


@router.get("/batch-results/{batch_result_id}/sections")
async def get_batch_result_sections(
    batch_result_id: int,
    db: Session = Depends(get_db)
):
    """获取批量批改结果文档章节信息（包含完整内容）"""
    batch_result = db.query(BatchGradingResult).filter(BatchGradingResult.id == batch_result_id).first()
    if not batch_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch result not found"
        )

    if not batch_result.file_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Batch result has no file path"
        )

    # 提取章节（包含完整内容）
    from app.core.metadata_extractor.extractor import MetadataExtractor
    extractor = MetadataExtractor()
    sections = await extractor.extract_sections(batch_result.file_path, filename=batch_result.filename, process_images=False)

    # 格式化返回（包含完整内容）
    result = []
    for key, content in sections.items():
        # 查找对应的规则以获取名称
        from app.models.grading import GradingRule
        rule = db.query(GradingRule).filter(
            GradingRule.section_type == key,
            GradingRule.is_active == True
        ).first()
        section_name = rule.name if rule else key

        result.append({
            'key': key,
            'name': section_name,
            'content': content,  # 完整内容
            'content_length': len(content),
            'preview': content[:200] + '...' if len(content) > 200 else content
        })

    return {'sections': result}

