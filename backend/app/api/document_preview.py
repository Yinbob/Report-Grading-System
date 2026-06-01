"""
文档预览API
"""
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.teacher_document import TeacherDocument
from app.core.document_converter.converter import DocumentConverter
from app.models.grading import BatchGradingResult
from app.utils.logger import get_logger
from app.utils.path_validator import validate_file_path
import json

router = APIRouter(prefix="/api/document", tags=["document"])
logger = get_logger("document_preview")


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
        safe_path = validate_file_path(doc.file_path)
        result = converter.docx_to_html(str(safe_path), [])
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

    preview_path = batch_result.file_path
    preview_name = batch_result.filename
    if batch_result.teacher_document_id:
        tdoc = db.query(TeacherDocument).filter(
            TeacherDocument.id == batch_result.teacher_document_id
        ).first()
        if tdoc and tdoc.file_path:
            preview_path = tdoc.file_path
            preview_name = tdoc.filename or preview_name

    if not preview_path:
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
        except Exception as e:
            logger.debug(f"解析批注JSON失败: {e}")
            pass

    # 转换为HTML
    try:
        converter = DocumentConverter()
        safe_path = validate_file_path(preview_path)
        result = converter.docx_to_html(str(safe_path), annotations)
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

    preview_path = batch_result.file_path
    preview_name = batch_result.filename
    if batch_result.teacher_document_id:
        tdoc = db.query(TeacherDocument).filter(
            TeacherDocument.id == batch_result.teacher_document_id
        ).first()
        if tdoc and tdoc.file_path:
            preview_path = tdoc.file_path
            preview_name = tdoc.filename or preview_name

    if not preview_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Batch result has no file path"
        )

    # 提取章节（包含完整内容）
    from app.core.metadata_extractor.extractor import MetadataExtractor
    extractor = MetadataExtractor()
    sections = await extractor.extract_sections(preview_path, filename=preview_name, process_images=False)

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

