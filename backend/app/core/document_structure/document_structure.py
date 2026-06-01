"""
文档结构数据模型
定义完整的文档结构化数据格式
"""
import re
from typing import Dict, List, Optional, Any
from datetime import datetime
from dataclasses import dataclass, asdict
from typing import Union


@dataclass
class BasicInfo:
    """基本信息"""
    filename: str
    student_name: Optional[str] = None
    student_id: Optional[str] = None
    college: Optional[str] = None
    major: Optional[str] = None
    course_name: Optional[str] = None
    teacher: Optional[str] = None
    submit_time: Optional[str] = None


@dataclass
class ExtractionInfo:
    """提取信息"""
    method: str = "auto"  # auto | manual
    extracted_at: Optional[str] = None


@dataclass
class Metadata:
    """元数据"""
    basic_info: BasicInfo
    extraction_info: ExtractionInfo


@dataclass
class Position:
    """位置信息"""
    start_page: Optional[int] = None
    start_paragraph: Optional[int] = None
    end_paragraph: Optional[int] = None


@dataclass
class Section:
    """章节信息"""
    id: str
    type: str = "content_section"  # content_section | table_section | image_section
    title: str = ""
    level: int = 1
    position: Optional[Position] = None
    content_type: Optional[str] = None  # table | text | mixed
    grading_weight: Optional[int] = None
    content_ref: Optional[str] = None  # 指向具体表格或图片


@dataclass
class ContentBlock:
    """内容块"""
    block_id: str
    type: str  # paragraph | table | image | formula | list | citation
    content: Union[str, Dict]  # 文本内容或引用ID
    style: Optional[Dict] = None
    metadata: Optional[Dict] = None


@dataclass
class ImageInfo:
    """图片信息"""
    image_id: str
    original_name: str
    document_reference: str
    caption: Optional[str] = None
    dimensions: Optional[Dict] = None
    file_size: Optional[int] = None
    format: Optional[str] = None
    storage_path: Optional[str] = None
    thumbnail_path: Optional[str] = None
    content_hash: Optional[str] = None
    extracted_at: Optional[str] = None


@dataclass
class TableInfo:
    """表格信息"""
    table_id: str
    type: str  # data_table | grading_table | reference_table | info_table
    caption: Optional[str] = None
    structure: Optional[Dict] = None
    metadata: Optional[Dict] = None
    storage_path: Optional[str] = None


@dataclass
class DocumentStructure:
    """完整的文档结构"""
    metadata: Metadata
    structure: Dict[str, Any]
    content: Dict[str, Any]
    assets: Dict[str, Any]
    processing: Dict[str, Any]
    
    def to_dict(self) -> Dict:
        """转换为字典"""
        return {
            "document": {
                "metadata": {
                    "basic_info": asdict(self.metadata.basic_info),
                    "extraction_info": asdict(self.metadata.extraction_info)
                },
                "structure": self.structure,
                "content": self.content,
                "assets": self.assets,
                "processing": self.processing
            }
        }
    
    @classmethod
    def from_dict(cls, data: Dict) -> 'DocumentStructure':
        """从字典创建"""
        doc_data = data.get("document", data)
        
        # 解析元数据
        metadata_dict = doc_data.get("metadata", {})
        basic_info = BasicInfo(**metadata_dict.get("basic_info", {}))
        ei = metadata_dict.get("extraction_info") or {}
        extraction_info = ExtractionInfo(
            method=ei.get("method", "auto"),
            extracted_at=ei.get("extracted_at"),
        )
        metadata = Metadata(basic_info=basic_info, extraction_info=extraction_info)
        
        return cls(
            metadata=metadata,
            structure=doc_data.get("structure", {}),
            content=doc_data.get("content", {}),
            assets=doc_data.get("assets", {}),
            processing=doc_data.get("processing", {})
        )


