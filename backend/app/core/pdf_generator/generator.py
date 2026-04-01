"""
PDF批改报告生成器
"""
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
from reportlab.lib import colors
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_JUSTIFY
from typing import Dict, List
import json
import re
from datetime import datetime


class PDFReportGenerator:
    """PDF批改报告生成器"""

    def __init__(self):
        self.chinese_font_name = self._register_chinese_font()
        self.styles = getSampleStyleSheet()
        self._setup_custom_styles()

    def _clean_html_tags(self, text: str) -> str:
        """清理文本中的HTML/XML标签，避免PDF生成时的解析错误"""
        if not text:
            return text

        # 使用正则表达式移除HTML/XML标签
        # 移除常见的HTML标签，如 <tag>, </tag>, <tag attr="value">
        cleaned_text = re.sub(r'<[^>]+>', '', text)

        # 移除可能的未闭合标签残留
        cleaned_text = re.sub(r'</?\w+', '', cleaned_text)

        # 清理多余的空格
        cleaned_text = re.sub(r'\s+', ' ', cleaned_text).strip()

        return cleaned_text
    
    def _register_chinese_font(self):
        """注册中文字体"""
        import platform
        import os
        
        # 尝试注册中文字体
        font_name = 'ChineseFont'
        
        # Windows系统字体路径
        if platform.system() == 'Windows':
            font_paths = [
                'C:/Windows/Fonts/simsun.ttc',  # 宋体
                'C:/Windows/Fonts/simhei.ttf',  # 黑体
                'C:/Windows/Fonts/msyh.ttc',   # 微软雅黑
                'C:/Windows/Fonts/simkai.ttf',  # 楷体
            ]
        elif platform.system() == 'Darwin':  # macOS
            font_paths = [
                '/System/Library/Fonts/PingFang.ttc',
                '/System/Library/Fonts/STHeiti Light.ttc',
                '/Library/Fonts/Microsoft/msyh.ttf',
            ]
        else:  # Linux
            font_paths = [
                '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
                '/usr/share/fonts/truetype/arphic/uming.ttc',
                '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
            ]
        
        # 尝试注册第一个可用的字体
        for font_path in font_paths:
            if os.path.exists(font_path):
                try:
                    pdfmetrics.registerFont(TTFont(font_name, font_path))
                    return font_name
                except Exception as e:
                    continue
        
        # 如果找不到系统字体，使用ReportLab内置字体（可能不支持中文，但至少不会报错）
        # 这种情况下中文会显示为方框，但至少不会崩溃
        return 'Helvetica'
    
    def _setup_custom_styles(self):
        """设置自定义样式"""
        # 标题样式
        if 'CustomTitle' not in self.styles.byName:
            self.styles.add(ParagraphStyle(
                name='CustomTitle',
                parent=self.styles['Heading1'],
                fontName=self.chinese_font_name,
                fontSize=24,
                textColor=colors.HexColor('#1890ff'),
                spaceAfter=30,
                alignment=TA_CENTER
            ))
        
        # 章节标题样式
        if 'SectionTitle' not in self.styles.byName:
            self.styles.add(ParagraphStyle(
                name='SectionTitle',
                parent=self.styles['Heading2'],
                fontName=self.chinese_font_name,
                fontSize=16,
                textColor=colors.HexColor('#1890ff'),
                spaceAfter=12,
                spaceBefore=20
            ))
        
        # 正文样式 - BodyText 已存在，需要修改而不是添加
        if 'BodyText' in self.styles.byName:
            # 修改现有的 BodyText 样式
            body_style = self.styles['BodyText']
            body_style.fontName = self.chinese_font_name
            body_style.fontSize = 11
            body_style.leading = 16
            body_style.alignment = TA_JUSTIFY
        else:
            # 如果不存在（理论上不会发生），则添加
            self.styles.add(ParagraphStyle(
                name='BodyText',
                parent=self.styles['Normal'],
                fontName=self.chinese_font_name,
                fontSize=11,
                leading=16,
                alignment=TA_JUSTIFY
            ))
        
        # 评语样式
        if 'CommentText' not in self.styles.byName:
            self.styles.add(ParagraphStyle(
                name='CommentText',
                parent=self.styles['Normal'],
                fontName=self.chinese_font_name,
                fontSize=10,
                leading=14,
                leftIndent=20,
                textColor=colors.HexColor('#666666')
            ))
        
        # 表格文本样式
        if 'TableText' not in self.styles.byName:
            self.styles.add(ParagraphStyle(
                name='TableText',
                parent=self.styles['Normal'],
                fontName=self.chinese_font_name,
                fontSize=9,
                leading=11,
                alignment=TA_LEFT,
                leftIndent=0,
                rightIndent=0
            ))
    
    def generate_grading_report(
        self,
        output_path: str,
        student_name: str,
        student_id: str,
        assignment_title: str,
        course_name: str,
        grading_result: Dict,
        submission_date: str = None
    ) -> str:
        """生成批改报告PDF"""
        doc = SimpleDocTemplate(
            output_path,
            pagesize=A4,
            rightMargin=72,
            leftMargin=72,
            topMargin=72,
            bottomMargin=72
        )
        
        story = []
        
        # 标题
        story.append(Paragraph("作业批改报告", self.styles['CustomTitle']))
        story.append(Spacer(1, 0.3*inch))
        
        # 表格文本样式已在初始化时创建
        table_text_style = self.styles['TableText']
        
        # 转义HTML特殊字符
        def escape_html(text):
            if not text:
                return ''
            return (text.replace('&', '&amp;')
                    .replace('<', '&lt;')
                    .replace('>', '&gt;')
                    .replace('"', '&quot;')
                    .replace("'", '&#39;'))
        
        # 基本信息 - 使用Paragraph防止溢出
        info_data = [
            ['学生姓名', Paragraph(escape_html(student_name), table_text_style)],
            ['学号', Paragraph(escape_html(student_id), table_text_style)],
            ['课程名称', Paragraph(escape_html(course_name), table_text_style)],
            ['作业标题', Paragraph(escape_html(assignment_title), table_text_style)],
        ]
        
        if submission_date:
            info_data.append(['提交时间', Paragraph(escape_html(submission_date), table_text_style)])
        
        # 动态计算列宽
        table_width = A4[0] - 144  # 减去左右边距
        info_table = Table(info_data, colWidths=[table_width * 0.3, table_width * 0.7])
        info_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#f0f0f0')),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (0, -1), self.chinese_font_name),  # 标签列
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 1, colors.grey),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),  # 顶部对齐
            ('WORDWRAP', (0, 0), (-1, -1)),  # 启用自动换行
        ]))
        story.append(info_table)
        story.append(Spacer(1, 0.3*inch))
        
        # 总分
        total_score = grading_result.get('total_score', 0)
        detailed_scores = grading_result.get('detailed_scores', {})
        
        # 计算总分（从detailed_scores中累加）
        calculated_max_score = sum(
            score_info.get('max_score', 0) 
            for score_info in detailed_scores.values() 
            if isinstance(score_info, dict)
        )
        max_score = calculated_max_score if calculated_max_score > 0 else 80.0
        
        score_text = f"<b>总分：{total_score:.2f} / {max_score:.0f}</b>"
        story.append(Paragraph(score_text, self.styles['SectionTitle']))
        story.append(Spacer(1, 0.2*inch))
        
        # 详细评分 - 根据实际的detailed_scores动态生成
        if detailed_scores:
            story.append(Paragraph("详细评分", self.styles['SectionTitle']))
            
            score_data = [['评分指标', '满分', '得分', '扣分', '评语']]

            def _grading_failed_truthy(info: Dict) -> bool:
                v = info.get('grading_failed', False)
                if isinstance(v, bool):
                    return v
                if isinstance(v, str):
                    return v.strip().lower() in ('true', '1', 'yes')
                return bool(v)
            
            # 遍历实际的评分项，而不是硬编码
            for section_name, score_info in detailed_scores.items():
                if not isinstance(score_info, dict):
                    continue

                # 确保数值类型正确，不使用硬编码默认值
                score = score_info.get('score')
                max_score_item = score_info.get('max_score')
                deduction = score_info.get('deduction')

                if _grading_failed_truthy(score_info):
                    try:
                        max_score_item = float(max_score_item) if max_score_item not in (None, '') else 10.0
                    except (TypeError, ValueError):
                        max_score_item = 10.0
                    max_score_item = max_score_item if max_score_item > 0 else 10.0
                    score = 0.0
                    deduction = max_score_item
                elif score is None or max_score_item is None:
                    # 如果score或max_score无效，跳过这一项
                    continue

                # 确保是数值类型
                try:
                    score = float(score) if score != '' else 0.0
                    max_score_item = float(max_score_item) if max_score_item != '' else 0.0
                    deduction = float(deduction) if deduction is not None and deduction != '' else (max_score_item - score)
                except (ValueError, TypeError):
                    continue

                # 数据验证和一致性检查
                try:
                    score = float(score) if score is not None else 0.0
                    max_score_item = float(max_score_item) if max_score_item is not None else 10.0
                    deduction = float(deduction) if deduction is not None else max_score_item

                    # 确保数据合理性
                    if max_score_item <= 0:
                        max_score_item = 10.0

                    # 确保score在合理范围内
                    score = max(0, min(score, max_score_item))

                    # 重新计算deduction，确保数据一致性：deduction = max_score - score
                    deduction = max_score_item - score

                    # 最终验证：确保 deduction >= 0
                    deduction = max(0, deduction)

                except (ValueError, TypeError):
                    # 如果数据转换失败，使用默认值
                    score = 0.0
                    max_score_item = 10.0
                    deduction = 10.0

                reason = score_info.get('reason', '') or score_info.get('comment', '')
                
                # 将文本转换为Paragraph对象，支持自动换行
                section_name_para = Paragraph(escape_html(section_name), table_text_style)
                reason_para = Paragraph(escape_html(reason), table_text_style) if reason else Paragraph('', table_text_style)
                
                score_data.append([
                    section_name_para,  # 使用Paragraph支持换行
                    f"{max_score_item:.0f}",
                    f"{score:.2f}",
                    f"{deduction:.2f}",
                    reason_para  # 使用Paragraph支持换行
                ])
            
            # 动态计算列宽（根据内容调整）
            if len(score_data) > 1:
                # 表格总宽度约为页面宽度减去边距
                table_width = A4[0] - 144  # 减去左右边距
                col_widths = [
                    table_width * 0.22,  # 评分指标 22%
                    table_width * 0.12,  # 满分 12%
                    table_width * 0.12,  # 得分 12%
                    table_width * 0.12,  # 扣分 12%
                    table_width * 0.42,  # 评语 42%（增加宽度）
                ]
                
                score_table = Table(score_data, colWidths=col_widths, repeatRows=1)
                score_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1890ff')),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('ALIGN', (0, 1), (0, -1), 'LEFT'),  # 评分指标左对齐
                    ('ALIGN', (4, 1), (4, -1), 'LEFT'),  # 评语左对齐
                    ('FONTNAME', (0, 0), (-1, 0), self.chinese_font_name),
                    ('FONTSIZE', (0, 0), (-1, 0), 11),
                    ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
                    ('TOPPADDING', (0, 0), (-1, 0), 12),
                    ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#fafafa')),
                    ('FONTNAME', (1, 1), (3, -1), self.chinese_font_name),  # 数字列使用中文字体
                    ('FONTSIZE', (1, 1), (3, -1), 10),
                    ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
                    ('TOPPADDING', (0, 1), (-1, -1), 6),
                    ('GRID', (0, 0), (-1, -1), 1, colors.grey),
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),  # 改为TOP对齐，让文字从顶部开始
                    ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f5f5f5')]),
                    ('WORDWRAP', (0, 0), (-1, -1)),  # 启用自动换行
                ]))
                story.append(score_table)
                story.append(Spacer(1, 0.3*inch))
            
            # 详细评语 - 只显示有内容的项
            has_detailed_comments = any(
                score_info.get('reason', '') or score_info.get('suggestion', '')
                for score_info in detailed_scores.values()
                if isinstance(score_info, dict)
            )
            
            if has_detailed_comments:
                story.append(Paragraph("详细评语", self.styles['SectionTitle']))
                
                for section_name, score_info in detailed_scores.items():
                    if not isinstance(score_info, dict):
                        continue
                    
                    reason = score_info.get('reason', '')
                    suggestion = score_info.get('suggestion', '')
                    
                    if reason or suggestion:
                        story.append(Paragraph(f"<b>{section_name}</b>", self.styles['BodyText']))

                        if reason:
                            clean_reason = self._clean_html_tags(reason)
                            story.append(Paragraph(f"扣分原因：{clean_reason}", self.styles['CommentText']))

                        if suggestion:
                            clean_suggestion = self._clean_html_tags(suggestion)
                            story.append(Paragraph(f"改进建议：{clean_suggestion}", self.styles['CommentText']))
                        
                        story.append(Spacer(1, 0.15*inch))
        
        # 总体评语
        overall_comment = grading_result.get('overall_comment', '')
        if overall_comment:
            story.append(PageBreak())
            story.append(Paragraph("总体评语", self.styles['SectionTitle']))
            # 将总体评语按段落分割，每段单独显示
            comment_paragraphs = overall_comment.split('\n')
            for para in comment_paragraphs:
                para_text = para.strip()
                if para_text:
                    clean_para_text = self._clean_html_tags(para_text)
                    story.append(Paragraph(clean_para_text, self.styles['BodyText']))
                    story.append(Spacer(1, 0.1*inch))
        
        # 改进建议 - 优化布局
        improvement_suggestions = grading_result.get('improvement_suggestions', '')
        if improvement_suggestions:
            if overall_comment:
                story.append(Spacer(1, 0.2*inch))
            else:
                story.append(PageBreak())
            story.append(Paragraph("改进建议", self.styles['SectionTitle']))
            story.append(Spacer(1, 0.15*inch))
            
            # 将改进建议按段落分割，每段单独显示，并添加项目符号样式
            suggestion_paragraphs = improvement_suggestions.split('\n')
            for idx, para in enumerate(suggestion_paragraphs):
                para_text = para.strip()
                if para_text:
                    clean_para_text = self._clean_html_tags(para_text)
                    # 如果段落以数字或符号开头，保持原样；否则添加项目符号
                    if clean_para_text[0].isdigit() or clean_para_text[0] in ['•', '·', '-', '1.', '2.', '3.', '4.', '5.']:
                        story.append(Paragraph(clean_para_text, self.styles['BodyText']))
                    else:
                        # 添加项目符号
                        story.append(Paragraph(f"• {clean_para_text}", self.styles['BodyText']))
                    story.append(Spacer(1, 0.1*inch))
        
        # 生成PDF
        doc.build(story)
        return output_path

