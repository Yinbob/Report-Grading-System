"""
File processing utilities for handling uploaded documents
"""
import os
import aiofiles
import zipfile
import tempfile
import hashlib
from pathlib import Path
from typing import Optional, Tuple
from docx import Document
from io import BytesIO
from app.config import settings


class FileProcessor:
    """Handle file uploads and processing"""
    
    def __init__(self):
        self.upload_dir = Path(settings.UPLOAD_DIR)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
    
    async def save_file(self, file_content: bytes, filename: str, subfolder: str = "") -> str:
        """Save uploaded file to disk"""
        import re
        import os
        # 清理文件名，移除路径分隔符和非法字符
        safe_filename = filename
        # 如果文件名包含路径，只取最后一部分
        if '/' in safe_filename or '\\' in safe_filename:
            safe_filename = os.path.basename(safe_filename)
        # 移除其他非法字符
        safe_filename = re.sub(r'[<>:"|?*]', '_', safe_filename)
        
        folder = self.upload_dir / subfolder
        folder.mkdir(parents=True, exist_ok=True)
        
        file_path = folder / safe_filename
        async with aiofiles.open(file_path, 'wb') as f:
            await f.write(file_content)
        
        return str(file_path)
    
    def validate_file(self, filename: str, file_size: int) -> tuple[bool, Optional[str]]:
        """Validate uploaded file"""
        # 检查文件名是否为空
        if not filename:
            return False, "文件名为空"

        # Check size
        if file_size > settings.MAX_FILE_SIZE:
            max_size_mb = settings.MAX_FILE_SIZE / 1024 / 1024
            return False, f"文件大小超过限制（最大 {max_size_mb:.1f}MB）"

        return True, None

    def validate_docx_content(self, content: bytes) -> Tuple[bool, Optional[str]]:
        """
        验证DOCX文件内容是否有效

        Args:
            content: 文件内容字节

        Returns:
            (is_valid, error_message): 验证结果和错误信息
        """
        if not content:
            return False, "文件内容为空"

        # 检查文件大小
        if len(content) < 100:  # DOCX文件最小大小
            return False, "文件过小，不是有效的DOCX文件"

        try:
            # 检查是否是有效的ZIP文件（DOCX本质上是ZIP格式）
            with zipfile.ZipFile(BytesIO(content)) as zf:
                # 检查必要的文件是否存在
                required_files = [
                    'word/document.xml',  # 主要文档内容
                    '[Content_Types].xml',  # 内容类型定义
                ]

                missing_files = []
                for required_file in required_files:
                    try:
                        zf.getinfo(required_file)
                    except KeyError:
                        missing_files.append(required_file)

                if missing_files:
                    return False, f"DOCX文件结构不完整，缺少必要文件: {', '.join(missing_files)}"

                # 尝试读取主要文档文件，验证内容
                try:
                    with zf.open('word/document.xml') as f:
                        doc_content = f.read(1024)  # 只读取前1KB验证
                        if not doc_content:
                            return False, "文档内容为空"
                except Exception as e:
                    return False, f"无法读取文档内容: {str(e)}"

            return True, None

        except zipfile.BadZipFile:
            return False, "文件不是有效的ZIP格式，无法识别为DOCX文件"
        except Exception as e:
            return False, f"DOCX文件验证失败: {str(e)}"
    
    def read_docx(self, file_path: str) -> Document:
        """Read a DOCX file"""
        from pathlib import Path
        from app.utils.path_validator import validate_file_path
        import tempfile
        
        try:
            # 检查是否为临时文件，如果是则允许临时目录
            temp_dir = tempfile.gettempdir()
            file_path_obj = Path(file_path)
            if str(file_path_obj.resolve()).startswith(str(Path(temp_dir).resolve())):
                # 临时文件，允许临时目录
                validated_path = validate_file_path(file_path, allowed_base_dir=temp_dir)
            else:
                # 普通文件，使用默认验证（允许uploads目录）
                validated_path = validate_file_path(file_path)
            
            # 检查文件是否存在
            if not validated_path.exists():
                raise FileNotFoundError(f"文件不存在: {validated_path}")
            
            # 检查是否为文件
            if not validated_path.is_file():
                raise ValueError(f"路径不是文件: {validated_path}")
            
            return Document(str(validated_path))
        except FileNotFoundError:
            raise
        except ValueError:
            raise
        except Exception as e:
            # 提供更详细的错误信息
            raise ValueError(f"无法读取Word文档 '{file_path}': {str(e)}。请确保文件是有效的.docx格式。")
    
    def read_document(self, file_path: str):
        """
        根据文件扩展名读取文档（支持 .docx 和 .doc）
        
        Args:
            file_path: 文件路径
            
        Returns:
            .docx 文件返回 Document 对象，.doc 文件返回文本内容字符串
        """
        from app.utils.path_validator import safe_read_file
        
        file_path_lower = file_path.lower()
        if file_path_lower.endswith('.docx'):
            return self.read_docx(file_path)
        elif file_path_lower.endswith('.doc'):
            # .doc 文件无法返回 Document 对象，返回文本内容
            # 使用安全的文件读取方法
            content = safe_read_file(file_path)
            return self.parse_doc_content(content, start_from_page=1)
        else:
            raise ValueError(f"不支持的文件格式: {file_path}，仅支持 .doc 和 .docx 格式")
    
    def get_start_paragraph_from_page(self, file_path: str, start_from_page: int) -> int:
        """
        根据页码获取起始段落索引（使用估算方法）
        
        Args:
            file_path: Word文档路径（未使用，保留以兼容接口）
            start_from_page: 起始页码（从1开始）
            
        Returns:
            起始段落索引（从0开始）
            估算方法：每页约20个段落
        """
        # 使用估算方法：每页约20个段落
        paragraphs_per_page = 20
        return (start_from_page - 1) * paragraphs_per_page
    
    def extract_text_from_docx(self, file_path: str, start_from_page: int = 1) -> str:
        """
        Extract plain text from DOCX file
        
        Args:
            file_path: Path to the DOCX file
            start_from_page: Start extracting from this page (1-indexed). 
                           Since python-docx doesn't support page numbers directly,
                           we approximate using paragraph count (20 paragraphs per page).
        """
        try:
            # read_docx已经包含了路径验证和存在性检查
            doc = self.read_docx(file_path)
            paragraphs = []
            
            # 计算起始段落索引（估算方法：每页约20个段落）
            paragraphs_per_page = 20
            start_paragraph = (start_from_page - 1) * paragraphs_per_page
            
            # Extract paragraphs starting from the specified page
            for i, para in enumerate(doc.paragraphs):
                if i >= start_paragraph:
                    text = para.text.strip()
                    if text:
                        paragraphs.append(text)
            
            # Extract table content and convert to Markdown format
            for table in doc.tables:
                # Convert table to Markdown format
                table_markdown = self._table_to_markdown(table)
                if table_markdown:
                    paragraphs.append("\n" + table_markdown + "\n")
            
            # Filter out empty lines
            paragraphs = [line for line in paragraphs if line.strip()]
            
            return '\n'.join(paragraphs)
        except (FileNotFoundError, ValueError) as e:
            # 重新抛出文件不存在或格式错误
            raise
        except Exception as e:
            raise ValueError(f"提取Word文档文本失败: {str(e)}")
    
    def extract_text_from_doc(self, file_path: str, start_from_page: int = 1) -> str:
        """
        Extract plain text from DOC file
        
        Args:
            file_path: Path to the DOC file
            start_from_page: Start extracting from this page (1-indexed)
        """
        from app.utils.path_validator import safe_read_file
        import tempfile
        
        try:
            # 检查是否为临时文件，如果是则允许临时目录
            temp_dir = tempfile.gettempdir()
            file_path_obj = Path(file_path)
            if str(file_path_obj.resolve()).startswith(str(Path(temp_dir).resolve())):
                # 临时文件，允许临时目录
                content = safe_read_file(file_path, allowed_base_dir=temp_dir)
            else:
                # 普通文件，使用默认验证（允许uploads目录）
                content = safe_read_file(file_path)
            return self.parse_doc_content(content, start_from_page=start_from_page)
        except FileNotFoundError as e:
            raise ValueError(f"文件不存在: {str(e)}")
        except Exception as e:
            raise ValueError(f"提取DOC文档文本失败: {str(e)}")
    
    def extract_text_from_document(self, file_path: str, start_from_page: int = 1) -> str:
        """
        根据文件扩展名提取文本（支持 .docx 和 .doc）
        
        Args:
            file_path: 文件路径
            start_from_page: 起始页码（从1开始）
            
        Returns:
            提取的文本内容
        """
        file_path_lower = file_path.lower()
        try:
            if file_path_lower.endswith('.docx'):
                return self.extract_text_from_docx(file_path, start_from_page)
            elif file_path_lower.endswith('.doc'):
                return self.extract_text_from_doc(file_path, start_from_page)
            else:
                raise ValueError(f"不支持的文件格式: {file_path}，仅支持 .doc 和 .docx 格式")
        except (FileNotFoundError, ValueError) as e:
            # 重新抛出文件不存在或格式错误
            raise
        except Exception as e:
            raise ValueError(f"提取文档文本失败: {str(e)}")
    
    def parse_docx_content(self, content: bytes, start_from_page: int = 1) -> str:
        """
        Parse DOCX file content from bytes

        Args:
            content: DOCX file content as bytes
            start_from_page: Start parsing from this page (1-indexed)

        Returns:
            Extracted text content
        """
        # 首先验证DOCX文件是否有效
        is_valid, error_msg = self.validate_docx_content(content)
        if not is_valid:
            raise ValueError(f"DOCX文件验证失败: {error_msg}")

        try:
            # 尝试使用python-docx解析
            doc = Document(BytesIO(content))
            full_text = []

            # 计算起始段落索引（估算方法：每页约20个段落）
            paragraphs_per_page = 20
            start_paragraph = (start_from_page - 1) * paragraphs_per_page

            # Process paragraphs
            for i, para in enumerate(doc.paragraphs):
                if i >= start_paragraph and para.text.strip():
                    full_text.append(para.text)

            # Process tables - convert to Markdown format
            for table in doc.tables:
                table_markdown = self._table_to_markdown(table)
                if table_markdown:
                    full_text.append("\n" + table_markdown + "\n")

            # Filter empty lines
            full_text = [line for line in full_text if line.strip()]

            result = '\n'.join(full_text)
            if not result.strip():
                raise ValueError("解析后文档内容为空")

            return result

        except Exception as e:
            # 如果python-docx解析失败，尝试备用方法
            error_msg = str(e)
            if "NULL" in error_msg or "archive" in error_msg:
                raise ValueError(f"DOCX文件损坏或格式异常: {error_msg}")
            else:
                raise ValueError(f"DOCX解析失败: {error_msg}")
    
    def parse_doc_content(self, content: bytes, start_from_page: int = 5) -> str:
        """
        Parse DOC file content from bytes (按照word_check系统的实现方式)
        
        Args:
            content: DOC file content as bytes
            start_from_page: Start parsing from this page (1-indexed, default 5)
        
        Returns:
            Extracted text content
        """
        try:
            import textract
            from app.utils.logger import get_logger
            logger = get_logger("file_processor")
            
            
            # 使用tempfile创建临时文件，自动处理文件路径和删除
            with tempfile.NamedTemporaryFile(suffix=".doc", delete=False) as temp_file:
                temp_file.write(content)
                temp_file_path = temp_file.name
            
            try:
                # 使用textract解析doc文件，只使用utf-8编码，提高速度
                text = textract.process(temp_file_path, encoding='utf-8', method='antiword').decode('utf-8', errors='ignore')
                
                # 处理文本，从第start_from_page页开始
                # 由于textract无法直接获取页码，我们使用字符数来近似估算
                # 假设平均每页有3000个字符（可根据实际情况调整）
                chars_per_page = 3000
                start_char = (start_from_page - 1) * chars_per_page
                
                # 如果文本长度超过start_char，从start_char开始截取
                if len(text) > start_char:
                    text = text[start_char:]
                
                # 移除多余的空白字符
                text = '\n'.join([line.strip() for line in text.splitlines() if line.strip()])
                
                return text
            finally:
                # 确保临时文件被删除
                if os.path.exists(temp_file_path):
                    os.remove(temp_file_path)
        except Exception as e:
            from app.utils.logger import get_logger
            logger = get_logger("file_processor")
            logger.warning(f"解析DOC文件失败: {str(e)}", exc_info=True)
            
            # 如果解析失败，返回唯一标识符，避免所有失败的DOC文件都返回相同内容
            # 使用唯一标识符+文件哈希，确保每个失败的DOC文件返回不同的内容
            file_hash = hashlib.md5(content[:1000]).hexdigest()  # 使用前1000字节生成哈希
            return f"[DOC文件解析失败，唯一ID: {file_hash}]"
    
    def parse_file_content(self, content: bytes, filename: str, start_from_page: int = 5) -> str:
        """
        根据文件扩展名选择合适的解析方法（统一入口）
        
        Args:
            content: 文件内容字节
            filename: 文件名
            start_from_page: 起始页码（默认第5页，与word_check保持一致）
        
        Returns:
            提取的文本内容
        """
        if filename.lower().endswith('.docx'):
            return self.parse_docx_content(content, start_from_page)
        elif filename.lower().endswith('.doc'):
            return self.parse_doc_content(content, start_from_page)
        else:
            raise ValueError(f"不支持的文件格式: {filename}，仅支持.doc和.docx格式")
    
    
    def extract_tables_from_docx(self, file_path: str) -> list:
        """Extract tables from DOCX file"""
        doc = self.read_docx(file_path)
        tables = []
        for table in doc.tables:
            table_data = []
            for row in table.rows:
                row_data = [cell.text for cell in row.cells]
                table_data.append(row_data)
            tables.append(table_data)
        return tables
    
    def get_file_info(self, file_path: str) -> dict:
        """Get file information"""
        path = Path(file_path)
        if not path.exists():
            return {}
        
        stat = path.stat()
        return {
            "filename": path.name,
            "size": stat.st_size,
            "created_at": stat.st_ctime,
            "modified_at": stat.st_mtime,
        }
    
    async def delete_file(self, file_path: str) -> bool:
        """Delete a file"""
        try:
            path = Path(file_path)
            if path.exists():
                path.unlink()
                return True
            return False
        except Exception:
            return False
    
    def _table_to_markdown(self, table) -> str:
        """
        Convert a Word table to Markdown format
        
        Args:
            table: python-docx Table object
            
        Returns:
            Markdown formatted table string
        """
        if not table.rows:
            return ""
        
        markdown_lines = []
        
        # Extract all rows
        rows_data = []
        for row in table.rows:
            row_data = []
            for cell in row.cells:
                # Extract text from all paragraphs in the cell
                cell_content = ''
                if hasattr(cell, 'paragraphs'):
                    cell_content = ' '.join([p.text.strip() for p in cell.paragraphs if p.text.strip()])
                # Clean up cell content (remove extra whitespace)
                cell_content = ' '.join(cell_content.split())
                row_data.append(cell_content)
            if any(cell for cell in row_data):  # Only add non-empty rows
                rows_data.append(row_data)
        
        if not rows_data:
            return ""
        
        # Determine number of columns (use max columns from all rows)
        max_cols = max(len(row) for row in rows_data) if rows_data else 0
        if max_cols == 0:
            return ""
        
        # Normalize all rows to have the same number of columns
        normalized_rows = []
        for row in rows_data:
            normalized_row = row + [''] * (max_cols - len(row))
            normalized_rows.append(normalized_row[:max_cols])
        
        # Build Markdown table
        # Header row (first row)
        if normalized_rows:
            header_row = normalized_rows[0]
            markdown_lines.append("| " + " | ".join(header_row) + " |")
            # Separator row
            markdown_lines.append("| " + " | ".join(["---"] * max_cols) + " |")
            # Data rows
            for row in normalized_rows[1:]:
                markdown_lines.append("| " + " | ".join(row) + " |")
        
        return "\n".join(markdown_lines)

