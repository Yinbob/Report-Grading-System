"""
Paper fingerprint model for SimHash-based coarse filtering.
"""
from sqlalchemy import Column, Integer, String, BigInteger, DateTime, ForeignKey
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship

from app.database import Base


class PaperFingerprint(Base):
    """
    Store one SimHash fingerprint per paper/document.

    This table is intentionally simple so that it works both on SQLite
    (当前默认) 和 PostgreSQL；后续如果你将 DATABASE_URL 切换到 Postgres，
    代码无需改动即可复用。
    """

    __tablename__ = "paper_fingerprints"

    id = Column(Integer, primary_key=True, index=True)
    # 这里使用字符串以兼容不同来源的 paper_id（HistoryDocument.id、未来的 paper 表等）
    paper_id = Column(String, nullable=False, index=True, unique=True)
    # 64 位 SimHash 指纹
    simhash = Column(BigInteger, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # 可选的外键关系，当前不强依赖 HistoryDocument，避免迁移耦合
    # history_document_id = Column(Integer, ForeignKey("history_documents.id"), nullable=True)
    # history_document = relationship("HistoryDocument", backref="fingerprint", lazy="joined")

