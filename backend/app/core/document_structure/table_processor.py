"""
表格处理器
从Word文档中提取和处理表格数据
"""
import json
import re
from pathlib import Path
from typing import Dict, List, Optional
from docx import Document
from docx.table import Table


class TableProcessor:
    """处理Word文档中的表格"""
    
    def __init__(self, base_storage_path: str = "./uploads/assets"):
        self.base_storage_path = Path(base_storage_path)
        self.base_storage_path.mkdir(parents=True, exist_ok=True)
    
    def _classify_table(self, table: Table, table_index: int, context: Dict = None) -> str:
        if not table.rows:
            return "data_table"
        
        first_row_text = ' '.join([cell.text.strip() for cell in table.rows[0].cells])
        
        if any(keyword in first_row_text for keyword in ['评分', '扣分', '标准', '指标', '满分']):
            return "grading_table"
        elif any(keyword in first_row_text for keyword in ['参考', '文献', '论文', '作者', '期刊']):
            return "reference_table"
        elif any(keyword in first_row_text for keyword in ['学号', '姓名', '课程', '教师', '提交']):
            return "info_table"
        elif any(keyword in first_row_text for keyword in ['序号', '中文', '英文', '缩写', '术语']):
            return "data_table"
        else:
            return "data_table"
    
    def _detect_merged_cells(self, table: Table) -> bool:
        for row in table.rows:
            for cell in row.cells:
                cell_xml = cell._element.xml
                if 'gridSpan' in cell_xml or 'rowSpan' in cell_xml or 'vMerge' in cell_xml:
                    return True
        return False
    
    def _extract_table_structure(self, table: Table) -> Dict:
        headers = []
        rows = []
        
        if not table.rows:
            return {"headers": [], "rows": []}
        
        if table.rows:
            header_row = table.rows[0]
            headers = [cell.text.strip() for cell in header_row.cells]
        
        for row_idx, row in enumerate(table.rows[1:], start=1):
            row_data = {}
            for col_idx, cell in enumerate(row.cells):
                cell_text = ' '.join([p.text.strip() for p in cell.paragraphs if p.text.strip()])
                
                if col_idx < len(headers):
                    key = headers[col_idx] if headers[col_idx] else f"列{col_idx + 1}"
                else:
                    key = f"列{col_idx + 1}"
                
                row_data[key] = cell_text
            
            rows.append(row_data)
        
        return {"headers": headers, "rows": rows}
    
    def process_table(self, table: Table, table_index: int, doc: Document, document_id: str) -> Dict:
        table_type = self._classify_table(table, table_index)
        structure = self._extract_table_structure(table)
        has_merged_cells = self._detect_merged_cells(table)
        caption = self._extract_table_caption_improved(doc, table_index, table)
        table_paragraph_index = self._estimate_table_position(doc, table, table_index)
        
        table_info = {
            "table_id": f"table_{table_index:03d}",
            "type": table_type,
            "caption": caption or f"表格{table_index}",
            "structure": structure,
            "position": {
                "paragraph_index": table_paragraph_index,
                "estimated": True
            },
            "metadata": {
                "row_count": len(table.rows),
                "col_count": len(table.columns) if table.rows else 0,
                "has_merged_cells": has_merged_cells,
                "style": "grid",
                "content_type": self._infer_content_type(structure, table_type),
                "section_reference": None
            }
        }
        
        return table_info
    
    def _estimate_table_position(self, doc: Document, table: Table, table_index: int) -> int:
        if table.rows and table.rows[0].cells:
            first_cell = table.rows[0].cells[0]
            if first_cell.paragraphs:
                for idx, para in enumerate(doc.paragraphs):
                    if para == first_cell.paragraphs[0]:
                        return idx
        return min(table_index * 5, len(doc.paragraphs) - 1)
    
    def _extract_table_caption_improved(self, doc: Document, table_index: int, table: Table) -> Optional[str]:
        table_pos = self._estimate_table_position(doc, table, table_index)
        search_range = 3
        start_idx = max(0, table_pos - search_range)
        end_idx = min(len(doc.paragraphs), table_pos + search_range)
        
        caption_patterns = [
            r'表\s*\d+[\.：:、]?\s*(.+)',
            r'Table\s*\d+[\.：:、]?\s*(.+)',
            r'表格\s*\d+[\.：:、]?\s*(.+)',
        ]
        
        for idx in range(start_idx, end_idx):
            if idx < len(doc.paragraphs):
                para = doc.paragraphs[idx]
                text = para.text.strip()
                
                for pattern in caption_patterns:
                    match = re.search(pattern, text, re.IGNORECASE)
                    if match:
                        caption = match.group(1).strip()
                        if caption:
                            return caption
        
        return None
    
    def _infer_content_type(self, structure: Dict, table_type: str) -> str:
        if table_type == "data_table":
            headers = structure.get("headers", [])
            headers_text = ' '.join(headers).lower()
            
            if any(keyword in headers_text for keyword in ['术语', 'term', '缩写', 'abbreviation']):
                return "terminology"
            elif any(keyword in headers_text for keyword in ['算法', 'algorithm', '方法', 'method']):
                return "algorithm_list"
            else:
                return "data"
        elif table_type == "grading_table":
            return "grading_rubric"
        elif table_type == "reference_table":
            return "references"
        elif table_type == "info_table":
            return "student_info"
        else:
            return "unknown"
    
    def save_table_to_file(self, table_info: Dict, document_id: str) -> Optional[str]:
        doc_storage_dir = self.base_storage_path / "tables" / document_id
        doc_storage_dir.mkdir(parents=True, exist_ok=True)
        
        table_id = table_info.get("table_id", "unknown")
        metadata = table_info.get("metadata") or {}
        content_type = metadata.get("content_type", "data") if isinstance(metadata, dict) else "data"
        filename = f"{table_id}_{content_type}.json"
        file_path = doc_storage_dir / filename
        
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(table_info, f, ensure_ascii=False, indent=2)
        
        return str(file_path.relative_to(self.base_storage_path))
    
    def extract_tables_from_document(self, doc: Document, document_id: str, save_to_file: bool = False) -> List[Dict]:
        tables = []
        
        for table_index, table in enumerate(doc.tables, start=1):
            table_info = self.process_table(table, table_index, doc, document_id)
            
            if save_to_file:
                file_path = self.save_table_to_file(table_info, document_id)
                if file_path:
                    table_info["storage_path"] = file_path
            
            tables.append(table_info)
        
        return tables
    
    def extract_tables_from_file(self, file_path: str, document_id: str, save_to_file: bool = False) -> List[Dict]:
        doc = Document(file_path)
        return self.extract_tables_from_document(doc, document_id, save_to_file)
