"""
File processing utilities for handling uploaded documents
"""
import os
import re
import aiofiles
import zipfile
import tempfile
import hashlib
import subprocess
from pathlib import Path
from typing import Optional, Tuple
from docx import Document
from io import BytesIO
from app.config import settings


class FileProcessor:
    """Handle file uploads and processing"""
    
    def __init__(self):
        self.upload_dir = Path(settings.UPLOAD_DIR).resolve()
        self.upload_dir.mkdir(parents=True, exist_ok=True)
    
    async def save_file(self, file_content: bytes, filename: str, subfolder: str = "") -> str:
        """Save uploaded file to disk, converting .doc to .docx if needed"""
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

        # 检查是否为 .doc 文件，如果是则转换为 .docx
        if safe_filename.lower().endswith('.doc'):
            try:
                print(f"检测到 .doc 文件，正在转换为 .docx: {safe_filename}")
                # 转换为 .docx 内容
                converted_content = self.doc_to_docx(file_content, safe_filename)
                # 修改文件名扩展名
                name_without_ext = safe_filename.rsplit('.', 1)[0]
                safe_filename = f"{name_without_ext}.docx"
                file_content = converted_content
                print(f"转换完成，新文件名: {safe_filename}")
            except Exception as e:
                print(f"转换失败，将保存原始 .doc 文件: {str(e)}")
                # 转换失败时仍保存原始文件

        file_path = (folder / safe_filename).resolve()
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

    def doc_to_docx(self, doc_content: bytes, filename: str = "temp.doc") -> bytes:
        """
        使用 LibreOffice 将 .doc 文件转换为 .docx 格式
        基于测试脚本优化，增加更详细的错误处理和调试信息
        注意：此方法在并发环境下需要顺序执行以避免LibreOffice冲突

        Args:
            doc_content: .doc 文件的字节内容
            filename: 原始文件名（用于临时文件命名）

        Returns:
            转换后的 .docx 文件字节内容

        Raises:
            ValueError: 转换失败时抛出
        """
        # 创建临时目录
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)

            # 清理文件名，确保不包含非法字符
            safe_filename = re.sub(r'[<>:"|?*]', '_', filename)
            if '/' in safe_filename or '\\' in safe_filename:
                safe_filename = os.path.basename(safe_filename)

            # 保存输入文件
            input_file = temp_path / safe_filename
            input_file.write_bytes(doc_content)

            # 显示文件信息
            input_size_mb = len(doc_content) / 1024 / 1024
            print(f"DOC转换: 处理文件 {safe_filename}, 大小: {input_size_mb:.2f} MB")

            # 设置输出目录
            output_dir = temp_path / "converted"
            output_dir.mkdir()

            # 尝试 LibreOffice (soffice) 转换；失败时回退到 macOS 自带的 textutil
            expected_output = output_dir / f"{input_file.stem}.docx"
            cmd = [
                'soffice',
                '--headless',
                '--convert-to', 'docx',
                '--outdir', str(output_dir),
                str(input_file)
            ]

            def _soffice_convert() -> bytes:
                print(f"DOC转换: 执行命令: {' '.join(cmd)}")
                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    errors='ignore',
                    timeout=180  # 3分钟超时
                )
                if result.returncode != 0:
                    error_msg = result.stderr or result.stdout or "未知错误"
                    print(f"DOC转换失败: LibreOffice 返回码 {result.returncode}")
                    if result.stdout:
                        print(f"DOC转换输出: {result.stdout[:300]}...")
                    if result.stderr:
                        print(f"DOC转换错误: {result.stderr[:300]}...")
                    raise ValueError(f"LibreOffice 转换失败: {error_msg}")
                return expected_output.read_bytes()

            def _textutil_convert() -> bytes:
                print(f"DOC转换: 使用 macOS textutil 转换")
                result = subprocess.run(
                    ['textutil', '-convert', 'docx', '-output', str(expected_output), str(input_file)],
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    errors='ignore',
                    timeout=180  # 3分钟超时
                )
                if result.returncode != 0:
                    error_msg = result.stderr or result.stdout or "未知错误"
                    raise ValueError(f"textutil 转换失败: {error_msg}")
                return expected_output.read_bytes()

            try:
                try:
                    docx_content = _soffice_convert()
                except Exception:
                    # soffice 不可用或转换失败时回退到 textutil（macOS 内置）
                    print(f"DOC转换: soffice 不可用或失败，回退到 textutil")
                    docx_content = _textutil_convert()
            except subprocess.TimeoutExpired:
                print(f"DOC转换超时: 文件 {safe_filename} 超过3分钟")
                raise ValueError("文档转换超时（超过3分钟），文件可能过大或过于复杂，请尝试简化文档或分批处理")
            except FileNotFoundError:
                print("DOC转换错误: 未找到 LibreOffice (soffice) 或 textutil")
                raise ValueError("未找到可用的 .doc 转换工具（LibreOffice 或 textutil），无法转换 .doc 文件。请安装 LibreOffice，或将 DOC 文件转换为 DOCX 格式后再上传。")

            # 检查输出文件
            if not expected_output.exists():
                print(f"DOC转换: 未找到输出文件 {expected_output}")
                print(f"DOC转换: 输出目录内容: {list(output_dir.glob('*'))}")
                raise ValueError("转换完成但未找到输出文件")

            # 读取转换后的文件
            output_size_mb = len(docx_content) / 1024 / 1024

            if len(docx_content) == 0:
                raise ValueError("转换后的文件为空")

            # 转换成功，显示统计信息
            ratio = output_size_mb / input_size_mb if input_size_mb > 0 else 0
            print(f"DOC转换成功: 输出文件 {expected_output.name}, 大小: {output_size_mb:.2f} MB, 变化: {ratio:.1%}")

            return docx_content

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
        读取文档（现在所有文件都应为 .docx 格式）

        Args:
            file_path: 文件路径

        Returns:
            Document 对象
        """
        # 现在所有保存的文件都是 .docx 格式，直接读取
        return self.read_docx(file_path)
    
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
    
    def _resolve_docx_body_slice(
        self, doc: Document, report_title: Optional[str] = None
    ) -> Optional[tuple[int, Optional[int]]]:
        """
        与 DocumentStructureConverter 一致：题名+评阅人签字锚点裁切正文；
        report_title 与批改相同，来自 MetadataExtractor.extract_from_filename（可选）。
        """
        try:
            from app.core.document_structure.paper_body_slice import (
                resolve_slice_from_title_and_signature,
            )

            slice_info = resolve_slice_from_title_and_signature(
                doc, report_title=report_title
            )
            if slice_info and slice_info.get("paper_body_anchor_applied"):
                content_start_idx = slice_info.get("content_start_idx")
                content_end_idx = slice_info.get("content_end_idx")
                if content_start_idx is None:
                    return None
                start_idx = content_start_idx + 1
                return start_idx, content_end_idx
        except Exception:
            return None
        return None

    def _extract_text_from_docx_body(
        self,
        doc: Document,
        start_paragraph: int = 0,
        end_paragraph: Optional[int] = None,
    ) -> str:
        """
        Extract DOCX text in the original document order, including tables.
        """
        para_map = {para._element: para for para in doc.paragraphs}
        table_map = {table._element: table for table in doc.tables}

        extracted: List[str] = []
        paragraph_index = 0

        for child in doc.element.body.iterchildren():
            tag = getattr(child, "tag", "")
            if tag.endswith("}p"):
                para = para_map.get(child)
                if para is None:
                    continue
                if paragraph_index >= start_paragraph and (
                    end_paragraph is None or paragraph_index < end_paragraph
                ):
                    text = para.text.replace("\u00a0", " ").strip()
                    if text:
                        extracted.append(text)
                paragraph_index += 1
            elif tag.endswith("}tbl"):
                if paragraph_index >= start_paragraph and (
                    end_paragraph is None or paragraph_index < end_paragraph
                ):
                    table = table_map.get(child)
                    if not table:
                        continue
                    table_markdown = self._table_to_markdown(table)
                    if table_markdown:
                        extracted.append("\n" + table_markdown + "\n")

        return "\n".join(extracted).strip()

    def _extract_notes_from_docx_bytes(self, content: bytes) -> str:
        """
        Extract footnotes/endnotes text from a DOCX (zip) payload.

        说明：python-docx 不会把脚注/尾注当作 doc.paragraphs / doc.element.body 的一部分，
        但很多 Word 文档（尤其是参考文献）会放在 endnotes/footnotes 里。
        """
        try:
            import zipfile
            from io import BytesIO
        except Exception:
            return ""

        def read_member(zf: zipfile.ZipFile, name: str) -> str:
            try:
                data = zf.read(name)
            except KeyError:
                return ""
            return data.decode("utf-8", errors="replace")

        def xml_to_text(xml: str) -> str:
            # very lightweight xml->text; good enough for reference lines
            xml = xml.replace("\u00a0", " ")
            xml = re.sub(r"<w:tab\\b[^>]*/>", "\t", xml)
            xml = re.sub(r"</w:p>", "\n", xml)
            xml = re.sub(r"</w:tr>", "\n", xml)
            xml = re.sub(r"</w:tc>", " ", xml)
            xml = re.sub(r"<[^>]+>", " ", xml)
            xml = re.sub(r"\\s+", " ", xml)
            return xml.strip()

        try:
            with zipfile.ZipFile(BytesIO(content), "r") as zf:
                foot_xml = read_member(zf, "word/footnotes.xml")
                end_xml = read_member(zf, "word/endnotes.xml")
        except Exception:
            return ""

        foot_text = xml_to_text(foot_xml) if foot_xml else ""
        end_text = xml_to_text(end_xml) if end_xml else ""

        notes = "\n".join([t for t in (foot_text, end_text) if t])
        return notes.strip()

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
            from app.core.metadata_extractor.extractor import MetadataExtractor

            fn_meta = MetadataExtractor().extract_from_filename(
                os.path.basename(file_path) or ""
            )
            report_title = fn_meta.get("assignment_title")
            slice_bounds = self._resolve_docx_body_slice(doc, report_title=report_title)
            if slice_bounds is not None:
                start_paragraph, end_paragraph = slice_bounds
            else:
                paragraphs_per_page = 20
                start_paragraph = (start_from_page - 1) * paragraphs_per_page
                end_paragraph = None

            body_text = self._extract_text_from_docx_body(
                doc,
                start_paragraph=start_paragraph,
                end_paragraph=end_paragraph,
            )
            try:
                notes_text = self._extract_notes_from_docx_bytes(Path(file_path).read_bytes())
            except Exception:
                notes_text = ""

            if notes_text:
                return (body_text + "\n\n" + notes_text).strip()
            return body_text
        except (FileNotFoundError, ValueError) as e:
            # 重新抛出文件不存在或格式错误
            raise
        except Exception as e:
            raise ValueError(f"提取Word文档文本失败: {str(e)}")
    
    
    def extract_text_from_document(self, file_path: str, start_from_page: int = 1) -> str:
        """
        提取文档文本（现在所有文件都应为 .docx 格式）

        Args:
            file_path: 文件路径
            start_from_page: 起始页码（从1开始）

        Returns:
            提取的文本内容
        """
        # 现在所有保存的文件都是 .docx 格式，直接提取
        return self.extract_text_from_docx(file_path, start_from_page)
    
    def parse_docx_content(
        self,
        content: bytes,
        start_from_page: int = 1,
        filename: Optional[str] = None,
    ) -> str:
        """
        Parse DOCX file content from bytes

        Args:
            content: DOCX file content as bytes
            start_from_page: Start parsing from this page (1-indexed)
            filename: 可选；若提供则与自动批改相同，从文件名解析 report_title 参与正文锚点裁切

        Returns:
            Extracted text content
        """
        # 首先验证DOCX文件是否有效
        is_valid, error_msg = self.validate_docx_content(content)
        if not is_valid:
            raise ValueError(f"DOCX文件验证失败: {error_msg}")

        report_title = None
        if filename:
            from app.core.metadata_extractor.extractor import MetadataExtractor

            fn_meta = MetadataExtractor().extract_from_filename(
                os.path.basename(filename) or ""
            )
            report_title = fn_meta.get("assignment_title")

        try:
            # 尝试使用python-docx解析
            doc = Document(BytesIO(content))

            slice_bounds = None
            try:
                slice_bounds = self._resolve_docx_body_slice(doc, report_title=report_title)
            except Exception:
                slice_bounds = None

            if slice_bounds is not None:
                start_paragraph, end_paragraph = slice_bounds
            else:
                paragraphs_per_page = 20
                start_paragraph = (start_from_page - 1) * paragraphs_per_page
                end_paragraph = None

            result = self._extract_text_from_docx_body(
                doc,
                start_paragraph=start_paragraph,
                end_paragraph=end_paragraph,
            )

            notes_text = self._extract_notes_from_docx_bytes(content)
            if notes_text:
                result = (result + "\n\n" + notes_text).strip()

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
    
    
    def parse_file_content(self, content: bytes, filename: str, start_from_page: int = 5) -> str:
        """
        解析文件内容（统一入口）
        支持 .doc 和 .docx 格式，.doc 格式会先转换为 .docx

        Args:
            content: 文件内容字节
            filename: 文件名
            start_from_page: 起始页码（默认第5页，与word_check保持一致）

        Returns:
            提取的文本内容
        """
        # 检查文件格式，如果是 .doc 格式先转换为 .docx
        if filename.lower().endswith('.doc'):
            try:
                # 确保只使用文件名，不包含路径
                safe_filename = os.path.basename(filename)
                print(f"快速查重: 检测到DOC文件 {safe_filename}，开始转换为DOCX...")
                content = self.doc_to_docx(content, safe_filename)
                print(f"快速查重: DOC文件 {safe_filename} 转换完成")
            except Exception as e:
                # 如果LibreOffice不可用，提供明确的错误信息
                error_msg = str(e)
                if "LibreOffice" in error_msg or "soffice" in error_msg or "FileNotFoundError" in str(type(e)):
                    raise ValueError(f"DOC文件处理失败: 系统未安装LibreOffice。请安装LibreOffice或将DOC文件转换为DOCX格式后再上传。")
                else:
                    raise ValueError(f"DOC文件转换为DOCX失败: {error_msg}")

        # 解析转换后的 .docx 内容（与批改一致：带文件名题目参与裁切）
        return self.parse_docx_content(content, start_from_page, filename=filename)
    
    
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

