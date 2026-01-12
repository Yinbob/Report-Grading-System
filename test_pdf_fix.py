#!/usr/bin/env python3
"""
测试PDF生成修复
"""
import sys
import os
sys.path.append('backend')

from app.core.pdf_generator.generator import PDFReportGenerator

def test_pdf_generation():
    """测试PDF生成功能"""
    try:
        # 创建PDF生成器
        pdf_generator = PDFReportGenerator()

        # 模拟包含HTML标签的评分结果
        grading_result = {
            'total_score': 85.0,
            'detailed_scores': {
                '相关技术的未来发展趋势及我的评价': {
                    'score': 8.0,
                    'max_score': 10.0,
                    'deduction': 2.0,
                    'reason': '该部分对技术发展的分析较为宏观，<para>对具体技术演进路径探讨不足，且个人观点缺乏具体见解',
                    'suggestion': '建议深入分析具体技术<para>，结合行业动态提出更具前瞻性的见解'
                }
            },
            'overall_comment': '总体表现良好，<b>继续保持</b>这种分析深度',
            'improvement_suggestions': '1. 加强技术细节分析\n2. <para>增加个人观点深度'
        }

        # 测试PDF生成
        output_path = 'test_report.pdf'
        pdf_generator.generate_grading_report(
            output_path=output_path,
            student_name='测试学生',
            student_id='20250001',
            assignment_title='测试作业',
            course_name='测试课程',
            grading_result=grading_result,
            submission_date='2024-01-08 10:00:00'
        )

        if os.path.exists(output_path):
            print("PDF生成成功！修复有效")
            os.remove(output_path)  # 清理测试文件
            return True
        else:
            print("PDF文件未生成")
            return False

    except Exception as e:
        print(f"PDF生成失败: {e}")
        return False

if __name__ == "__main__":
    success = test_pdf_generation()
    sys.exit(0 if success else 1)
