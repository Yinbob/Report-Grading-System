"""
教师文档入库：单篇上传与批量上传共用，保证 teacher_documents 字段一致。
"""
from __future__ import annotations

import json
import uuid
from typing import Optional

from sqlalchemy.orm import Session

from app.core.file_processor.processor import FileProcessor
from app.core.metadata_extractor.extractor import MetadataExtractor
from app.models.grading import GradingRule
from app.models.teacher_document import TeacherDocument
from app.utils.logger import get_logger

logger = get_logger("teacher_document_upload")


async def persist_teacher_document_row(
    db: Session,
    file_content: bytes,
    upload_filename: str,
    course_name: Optional[str],
    uploaded_by: int,
    file_processor: FileProcessor,
    metadata_extractor: MetadataExtractor,
) -> TeacherDocument:
    """
    保存文件到 teacher_documents 目录并写入 teacher_documents 表（与 /api/files/teacher/upload 语义一致）。
    """
    safe_filename = f"teacher_doc_{uploaded_by}_{uuid.uuid4().hex}_{upload_filename}"
    file_path = await file_processor.save_file(
        file_content,
        safe_filename,
        f"teacher_documents/{uploaded_by}",
    )

    try:
        filename_metadata = metadata_extractor.extract_from_filename(upload_filename)
        metadata = filename_metadata

        grading_rules = db.query(GradingRule).filter(GradingRule.is_active == True).all()
        expected_sections = [rule.section_type for rule in grading_rules] if grading_rules else None

        full_metadata = await metadata_extractor.extract_all_metadata(
            file_path,
            upload_filename,
            expected_sections=expected_sections,
            process_images=False,
        )

        try:
            structured_content = await metadata_extractor.extract_full_structure(
                file_path,
                upload_filename,
                expected_sections=expected_sections,
            )
        except Exception as e:
            logger.warning("提取结构化内容失败: %s", str(e), exc_info=True)
            structured_content = {}
    except Exception as e:
        logger.error("提取文件元数据失败: %s", str(e), exc_info=True)
        metadata = {}
        full_metadata = {
            "filename": upload_filename,
            "word_count": 0,
            "page_count": 0,
            "sections": {},
        }
        structured_content = {}

    title = metadata.get("title") or metadata.get("assignment_title") or metadata.get("document_title")
    author = metadata.get("student_name") or metadata.get("author")
    student_id = metadata.get("student_id")
    student_name = metadata.get("student_name")
    extracted_course_name = metadata.get("course_name") or course_name

    teacher_doc = TeacherDocument(
        filename=upload_filename,
        file_path=file_path,
        file_size=len(file_content),
        title=title,
        author=author,
        page_count=full_metadata.get("page_count", 0),
        word_count=full_metadata.get("word_count", 0),
        course_name=extracted_course_name,
        student_id=student_id,
        student_name=student_name,
        uploaded_by=uploaded_by,
        metadata_json=json.dumps(metadata, ensure_ascii=False),
        structured_content_json=json.dumps(structured_content, ensure_ascii=False),
    )
    db.add(teacher_doc)
    db.commit()
    db.refresh(teacher_doc)
    return teacher_doc