class DocumentStructureBuilder:
    """文档结构构建器"""
    
    @staticmethod
    def build_structure(
        metadata: Dict,
        sections: List[Dict],
        tables: List[Dict],
        images: List[Dict],
        paragraphs: List[Dict] = None
    ) -> Dict:
        """
        构建完整的文档结构
        
        Args:
            metadata: 元数据字典
            sections: 章节列表
            tables: 表格列表
            images: 图片列表
            paragraphs: 段落列表（可选）
        
        Returns:
            完整的文档结构字典
        """
        # 构建结构部分（按start_index排序）
        def get_start_paragraph(s):
            pos = s.get("position")
            if pos is None or not isinstance(pos, dict):
                return 0
            return pos.get("start_paragraph", 0)
        sorted_sections = sorted(sections, key=get_start_paragraph)
        structure = {
            "sections": sorted_sections,
            "tables": [{"table_id": t.get("table_id"), "type": t.get("type")} for t in tables],
            "images": [{"image_id": img.get("image_id"), "caption": img.get("caption")} for img in images],
            "references": []  # 参考文献将在后续处理中填充
        }
        
        # 构建内容和content_blocks（包含表格和图片引用）
        content = {}
        block_counter = {}  # 用于为每个章节的block编号
        
        # 创建表格和图片的快速查找字典
        tables_dict = {t.get("table_id"): t for t in tables}
        images_dict = {img.get("image_id"): img for img in images}
        
        for section in sorted_sections:
            section_id = section.get("id")
            section_title = section.get("title")
            section_content = section.get("content", "")
            section_tables = section.get("tables", [])  # 关联的表格ID列表
            section_images = section.get("images", [])  # 关联的图片ID列表
            
            if section_id and section_title:
                content_blocks = []
                block_counter[section_id] = 0
                
                # 如果有章节内容，创建文本块
                if section_content:
                    block_counter[section_id] += 1
                    content_blocks.append({
                        "block_id": f"{section_id}_block_{block_counter[section_id]:03d}",
                        "type": "paragraph",
                        "content": section_content,
                        "style": None,
                        "metadata": {
                            "word_count": len(section_content.split()),
                            "has_citations": "【" in section_content or "[" in section_content,
                            "has_formulas": DocumentStructureBuilder._detect_formulas(section_content)  # 检测公式
                        }
                    })
                
                # 添加表格引用块
                for table_id in section_tables:
                    table = tables_dict.get(table_id)
                    if table:
                        block_counter[section_id] += 1
                        content_blocks.append({
                            "block_id": f"{section_id}_block_{block_counter[section_id]:03d}",
                            "type": "table",
                            "content": None,  # 表格内容通过引用获取
                            "table_ref": table_id,
                            "style": None,
                            "metadata": {
                                "caption": table.get("caption"),
                                "table_type": table.get("type"),
                                "row_count": (table.get("metadata") or {}).get("row_count", 0),
                                "col_count": (table.get("metadata") or {}).get("col_count", 0)
                            }
                        })
                
                # 添加图片引用块
                for image_id in section_images:
                    image = images_dict.get(image_id)
                    if image:
                        block_counter[section_id] += 1
                        content_blocks.append({
                            "block_id": f"{section_id}_block_{block_counter[section_id]:03d}",
                            "type": "image",
                            "content": None,  # 图片内容通过引用获取
                            "image_ref": image_id,
                            "style": None,
                            "metadata": {
                                "caption": image.get("caption"),
                                "dimensions": image.get("dimensions"),
                                "format": image.get("format"),
                                "thumbnail_path": image.get("thumbnail_path")
                            }
                        })
                
                content[section_id] = {
                    "title": section_title,
                    "content_blocks": content_blocks,
                    "word_count": len(section_content.split()) if section_content else 0,
                    "asset_count": {
                        "tables": len(section_tables),
                        "images": len(section_images)
                    }
                }
        
        # 构建资源部分
        assets = {
            "images": {img.get("image_id"): img for img in images},
            "tables": {t.get("table_id"): t for t in tables}
        }
        
        # 构建处理信息
        from datetime import datetime
        processing = {
            "extracted_at": datetime.now().isoformat(),
            "version": "1.0",
            "processing_steps": []
        }
        
        return {
            "document": {
                "metadata": metadata,
                "structure": structure,
                "content": content,
                "assets": assets,
                "processing": processing
            }
        }
    
    @staticmethod
    def _detect_formulas(text: str) -> bool:
        """检测文本中是否包含公式（简单检测）"""
        # 检测常见的数学符号和公式模式
        formula_patterns = [
            r'\$[^$]+\$',  # LaTeX公式 $...$
            r'\\[\(\)]',   # LaTeX公式 \(...\)
            r'∑|∫|√|∂|∇|Δ|α|β|γ|π|λ|μ|σ',  # 数学符号
            r'[a-zA-Z]_\{[^}]+\}',  # 下标
            r'[a-zA-Z]\^\{[^}]+\}',  # 上标
        ]
        
        for pattern in formula_patterns:
            if re.search(pattern, text):
                return True
        
        return False

