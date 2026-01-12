"""
图片提取器
从Word文档中提取图片并保存到文件系统
"""
import hashlib
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from docx import Document
from docx.document import Document as DocumentType
from docx.oxml.ns import qn
try:
    from PIL import Image
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False
import io


class ImageExtractor:
    """从Word文档中提取图片"""
    
    def __init__(self, base_storage_path: str = "./uploads/assets"):
        self.base_storage_path = Path(base_storage_path)
        self.base_storage_path.mkdir(parents=True, exist_ok=True)
    
    def _calculate_image_hash(self, image_data: bytes) -> str:
        return hashlib.sha256(image_data).hexdigest()[:16]
    
    def _extract_image_from_relationship(self, doc: DocumentType, rel_id: str) -> Optional[bytes]:
        part = doc.part.related_parts[rel_id]
        if hasattr(part, 'blob'):
            return part.blob
        return None
    
    def _find_image_caption(self, para, image_index: int) -> Optional[str]:
        caption_patterns = [
            r'图\s*\d+[\.：:、]?\s*(.+)',
            r'Figure\s*\d+[\.：:、]?\s*(.+)',
            r'图\s*[一二三四五六七八九十]+[\.：:、]?\s*(.+)',
        ]
        
        text = para.text.strip()
        for pattern in caption_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(1).strip()
        
        return None
    
    def extract_images_from_document(self, doc: DocumentType, document_id: str) -> List[Dict]:
        images = []
        image_index = 0
        
        doc_storage_dir = self.base_storage_path / "images" / document_id
        doc_storage_dir.mkdir(parents=True, exist_ok=True)
        
        for para_idx, para in enumerate(doc.paragraphs):
            for run in para.runs:
                if 'pic:pic' in run._element.xml:
                    pic_elem = run._element.find('.//{http://schemas.openxmlformats.org/drawingml/2006/picture}pic')
                    if pic_elem is not None:
                        blip = pic_elem.find('.//{http://schemas.openxmlformats.org/drawingml/2006/main}blip')
                        if blip is not None:
                            rel_id = blip.get(qn('r:embed'))
                            if rel_id:
                                image_data = self._extract_image_from_relationship(doc, rel_id)
                                if image_data:
                                    image_index += 1
                                    image_info = self._process_image(
                                        image_data, 
                                        image_index, 
                                        para_idx,
                                        para,
                                        doc_storage_dir,
                                        document_id
                                    )
                                    if image_info:
                                        images.append(image_info)
        
        extracted_hashes = {img.get("content_hash") for img in images if img.get("content_hash")}
        
        for rel in doc.part.rels.values():
            if "image" in rel.target_ref:
                image_data = rel.target_part.blob
                if image_data:
                    image_hash = hashlib.sha256(image_data).hexdigest()[:16]
                    if image_hash not in extracted_hashes:
                        image_index += 1
                        para_idx = 0
                        para = doc.paragraphs[0] if doc.paragraphs else None
                        
                        image_info = self._process_image(
                            image_data,
                            image_index,
                            para_idx,
                            para,
                            doc_storage_dir,
                            document_id
                        )
                        if image_info:
                            images.append(image_info)
                            extracted_hashes.add(image_hash)
        
        return images
    
    def _process_image(
        self, 
        image_data: bytes, 
        image_index: int,
        para_idx: int,
        para,
        storage_dir: Path,
        document_id: str
    ) -> Optional[Dict]:
        image_hash = self._calculate_image_hash(image_data)
        
        if not PIL_AVAILABLE:
            width, height = 0, 0
            format_name = "PNG"
            img = None
        else:
            img = Image.open(io.BytesIO(image_data))
            width, height = img.size
            format_name = img.format or "PNG"
        
        ext_map = {
            "PNG": ".png",
            "JPEG": ".jpg",
            "JPG": ".jpg",
            "GIF": ".gif",
            "BMP": ".bmp"
        }
        ext = ext_map.get(format_name, ".png")
        
        image_filename = f"image_{image_hash}{ext}"
        image_path = storage_dir / image_filename
        
        with open(image_path, 'wb') as f:
            f.write(image_data)
        
        thumbnail_path = None
        if img and PIL_AVAILABLE:
            thumbnail_path = self._generate_thumbnail(img, storage_dir, image_hash)
        
        caption = self._find_image_caption(para, image_index) if para else None
        
        image_info = {
            "image_id": f"img_{image_hash}",
            "original_name": f"media/image{image_index}.{ext.lower()}",
            "document_reference": f"图{image_index}",
            "caption": caption or f"图{image_index}",
            "dimensions": {
                "width": width,
                "height": height
            },
            "file_size": len(image_data),
            "format": format_name,
            "storage_path": str(image_path.relative_to(self.base_storage_path)),
            "thumbnail_path": str(thumbnail_path.relative_to(self.base_storage_path)) if thumbnail_path else None,
            "content_hash": image_hash,
            "position": {
                "paragraph_index": para_idx,
                "image_index": image_index,
                "estimated": False
            },
            "metadata": {
                "section_reference": None,
                "has_caption": caption is not None,
                "caption_text": caption
            },
            "extracted_at": None
        }
        
        return image_info
    
    def _generate_thumbnail(self, img, storage_dir: Path, image_hash: str, max_size: Tuple[int, int] = (300, 300)) -> Optional[Path]:
        img.thumbnail(max_size, Image.Resampling.LANCZOS)
        
        thumbnail_filename = f"image_{image_hash}_thumb.jpg"
        thumbnail_path = storage_dir / thumbnail_filename
        
        if img.mode in ('RGBA', 'LA', 'P'):
            background = Image.new('RGB', img.size, (255, 255, 255))
            if img.mode == 'P':
                img = img.convert('RGBA')
            background.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
            img = background
        
        img.save(thumbnail_path, 'JPEG', quality=85)
        return thumbnail_path
    
    def extract_images_from_file(self, file_path: str, document_id: str) -> List[Dict]:
        from datetime import datetime
        
        doc = Document(file_path)
        images = self.extract_images_from_document(doc, document_id)
        
        extracted_at = datetime.now().isoformat()
        for img in images:
            img["extracted_at"] = extracted_at
        
        return images
