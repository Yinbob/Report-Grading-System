"""
文档转换服务 - Word转HTML预览
"""
import re
from typing import Dict, List
from docx import Document
from docx.shared import RGBColor
from docx.oxml.ns import qn
from docx.oxml import OxmlElement


class DocumentConverter:
    """文档转换器 - 将Word文档转换为HTML预览"""
    
    def __init__(self):
        self.section_keywords = {
            '专业术语': 'terminology',
            '发展历史': 'history',
            '理论介绍': 'theory',
            '应用案例': 'application',
            '未来趋势': 'trends',
            '参考文献': 'references',
        }
    
    def docx_to_html(self, file_path: str, annotations: List[Dict] = None) -> Dict:
        """将Word文档转换为HTML（支持 .docx 和 .doc 格式）"""
        import os
        from pathlib import Path
        
        # 检查文件是否存在
        if not os.path.exists(file_path):
            raise ValueError(f"文件不存在: {file_path}")
        
        # 检查文件扩展名
        file_path_lower = file_path.lower()
        if file_path_lower.endswith('.doc'):
            # 处理 .doc 文件
            return self._doc_to_html(file_path, annotations)
        
        if not file_path_lower.endswith('.docx'):
            raise ValueError(f"不支持的文件格式: {file_path}，仅支持 .doc 和 .docx 格式")
        
        # 处理 .docx 文件
        # 尝试打开文档
        try:
            doc = Document(file_path)
        except ValueError as e:
            # 捕获 python-docx 库抛出的 ValueError
            error_msg = str(e)
            if "is not a Word file" in error_msg or "content type" in error_msg:
                raise ValueError(f"文件格式错误或文件已损坏: {file_path}。请确保文件是有效的 .docx 格式。原始错误: {error_msg}")
            raise
        except Exception as e:
            raise ValueError(f"无法读取Word文档 '{file_path}': {str(e)}。请确保文件是有效的 .docx 格式。")
        html_content = []
        sections = []
        current_section = None
        current_content = []
        
        annotations = annotations or []
        # 创建批注映射（按位置）
        annotation_map = self._build_annotation_map(annotations)
        
        # 处理段落
        for para_idx, para in enumerate(doc.paragraphs):
            text = para.text.strip()
            if not text:
                html_content.append('<p class="empty-line"></p>')
                continue
            
            # 检查是否是章节标题
            is_section_header = False
            for keyword, section_key in self.section_keywords.items():
                if keyword in text and len(text) < 50:
                    # 保存上一个章节
                    if current_section:
                        sections.append({
                            'key': current_section,
                            'content': '\n'.join(current_content),
                            'html': '\n'.join(current_content)
                        })
                    
                    current_section = section_key
                    current_content = []
                    is_section_header = True
                    
                    # 添加章节标题
                    html_content.append(f'<h2 class="section-header" data-section="{section_key}">{text}</h2>')
                    break
            
            if not is_section_header:
                # 处理普通段落
                para_html = self._process_paragraph(para, para_idx, annotation_map)
                html_content.append(para_html)
                if current_section:
                    current_content.append(text)
        
        # 保存最后一个章节
        if current_section:
            sections.append({
                'key': current_section,
                'content': '\n'.join(current_content),
                'html': '\n'.join(current_content)
            })
        
        # 处理表格
        tables_html = []
        for table_idx, table in enumerate(doc.tables):
            table_html = self._process_table(table, table_idx)
            tables_html.append(table_html)
            html_content.append(table_html)
        
        # 生成完整HTML
        full_html = self._generate_full_html('\n'.join(html_content))
        
        return {
            'html': full_html,
            'sections': sections,
            'metadata': {
                'paragraph_count': len(doc.paragraphs),
                'table_count': len(doc.tables),
                'section_count': len(sections)
            }
        }
    
    def _process_paragraph(self, para, para_idx: int, annotation_map: Dict) -> str:
        """处理段落，添加批注高亮"""
        text = para.text
        
        # 检查是否有批注
        para_annotations = annotation_map.get(para_idx, [])
        
        # 处理文本样式
        runs = para.runs
        if not runs:
            # 没有格式的纯文本
            return f'<p class="paragraph" data-para-idx="{para_idx}">{self._escape_html(text)}</p>'
        
        # 处理带格式的文本
        html_parts = []
        for run in runs:
            run_text = run.text
            if not run_text:
                continue
            
            # 检查是否有批注
            annotation_type = None
            annotation_text = None
            for ann in para_annotations:
                ann_text = ann.get('text', '')
                if ann_text in run_text or run_text in ann_text:
                    annotation_type = ann.get('type', '')
                    annotation_text = ann_text
                    break
            
            # 构建样式
            styles = []
            if run.bold:
                styles.append('font-weight: bold')
            if run.italic:
                styles.append('font-style: italic')
            if run.underline:
                styles.append('text-decoration: underline')
            
            # 处理颜色
            if run.font.color and run.font.color.rgb:
                rgb = run.font.color.rgb
                try:
                    if isinstance(rgb, RGBColor):
                        rgb_int = int(rgb)
                    else:
                        rgb_int = rgb
                    color_str = f'#{rgb_int:06x}'
                    styles.append(f'color: {color_str}')
                except (ValueError, TypeError):
                    pass
            
            style_attr = f' style="{"; ".join(styles)}"' if styles else ''
            
            # 添加批注类和标题
            annotation_class = ''
            annotation_attrs = ''
            if annotation_type:
                annotation_class = f' has-annotation annotation-{annotation_type}'
                annotation_attrs = f' title="批注类型: {annotation_type}\\n内容: {annotation_text}"'
            
            escaped_text = self._escape_html(run_text)
            html_parts.append(f'<span class="text-run{annotation_class}"{style_attr}{annotation_attrs}>{escaped_text}</span>')
        
        content = ''.join(html_parts)
        return f'<p class="paragraph" data-para-idx="{para_idx}">{content}</p>'
    
    def _process_table(self, table, table_idx: int) -> str:
        """处理表格"""
        html_parts = ['<table class="doc-table">']
        
        for row in table.rows:
            html_parts.append('<tr>')
            for cell in row.cells:
                cell_text = self._escape_html(cell.text)
                html_parts.append(f'<td>{cell_text}</td>')
            html_parts.append('</tr>')
        
        html_parts.append('</table>')
        return '\n'.join(html_parts)
    
    def _build_annotation_map(self, annotations: List[Dict]) -> Dict:
        """构建批注映射"""
        annotation_map = {}
        for ann in annotations:
            para_idx = ann.get('paragraph_index', 0)
            if para_idx not in annotation_map:
                annotation_map[para_idx] = []
            annotation_map[para_idx].append(ann)
        return annotation_map
    
    def _escape_html(self, text: str) -> str:
        """转义HTML特殊字符"""
        return (text
                .replace('&', '&amp;')
                .replace('<', '&lt;')
                .replace('>', '&gt;')
                .replace('"', '&quot;')
                .replace("'", '&#39;'))
    
    def _doc_to_html(self, file_path: str, annotations: List[Dict] = None) -> Dict:
        """将 .doc 文件转换为HTML（简化版本，因为无法获取完整格式信息）"""
        from app.core.file_processor.processor import FileProcessor
        import os
        
        # 读取文件内容
        with open(file_path, 'rb') as f:
            file_content = f.read()
        
        # 使用 FileProcessor 解析 .doc 文件
        file_processor = FileProcessor()
        try:
            text_content = file_processor.parse_doc_content(file_content, start_from_page=1)
        except Exception as e:
            raise ValueError(f"无法解析 .doc 文件 '{file_path}': {str(e)}")
        
        # 检查是否解析失败（返回了失败标识符）
        if text_content.startswith("[DOC文件解析失败"):
            raise ValueError(f"无法解析 .doc 文件 '{file_path}'，文件可能已损坏或格式不正确")
        
        # 将文本内容转换为HTML
        html_content = []
        sections = []
        current_section = None
        current_content = []
        
        annotations = annotations or []
        annotation_map = self._build_annotation_map(annotations)
        
        # 按行处理文本
        lines = text_content.split('\n')
        para_idx = 0
        
        for line in lines:
            line = line.strip()
            if not line:
                html_content.append('<p class="empty-line"></p>')
                continue
            
            # 检查是否是章节标题
            is_section_header = False
            for keyword, section_key in self.section_keywords.items():
                if keyword in line and len(line) < 50:
                    # 保存上一个章节
                    if current_section:
                        sections.append({
                            'key': current_section,
                            'content': '\n'.join(current_content),
                            'html': '\n'.join(current_content)
                        })
                    
                    current_section = section_key
                    current_content = []
                    is_section_header = True
                    
                    # 添加章节标题
                    html_content.append(f'<h2 class="section-header" data-section="{section_key}">{self._escape_html(line)}</h2>')
                    break
            
            if not is_section_header:
                # 处理普通段落
                para_html = self._process_text_paragraph(line, para_idx, annotation_map)
                html_content.append(para_html)
                if current_section:
                    current_content.append(line)
                para_idx += 1
        
        # 保存最后一个章节
        if current_section:
            sections.append({
                'key': current_section,
                'content': '\n'.join(current_content),
                'html': '\n'.join(current_content)
            })
        
        # 生成完整HTML
        full_html = self._generate_full_html('\n'.join(html_content))
        
        return {
            'html': full_html,
            'sections': sections,
            'metadata': {
                'paragraph_count': para_idx,
                'table_count': 0,  # .doc 文件无法提取表格
                'section_count': len(sections)
            }
        }
    
    def _process_text_paragraph(self, text: str, para_idx: int, annotation_map: Dict) -> str:
        """处理纯文本段落（用于 .doc 文件）"""
        # 检查是否有批注
        para_annotations = annotation_map.get(para_idx, [])
        
        # 检查是否有批注匹配
        annotation_type = None
        annotation_text = None
        for ann in para_annotations:
            ann_text = ann.get('text', '')
            if ann_text in text or text in ann_text:
                annotation_type = ann.get('type', '')
                annotation_text = ann_text
                break
        
        # 添加批注类和标题
        annotation_class = ''
        annotation_attrs = ''
        if annotation_type:
            annotation_class = f' has-annotation annotation-{annotation_type}'
            annotation_attrs = f' title="批注类型: {annotation_type}\\n内容: {annotation_text}"'
        
        escaped_text = self._escape_html(text)
        return f'<p class="paragraph{annotation_class}" data-para-idx="{para_idx}"{annotation_attrs}>{escaped_text}</p>'
    
    def _generate_full_html(self, content: str) -> str:
        """生成完整的HTML文档"""
        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>文档预览</title>
    <style>
        body {{
            font-family: "Microsoft YaHei", "SimSun", Arial, sans-serif;
            line-height: 1.6;
            max-width: 900px;
            margin: 0 auto;
            padding: 20px;
            background-color: #f5f5f5;
        }}
        .document-container {{
            background-color: white;
            padding: 40px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
        }}
        h2.section-header {{
            color: #1890ff;
            border-bottom: 2px solid #1890ff;
            padding-bottom: 10px;
            margin-top: 30px;
            margin-bottom: 20px;
        }}
        p.paragraph {{
            margin: 10px 0;
            text-align: justify;
        }}
        p.paragraph.has-annotation {{
            padding: 4px 8px;
            border-radius: 3px;
            border-left: 3px solid #1890ff;
            background-color: #e6f7ff;
        }}
        p.paragraph.annotation-terminology {{
            background-color: #e6f7ff;
            border-left-color: #1890ff;
        }}
        p.paragraph.annotation-history {{
            background-color: #f6ffed;
            border-left-color: #52c41a;
        }}
        p.paragraph.annotation-theory {{
            background-color: #fff7e6;
            border-left-color: #faad14;
        }}
        p.paragraph.annotation-application {{
            background-color: #fff1f0;
            border-left-color: #ff4d4f;
        }}
        p.paragraph.annotation-trends {{
            background-color: #f9f0ff;
            border-left-color: #722ed1;
        }}
        p.paragraph.annotation-references {{
            background-color: #e6fffb;
            border-left-color: #13c2c2;
        }}
        p.paragraph.annotation-structure {{
            background-color: #fff0f6;
            border-left-color: #eb2f96;
        }}
        p.paragraph.annotation-language {{
            background-color: #fffbe6;
            border-left-color: #fadb14;
        }}
        p.empty-line {{
            height: 1em;
        }}
        .text-run.has-annotation {{
            padding: 2px 4px;
            border-radius: 3px;
            cursor: pointer;
            position: relative;
        }}
        .text-run.has-annotation:hover {{
            opacity: 0.8;
        }}
        .text-run.annotation-terminology {{
            background-color: #e6f7ff;
            border-left: 3px solid #1890ff;
        }}
        .text-run.annotation-history {{
            background-color: #f6ffed;
            border-left: 3px solid #52c41a;
        }}
        .text-run.annotation-theory {{
            background-color: #fff7e6;
            border-left: 3px solid #faad14;
        }}
        .text-run.annotation-application {{
            background-color: #fff1f0;
            border-left: 3px solid #ff4d4f;
        }}
        .text-run.annotation-trends {{
            background-color: #f9f0ff;
            border-left: 3px solid #722ed1;
        }}
        .text-run.annotation-references {{
            background-color: #e6fffb;
            border-left: 3px solid #13c2c2;
        }}
        .text-run.annotation-structure {{
            background-color: #fff0f6;
            border-left: 3px solid #eb2f96;
        }}
        .text-run.annotation-language {{
            background-color: #fffbe6;
            border-left: 3px solid #fadb14;
        }}
        table.doc-table {{
            width: 100%;
            border-collapse: collapse;
            margin: 20px 0;
        }}
        table.doc-table td {{
            border: 1px solid #ddd;
            padding: 8px;
        }}
        table.doc-table tr:nth-child(even) {{
            background-color: #f9f9f9;
        }}
    </style>
</head>
<body>
    <div class="document-container">
        {content}
    </div>
</body>
</html>"""

