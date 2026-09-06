from typing import Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.plagiarism.plagiarism_log import get_plagiarism_logger
from app.plagiarism.preprocess import DocumentParser
from app.plagiarism.fingerprint import FingerprintIndex
from app.plagiarism.exceptions import (
    PlagiarismPreprocessError,
    FingerprintIndexError,
    VectorIndexError,
)
from app.plagiarism.vector_index import VectorIndex, DualVectorIndex

logger = get_plagiarism_logger("sync_index")


def index_history_document(db: Session, paper_id: str, file_path: str, start_from_page: int = None) -> None:
    """
    在调用方提供的 Session 上下文中，为指定历史文档构建指纹与向量索引。
    不再单独创建数据库会话，避免与外层事务产生写锁竞争。
    """
    from app.config import settings as app_settings

    start = start_from_page if start_from_page is not None else getattr(app_settings, "PLAGIARISM_INDEX_START_PAGE", 1) or 1
    try:
        parser = DocumentParser()
        sentences = parser.parse(file_path, paper_id=paper_id, start_from_page=start)
        if not sentences:
            return
        body = parser.body_sentences(sentences)
        if app_settings.PLAGIARISM_USE_FINGERPRINT:
            try:
                fp = FingerprintIndex(db)
                fp.batch_index(paper_id, sentences)
            except FingerprintIndexError as e:
                logger.warning("sync_index fingerprint failed paper_id=%s error=%s", paper_id, str(e))
        if app_settings.PLAGIARISM_USE_VECTOR and body:
            try:
                texts = [s.text for s in body]
                types = [s.type for s in body]
                if getattr(app_settings, "PLAGIARISM_USE_DUAL_EMBEDDING", False):
                    vi = DualVectorIndex()
                    vi.insert_both(paper_id, texts, para_types=types)
                else:
                    vi = VectorIndex()
                    vi.insert(paper_id, texts, para_types=types)
            except VectorIndexError as e:
                logger.warning("sync_index vector failed paper_id=%s error=%s", paper_id, str(e))
    except PlagiarismPreprocessError as e:
        logger.warning("sync_index preprocess failed paper_id=%s error=%s", paper_id, str(e))


def reindex_all_history_documents(db: Session) -> int:
    """在给定 Session 中重新索引所有历史文档（解析策略变更后需执行）"""
    from app.models.history_document import HistoryDocument
    from app.plagiarism.preprocess.models import Sentence

    docs = db.query(HistoryDocument).filter(
        HistoryDocument.file_path.isnot(None),
        HistoryDocument.file_path != ""
    ).all()
    count = 0
    for doc in docs:
        try:
            remove_history_document_index(db, str(doc.id))
            index_history_document(db, str(doc.id), doc.file_path)
            # 基于 text_content 补齐指纹，保证与快速查重使用的正文来源一致
            if doc.text_content:
                try:
                    fp = FingerprintIndex(db)
                    sentences = [
                        Sentence(
                            text=doc.text_content,
                            position=0,
                            type="body",
                            paper_id=str(doc.id),
                        )
                    ]
                    fp.batch_index(str(doc.id), sentences)
                except FingerprintIndexError as e:
                    logger.warning("reindex fingerprint-from-text failed doc_id=%s error=%s", doc.id, str(e))
            count += 1
        except Exception as e:
            logger.warning("reindex failed for doc %s: %s", doc.id, str(e))
    return count


def remove_history_document_index(db: Session, paper_id: str) -> None:
    """
    在调用方提供的 Session 中删除指定文档的指纹与向量索引。
    """
    if settings.PLAGIARISM_USE_FINGERPRINT:
        try:
            fp = FingerprintIndex(db)
            fp.delete_paper(paper_id)
        except FingerprintIndexError as e:
            logger.warning("sync_index fingerprint delete failed paper_id=%s error=%s", paper_id, str(e))
    if settings.PLAGIARISM_USE_VECTOR:
        try:
            if getattr(settings, "PLAGIARISM_USE_DUAL_EMBEDDING", False):
                vi = DualVectorIndex()
                vi.delete_both(paper_id)
            else:
                vi = VectorIndex()
                vi.delete_by_paper_id(paper_id)
        except VectorIndexError as e:
            logger.warning("sync_index vector delete failed paper_id=%s error=%s", paper_id, str(e))
