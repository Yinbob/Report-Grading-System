"""
资源存储管理器
管理图片、表格等资源的存储和访问
"""
import json
from pathlib import Path
from typing import Dict, Optional
from datetime import datetime


class AssetStorage:
    """资源存储管理器"""
    
    def __init__(self, base_storage_path: str = "./uploads/assets"):
        self.base_storage_path = Path(base_storage_path)
        self.base_storage_path.mkdir(parents=True, exist_ok=True)
        
        (self.base_storage_path / "images").mkdir(exist_ok=True)
        (self.base_storage_path / "tables").mkdir(exist_ok=True)
        (self.base_storage_path / "originals").mkdir(exist_ok=True)
        (self.base_storage_path / "exports").mkdir(exist_ok=True)
    
    def get_document_storage_dir(self, document_id: str) -> Path:
        return self.base_storage_path / document_id
    
    def save_image_metadata(self, image_info: Dict, document_id: str) -> Optional[str]:
        doc_storage_dir = self.base_storage_path / "images" / document_id
        doc_storage_dir.mkdir(parents=True, exist_ok=True)
        
        image_id = image_info.get("image_id", "unknown")
        metadata_filename = f"{image_id}_meta.json"
        metadata_path = doc_storage_dir / metadata_filename
        
        with open(metadata_path, 'w', encoding='utf-8') as f:
            json.dump(image_info, f, ensure_ascii=False, indent=2)
        
        return str(metadata_path.relative_to(self.base_storage_path))
    
    def load_image_metadata(self, image_id: str, document_id: str) -> Optional[Dict]:
        metadata_path = self.base_storage_path / "images" / document_id / f"{image_id}_meta.json"
        if metadata_path.exists():
            with open(metadata_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        return None
    
    def get_image_path(self, image_id: str, document_id: str) -> Optional[Path]:
        doc_storage_dir = self.base_storage_path / "images" / document_id
        if not doc_storage_dir.exists():
            return None
        
        metadata = self.load_image_metadata(image_id, document_id)
        if metadata and "storage_path" in metadata:
            return self.base_storage_path / metadata["storage_path"]
        
        for ext in ['.png', '.jpg', '.jpeg', '.gif', '.bmp']:
            image_path = doc_storage_dir / f"image_{image_id.replace('img_', '')}{ext}"
            if image_path.exists():
                return image_path
        
        return None
    
    def get_thumbnail_path(self, image_id: str, document_id: str) -> Optional[Path]:
        metadata = self.load_image_metadata(image_id, document_id)
        if metadata and "thumbnail_path" in metadata:
            return self.base_storage_path / metadata["thumbnail_path"]
        return None
    
    def save_table_data(self, table_info: Dict, document_id: str) -> Optional[str]:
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
    
    def load_table_data(self, table_id: str, document_id: str) -> Optional[Dict]:
        doc_storage_dir = self.base_storage_path / "tables" / document_id
        if not doc_storage_dir.exists():
            return None
        
        for file_path in doc_storage_dir.glob(f"{table_id}_*.json"):
            with open(file_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        return None
    
    def save_original_document(self, file_path: str, document_id: str) -> Optional[str]:
        import shutil
        
        doc_storage_dir = self.base_storage_path / "originals" / document_id
        doc_storage_dir.mkdir(parents=True, exist_ok=True)
        
        source_path = Path(file_path)
        dest_path = doc_storage_dir / source_path.name
        
        shutil.copy2(source_path, dest_path)
        return str(dest_path.relative_to(self.base_storage_path))
    
    def export_structured_data(self, structured_data: Dict, document_id: str, format: str = "json", save_to_current_dir: bool = False, current_dir: Optional[Path] = None) -> Optional[str]:
        if save_to_current_dir and current_dir:
            export_dir = Path(current_dir)
        else:
            export_dir = self.base_storage_path / "exports" / document_id
        
        export_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        if format == "json":
            filename = f"structured_data_{timestamp}.json"
            file_path = export_dir / filename
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(structured_data, f, ensure_ascii=False, indent=2)
        
        elif format == "json_minimal":
            minimal_data = {
                "metadata": structured_data.get("metadata", {}),
                "sections": {
                    name: {
                        "title": info.get("title"),
                        "summary": info.get("content", "")[:200] + "..." if len(info.get("content", "")) > 200 else info.get("content", "")
                    }
                    for name, info in structured_data.get("sections", {}).items()
                }
            }
            filename = f"structured_data_minimal_{timestamp}.json"
            file_path = export_dir / filename
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(minimal_data, f, ensure_ascii=False, indent=2)
        else:
            return None
        
        if save_to_current_dir:
            return str(file_path.absolute())
        else:
            return str(file_path.relative_to(self.base_storage_path))
    
    def cleanup_document_assets(self, document_id: str) -> bool:
        import shutil
        
        doc_storage_dir = self.base_storage_path / document_id
        if doc_storage_dir.exists():
            shutil.rmtree(doc_storage_dir)
            return True
        return False
