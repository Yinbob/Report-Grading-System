"""
批量移除所有API文件中的认证依赖
"""
import os
import re
from pathlib import Path

api_dir = Path(__file__).parent / "app" / "api"

# 需要处理的文件
files_to_process = [
    "assignments.py",
    "submissions.py",
    "files.py",
    "rules.py",
    "analytics.py",
    "llm_config.py",
    "comment_library.py",
    "audit_logs.py",
    "similarity.py",
    "history_docs.py",
    "document_preview.py",
    "quick_check.py",
    "export.py",
    "batch.py",
]

def remove_auth_dependencies(file_path):
    """移除文件中的认证依赖"""
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()
    
    original_content = content
    
    # 移除导入
    content = re.sub(r'from app\.core\.auth\.security import[^\n]*\n', '', content)
    content = re.sub(r'from app\.models\.user import User, UserRole\n', '', content)
    
    # 移除函数参数中的认证依赖
    content = re.sub(r',\s*current_user:\s*User\s*=\s*Depends\(require_role\(\[UserRole\.TEACHER\]\)\)', '', content)
    content = re.sub(r',\s*current_user:\s*User\s*=\s*Depends\(get_current_active_user\)', '', content)
    content = re.sub(r'current_user:\s*User\s*=\s*Depends\(require_role\(\[UserRole\.TEACHER\]\)\),\s*', '', content)
    content = re.sub(r'current_user:\s*User\s*=\s*Depends\(get_current_active_user\),\s*', '', content)
    
    # 替换 current_user 的使用
    content = content.replace('current_user.id', '1')  # 使用默认用户ID
    content = content.replace('current_user.role', 'None')  # 移除角色检查
    content = re.sub(r'if\s+current_user\.role\s*==\s*UserRole\.STUDENT[^\n]*\n[^\n]*raise[^\n]*\n', '', content)
    content = re.sub(r'if\s+.*current_user\.id[^\n]*\n[^\n]*raise[^\n]*\n', '', content)
    
    if content != original_content:
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(content)
        print(f"已更新: {file_path.name}")
        return True
    return False

# 处理所有文件
for filename in files_to_process:
    file_path = api_dir / filename
    if file_path.exists():
        remove_auth_dependencies(file_path)
    else:
        print(f"文件不存在: {filename}")

print("批量处理完成！")

