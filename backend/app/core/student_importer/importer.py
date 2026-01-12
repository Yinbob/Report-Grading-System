"""
学生批量导入服务
"""
import pandas as pd
from typing import List, Dict, Tuple
from sqlalchemy.orm import Session
from app.models.user import User, UserRole
# 已删除 Class, ClassStudent 导入
from app.core.auth.security import get_password_hash


class StudentImporter:
    """学生批量导入服务"""
    
    def __init__(self, db: Session):
        self.db = db
    
    def import_from_excel(
        self,
        file_path: str,
        class_id: int,
        default_password: str = "123456"
    ) -> Dict[str, any]:
        """从Excel文件导入学生"""
        try:
            # 读取Excel文件
            df = pd.read_excel(file_path)
            
            # 验证必需的列
            required_columns = ['学号', '姓名']
            missing_columns = [col for col in required_columns if col not in df.columns]
            if missing_columns:
                return {
                    'success': False,
                    'error': f'缺少必需的列：{", ".join(missing_columns)}'
                }
            
            # 已删除班级验证
            
            success_count = 0
            error_count = 0
            errors = []
            
            # 处理每一行
            for idx, row in df.iterrows():
                try:
                    student_id = str(row['学号']).strip()
                    name = str(row['姓名']).strip()
                    email = str(row.get('邮箱', '')).strip() if '邮箱' in df.columns else None
                    
                    if not student_id or not name:
                        error_count += 1
                        errors.append(f"第{idx+2}行：学号或姓名为空")
                        continue
                    
                    # 检查学生是否已存在
                    existing_user = self.db.query(User).filter(
                        User.student_id == student_id
                    ).first()
                    
                    if existing_user:
                        # 已删除班级功能，学生已存在则跳过
                        continue
                    else:
                        # 创建新学生
                        username = f"student_{student_id}"
                        
                        # 确保用户名唯一
                        username_counter = 1
                        original_username = username
                        while self.db.query(User).filter(User.username == username).first():
                            username = f"{original_username}_{username_counter}"
                            username_counter += 1
                        
                        # 确保邮箱唯一
                        if email:
                            email_counter = 1
                            original_email = email
                            while self.db.query(User).filter(User.email == email).first():
                                email = f"{original_email.split('@')[0]}_{email_counter}@{original_email.split('@')[1] if '@' in original_email else 'example.com'}"
                                email_counter += 1
                        
                        new_user = User(
                            username=username,
                            password_hash=get_password_hash(default_password),
                            name=name,
                            student_id=student_id,
                            email=email or f"{student_id}@example.com",
                            role=UserRole.STUDENT,
                            is_active=True
                        )
                        self.db.add(new_user)
                        self.db.flush()  # 获取ID
                        
                        # 已删除班级功能
                        success_count += 1
                
                except Exception as e:
                    error_count += 1
                    errors.append(f"第{idx+2}行：{str(e)}")
            
            # 提交事务
            self.db.commit()
            
            return {
                'success': True,
                'success_count': success_count,
                'error_count': error_count,
                'errors': errors[:10]  # 只返回前10个错误
            }
        
        except Exception as e:
            self.db.rollback()
            return {
                'success': False,
                'error': f'导入失败：{str(e)}'
            }
    
    def get_template_data(self) -> List[Dict]:
        """获取导入模板数据示例"""
        return [
            {
                '学号': '2021001',
                '姓名': '张三',
                '邮箱': 'zhangsan@example.com'
            },
            {
                '学号': '2021002',
                '姓名': '李四',
                '邮箱': 'lisi@example.com'
            }
        ]

