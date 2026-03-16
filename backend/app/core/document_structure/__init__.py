"""
文档结构化处理模块
"""
from app.core.document_structure.document_processor import DocumentProcessor
from app.core.document_structure.image_extractor import ImageExtractor
from app.core.document_structure.table_processor import TableProcessor
from app.core.document_structure.asset_storage import AssetStorage
from app.core.document_structure.section_matcher import SectionMatcher
from app.core.document_structure.document_structure import (
    DocumentStructure,
    DocumentStructureBuilder,
    BasicInfo,
    ExtractionInfo,
    Metadata,
    Section,
    ContentBlock,
    ImageInfo,
    TableInfo
)

__all__ = [
    "DocumentProcessor",
    "ImageExtractor",
    "TableProcessor",
    "AssetStorage",
    "SectionMatcher",
    "DocumentStructure",
    "DocumentStructureBuilder",
    "BasicInfo",
    "ExtractionInfo",
    "Metadata",
    "Section",
    "ContentBlock",
    "ImageInfo",
    "TableInfo"
]
