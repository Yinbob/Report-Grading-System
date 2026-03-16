"""
Grading rules API routes
"""
from typing import List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from pydantic import BaseModel
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.grading import GradingRule
from app.models.llm_config import UserLLMConfig
from app.schemas.grading import GradingRuleCreate, GradingRuleResponse, GradingRuleUpdate
from app.config import settings
from app.utils.api_key_crypto import decrypt_api_key
from app.utils.logger import get_logger

router = APIRouter(prefix="/api/grading-rules", tags=["grading-rules"])
logger = get_logger("rules")


@router.get("", response_model=List[GradingRuleResponse])
async def get_rules(
    course_name: str = None,
    db: Session = Depends(get_db)
):
    """Get grading rules"""
    query = db.query(GradingRule)
    
    if course_name:
        query = query.filter(GradingRule.course_name == course_name)
    
    rules = query.order_by(GradingRule.priority.desc()).all()
    return rules


@router.post("", response_model=GradingRuleResponse)
async def create_rule(
    rule_data: GradingRuleCreate,
    db: Session = Depends(get_db)
):
    """Create a new grading rule"""
    new_rule = GradingRule(
        **rule_data.dict(),
        created_by=1
    )
    db.add(new_rule)
    db.commit()
    db.refresh(new_rule)
    return new_rule


@router.get("/{rule_id}", response_model=GradingRuleResponse)
async def get_rule(
    rule_id: int,
    db: Session = Depends(get_db)
):
    """Get grading rule details"""
    rule = db.query(GradingRule).filter(GradingRule.id == rule_id).first()
    if not rule:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Rule not found"
        )
    return rule


@router.put("/{rule_id}", response_model=GradingRuleResponse)
async def update_rule(
    rule_id: int,
    rule_update: GradingRuleUpdate,
    db: Session = Depends(get_db)
):
    """Update grading rule"""
    rule = db.query(GradingRule).filter(GradingRule.id == rule_id).first()
    if not rule:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Rule not found"
        )
    
    update_data = rule_update.dict(exclude_unset=True)
    for key, value in update_data.items():
        setattr(rule, key, value)
    
    db.commit()
    db.refresh(rule)
    return rule


@router.delete("/{rule_id}")
async def delete_rule(
    rule_id: int,
    db: Session = Depends(get_db)
):
    """Delete grading rule"""
    rule = db.query(GradingRule).filter(GradingRule.id == rule_id).first()
    if not rule:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Rule not found"
        )
    
    db.delete(rule)
    db.commit()
    return {"message": "Rule deleted successfully"}


@router.put("/{rule_id}/activate")
async def activate_rule(
    rule_id: int,
    is_active: bool = True,
    db: Session = Depends(get_db)
):
    """Activate or deactivate a rule"""
    rule = db.query(GradingRule).filter(GradingRule.id == rule_id).first()
    if not rule:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Rule not found"
        )
    
    rule.is_active = is_active
    db.commit()
    db.refresh(rule)
    return rule


class PriorityUpdate(BaseModel):
    """优先级更新项"""
    id: int
    priority: int


@router.put("/batch-update-priority")
async def batch_update_priority(
    updates: List[PriorityUpdate],
    db: Session = Depends(get_db)
):
    """批量更新规则优先级"""
    try:
        for update in updates:
            rule = db.query(GradingRule).filter(GradingRule.id == update.id).first()
            if rule:
                rule.priority = update.priority
        
        db.commit()
        return {"message": "优先级更新成功", "updated_count": len(updates)}
    except Exception as e:
        db.rollback()
        logger.error(f"批量更新优先级失败: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"批量更新优先级失败: {str(e)}"
        )


@router.post("/extract-from-file")
async def extract_rules_from_file(
    file: UploadFile = File(...),
    course_name: str = None,
    db: Session = Depends(get_db)
):
    """Extract grading rules from uploaded file using LLM"""
    from pathlib import Path
    import tempfile
    import os
    import json
    from app.core.file_processor.processor import FileProcessor
    from app.core.llm_integration.client import LLMClient
    
    # 验证文件格式（支持.docx, .txt, .pdf等）
    allowed_extensions = ['.docx', '.txt', '.md', '.pdf']
    file_ext = Path(file.filename).suffix.lower()
    if file_ext not in allowed_extensions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的文件格式。支持格式: {', '.join(allowed_extensions)}"
        )
    
    # 读取文件内容到内存（生产环境推荐：避免临时文件）
    content = await file.read()
    
    # 验证文件大小（生产环境安全限制）
    MAX_RULE_FILE_SIZE = 5 * 1024 * 1024  # 5MB限制
    if len(content) > MAX_RULE_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"文件大小超过限制（最大{MAX_RULE_FILE_SIZE / 1024 / 1024}MB）"
        )
    
    # 验证文件内容（对于docx文件，检查ZIP文件头）
    if file_ext == '.docx':
        # DOCX文件实际上是ZIP文件，检查ZIP文件头
        if not content.startswith(b'PK\x03\x04'):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="文件格式错误：不是有效的.docx文件"
            )
    
    # 使用临时文件处理（仅在需要时，如docx需要python-docx库处理）
    # 生产环境建议：使用临时文件上下文管理器确保清理
    import uuid
    temp_file = None
    try:
        # 对于文本文件，可以直接在内存中处理
        if file_ext in ['.txt', '.md']:
            # 文本文件可以直接从内存读取，不需要临时文件
            pass
        else:
            # DOCX等需要库处理的文件，使用临时文件
            temp_dir = Path(tempfile.gettempdir())
            safe_filename = f"rule_extract_{1}_{uuid.uuid4().hex}{file_ext}"
            temp_file = temp_dir / safe_filename
            
            # 保存临时文件
            with open(temp_file, "wb") as f:
                f.write(content)
        
        # 提取文件内容
        file_processor = FileProcessor()
        if file_ext == '.docx':
            try:
                if temp_file is None:
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail="临时文件处理错误"
                    )
                # 使用统一接口提取文本
                file_text = file_processor.extract_text_from_document(str(temp_file), start_from_page=1)
            except Exception as e:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"无法读取Word文档：{str(e)}。请确保文件是有效的.docx格式。"
                )
        elif file_ext in ['.txt', '.md']:
            try:
                # 直接从内存读取，不需要临时文件
                import io
                encodings = ['utf-8', 'gbk', 'gb2312', 'latin-1']
                file_text = None
                for encoding in encodings:
                    try:
                        file_text = content.decode(encoding)
                        break
                    except UnicodeDecodeError:
                        continue
                
                if file_text is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="无法读取文本文件：编码格式不支持"
                    )
            except Exception as e:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"无法读取文本文件：{str(e)}"
                )
        else:
            # PDF需要额外处理，这里先返回错误
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="PDF文件暂不支持，请使用.docx或.txt格式"
            )
        
        # 初始化LLM客户端
        llm_config = db.query(UserLLMConfig).filter(
            UserLLMConfig.user_id == 1,
            UserLLMConfig.is_active == True
        ).first()
        
        if llm_config:
            api_key = decrypt_api_key(llm_config.api_key, settings.SECRET_KEY) or llm_config.api_key
            llm_client = LLMClient(
                api_key=api_key,
                api_base=llm_config.api_base,
                model=llm_config.model,
                timeout=llm_config.timeout,
                max_retries=llm_config.max_retries,
                request_interval_seconds=getattr(llm_config, "request_interval_seconds", None)
            )
        else:
            # 使用规则提取专用配置，如果未配置或无效则使用默认配置

            def is_valid_api_key(key):
                """检查API Key是否有效（不是占位符）"""
                if not key or not isinstance(key, str):
                    return False
                return not (
                    key.strip() == "" or
                    key == "sk-your-api-key-here" or
                    key == "sk-rule-extract-key-here" or  # 规则提取专用占位符
                    key.startswith("sk-placeholder") or
                    len(key.strip()) < 10
                )

            # 优先使用专用配置（如果有效）
            if settings.LLM_RULE_EXTRACT_API_KEY and is_valid_api_key(settings.LLM_RULE_EXTRACT_API_KEY):
                api_key = settings.LLM_RULE_EXTRACT_API_KEY
                api_base = settings.LLM_RULE_EXTRACT_API_BASE or settings.LLM_API_BASE
                model = settings.LLM_RULE_EXTRACT_MODEL or settings.LLM_MODEL
                timeout = settings.LLM_RULE_EXTRACT_TIMEOUT or settings.LLM_TIMEOUT
                max_retries = settings.LLM_RULE_EXTRACT_MAX_RETRIES or settings.LLM_MAX_RETRIES
            else:
                # 使用默认配置
                api_key = settings.LLM_API_KEY
                api_base = settings.LLM_API_BASE
                model = settings.LLM_MODEL
                timeout = settings.LLM_TIMEOUT
                max_retries = settings.LLM_MAX_RETRIES

            llm_client = LLMClient(
                api_key=api_key,
                api_base=api_base,
                model=model,
                timeout=timeout,
                max_retries=max_retries
            )
        
        # 构建提示词，让LLM提取评分规则
        # 智能截取策略：优先保留开头和关键部分，避免简单截断
        MAX_CONTENT_LENGTH = 20000  # 增加到20000字符，适应更多内容
        if len(file_text) > MAX_CONTENT_LENGTH:
            # 智能截取：保留开头（通常包含重要信息）和结尾（可能包含总结）
            # 开头保留60%，结尾保留40%
            start_length = int(MAX_CONTENT_LENGTH * 0.6)
            end_length = int(MAX_CONTENT_LENGTH * 0.4)
            
            file_content_preview = (
                file_text[:start_length] + 
                "\n\n[文档中间部分已省略...]\n\n" + 
                file_text[-end_length:]
            )
            file_content_preview += f"\n\n[注意：文档总长度{len(file_text)}字符，已智能截取关键部分]"
        else:
            file_content_preview = file_text
        
        extraction_prompt = f"""请仔细阅读以下文档内容，提取出评分规则信息。
严格按照文档内容提取评分规则，不要添加任何其他内容。

文档内容：
{file_content_preview}

请从文档中提取评分规则，每个规则包含以下信息：
1. 规则名称（name）：规则的名称
2. 章节类型（section_type）：文档中提到的章节名称，可以是中文或英文，完全按照文档中的实际章节名称提取，不要修改或标准化
3. 满分（max_score）：该章节的满分，通常是数字
4. 权重（weight）：该章节的权重，通常是1.0
5. 评分标准描述（description）：该章节的评分标准和要求
6. 提示词模板（prompt_template）：用于批改该章节的详细提示词，可以使用变量如 {{section_content}}, {{student_name}}, {{course_name}} 等

重要提示：
- 章节类型（section_type）必须完全按照文档中实际出现的章节名称提取，可以是任何名称（中文、英文或混合）
- 不要预设或假设任何特定的章节类型
- 如果文档中提到了多个章节，为每个章节创建一个规则
- 如果文档中没有明确的章节划分，请根据文档内容推断合理的章节和评分标准

请以JSON格式输出，格式如下：
{{
  "rules": [
    {{
      "name": "规则名称",
      "section_type": "文档中的实际章节名称（完全按照文档提取）",
      "max_score": 10.0,
      "weight": 1.0,
      "description": "规则描述",
      "prompt_template": "详细的批改提示词模板，可以使用变量如 {{section_content}}, {{student_name}}, {{course_name}} 等"
    }}
  ],
  "course_name": "课程名称（如果文档中有提到）"
}}

请确保：
1. section_type完全按照文档中的实际章节名称提取
2. prompt_template包含详细的评分标准和要求
3. 所有信息都基于文档内容，不要添加文档中没有的信息"""

        # 调用LLM提取规则
        system_message = {
            "role": "system",
            "content": "你是一位教育专家，擅长从文档中提取和整理评分规则。请仔细分析文档内容，提取出完整的评分规则信息。"
        }
        user_message = {
            "role": "user",
            "content": extraction_prompt
        }
        
        response_text = await llm_client._call_api([system_message, user_message], temperature=0.3)
        
        if not response_text:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="LLM返回为空，请检查LLM配置"
            )
        
        # 解析JSON响应
        try:
            # 尝试从响应中提取JSON
            json_start = response_text.find('{')
            json_end = response_text.rfind('}') + 1
            if json_start >= 0 and json_end > json_start:
                json_str = response_text[json_start:json_end]
                extracted_data = json.loads(json_str)
            else:
                raise ValueError("未找到JSON格式的响应")
        except (json.JSONDecodeError, ValueError) as e:
            # 如果解析失败，返回错误信息
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"LLM返回格式错误，无法解析。响应内容: {response_text[:500]}"
            )
        
        # 验证和格式化返回数据
        rules = extracted_data.get('rules', [])
        if not rules:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="未能从文档中提取到评分规则，请确保文档包含评分标准信息"
            )
        
        # 使用文档中的课程名或传入的课程名
        extracted_course_name = extracted_data.get('course_name') or course_name
        
        # 格式化规则数据
        formatted_rules = []
        for rule in rules:
            formatted_rules.append({
                "name": rule.get('name', '未命名规则'),
                "section_type": rule.get('section_type', ''),
                "max_score": float(rule.get('max_score', 10.0)),
                "weight": float(rule.get('weight', 1.0)),
                "description": rule.get('description', ''),
                "prompt_template": rule.get('prompt_template', ''),
                "course_name": extracted_course_name
            })
        
        return {
            "success": True,
            "message": f"成功提取 {len(formatted_rules)} 条评分规则",
            "rules": formatted_rules,
            "course_name": extracted_course_name
        }
        
    except HTTPException:
        raise
    except Exception as e:
        error_msg = str(e)
        # 提供更友好的错误提示
        if "LLM API Key 未配置" in error_msg:
            error_msg = "LLM API Key 未配置。请先在\"LLM配置\"页面配置LLM API密钥，或检查环境变量设置。"
        elif "LLM API call failed" in error_msg:
            error_msg = f"LLM API调用失败：{error_msg.split(':', 1)[-1] if ':' in error_msg else error_msg}。请检查LLM配置是否正确。"
        elif "timeout" in error_msg.lower():
            error_msg = "请求超时，请检查网络连接或增加超时时间设置。"
        elif "401" in error_msg or "Unauthorized" in error_msg:
            error_msg = "API Key 无效，请检查LLM配置中的API密钥是否正确。"
        elif "404" in error_msg or "Not Found" in error_msg:
            error_msg = "API 端点或模型名称不正确，请检查LLM配置。"
        
        logger.error(
            f"提取评分规则失败: {error_msg}",
            exc_info=True
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=error_msg
        )
    finally:
        # 清理临时文件（生产环境必须确保清理）
        if temp_file and temp_file.exists():
            try:
                os.remove(temp_file)
            except Exception as e:
                # 记录清理失败，但不影响主流程
                logger.warning(f"临时文件清理失败: {temp_file}", exc_info=True)


@router.post("/{rule_id}/test")
async def test_rule(
    rule_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """Test a grading rule with a test document"""
    import tempfile
    import os
    import json
    from app.core.llm_integration.client import LLMClient
    
    logger.info(f"开始测试规则 - ID: {rule_id}, 文件名: {file.filename}")
    
    rule = db.query(GradingRule).filter(GradingRule.id == rule_id).first()
    if not rule:
        logger.warning(f"规则未找到 - ID: {rule_id}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Rule not found"
        )
    
    logger.debug(f"规则信息: {rule.name}, 章节类型: {rule.section_type}, 课程: {rule.course_name}")
    
    # 验证文件格式
    if not file.filename.endswith('.docx'):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only .docx files are supported"
        )
    
    # 直接从内存读取文件内容，不保存到磁盘
    content = await file.read()
    
    temp_file = None
    
    try:
        # 创建临时文件（仅用于处理，不持久化）
        with tempfile.NamedTemporaryFile(delete=False, suffix='.docx') as tmp:
            tmp.write(content)
            temp_file = tmp.name
        
        # 提取文档章节内容
        try:
            from app.core.metadata_extractor.extractor import MetadataExtractor
            metadata_extractor = MetadataExtractor()
            
            # 提取章节（使用规则中的section_type作为期望章节）
            logger.debug(f"开始提取章节，期望章节类型: {rule.section_type}")
            sections = await metadata_extractor.extract_sections(
                temp_file,
                expected_sections=[rule.section_type] if rule.section_type else None,
                filename=file.filename,
                process_images=False  # 规则测试时不需要处理图片
            )
            logger.debug(f"提取到的章节: {list(sections.keys())}")
        except Exception as e:
            import traceback
            error_msg = f"提取章节时出错: {str(e)}\n{traceback.format_exc()}"
            logger.error(f"提取章节失败: {error_msg}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=error_msg
            )
        
        # 获取对应章节的内容（仅使用精确匹配）
        section_content = ""
        if rule.section_type in sections:
            # 精确匹配
            section_content = sections[rule.section_type]
            logger.debug(f"找到匹配章节: '{rule.section_type}'")
        else:
            # 如果没有找到精确匹配的章节，返回错误
            return {
                "success": False,
                "message": f"文档中未找到与规则章节类型 '{rule.section_type}' 精确匹配的章节。\n文档中找到的章节: {', '.join(sections.keys()) if sections else '无'}",
                "result": None
            }
        
        logger.debug(f"提取到章节内容，长度: {len(section_content)} 字符")
        
        # 初始化LLM客户端
        llm_config = db.query(UserLLMConfig).filter(
            UserLLMConfig.user_id == 1,
            UserLLMConfig.is_active == True
        ).first()
        
        if llm_config:
            api_key = decrypt_api_key(llm_config.api_key, settings.SECRET_KEY) or llm_config.api_key
            llm_client = LLMClient(
                api_key=api_key,
                api_base=llm_config.api_base,
                model=llm_config.model,
                timeout=llm_config.timeout,
                max_retries=llm_config.max_retries,
                request_interval_seconds=getattr(llm_config, "request_interval_seconds", None)
            )
        else:
            # 使用默认配置（规则测试使用默认配置，因为需要与批改功能一致）
            llm_client = LLMClient(
                api_key=settings.LLM_API_KEY,
                api_base=settings.LLM_API_BASE,
                model=settings.LLM_MODEL,
                timeout=settings.LLM_TIMEOUT,
                max_retries=settings.LLM_MAX_RETRIES
            )
        
        # 构建提示词
        if not rule.prompt_template:
            return {
                "success": False,
                "message": "规则的提示词模板为空，无法进行测试",
                "result": None
            }
        
        # 处理提示词模板变量替换
        prompt = rule.prompt_template
        prompt = prompt.replace('{{section_content}}', section_content)
        prompt = prompt.replace('{{student_name}}', '测试学生')
        prompt = prompt.replace('{{course_name}}', rule.course_name or '测试课程')
        
        # 处理其他可能的变量格式（向后兼容 {variable} 格式）
        prompt = prompt.replace('{section_content}', section_content)
        prompt = prompt.replace('{student_name}', '测试学生')
        prompt = prompt.replace('{course_name}', rule.course_name or '测试课程')
        
        # 在提示词末尾添加JSON格式要求
        json_format_instruction = """

请以JSON格式返回批改结果，格式如下：
{
  "score_deduction": 扣分数量（数字，例如：0.5表示扣0.5分，0表示不扣分），
  "reason": "扣分原因和评价（字符串）",
  "suggestion": "改进建议（字符串）",
  "confidence": 置信度（0-1之间的数字，例如：0.9），
  "examples": ["具体问题示例1（字符串）", "具体问题示例2（字符串）"]
}

重要说明：
- score_deduction：根据评分标准，给出应扣的分数（0表示满分，最大不超过满分）
- reason：详细说明扣分原因和整体评价
- suggestion：提供具体的改进建议
- confidence：你对这个评分结果的信心程度（0-1）
- examples：列出具体的错误或问题示例（数组，可以为空）

请严格按照以上JSON格式返回，不要添加任何其他文字说明。"""
        
        prompt = prompt + json_format_instruction
        
        logger.debug(f"发送给LLM的提示词，长度: {len(prompt)} 字符")
        
        # 调用LLM
        system_msg = {
            "role": "system",
            "content": "你是一位严格的大学计算机专业教授，正在批改学术综述报告。请严格按照要求返回JSON格式的结果，不要添加任何其他说明文字。"
        }
        result = await llm_client.call_api([system_msg, {"role": "user", "content": prompt}], temperature=0.3)
        
        if not result:
            return {
                "success": False,
                "message": "LLM返回结果为空，请检查LLM配置和网络连接",
                "result": None
            }
        
        # 记录LLM的响应（用于调试）
        logger.debug(f"LLM原始响应，长度: {len(result)} 字符")
        
        # 解析结果（直接解析JSON）
        parsed_result = None
        
        try:
            json_start = result.find('{')
            json_end = result.rfind('}') + 1
            if json_start >= 0 and json_end > json_start:
                json_str = result[json_start:json_end]
                parsed_result = json.loads(json_str)
        except json.JSONDecodeError as e:
            logger.warning(f"JSON解析失败: {str(e)}")
            parsed_result = {
                "raw_response": result,
                "score_deduction": 0,
                "reason": "无法解析LLM返回的JSON格式",
                "suggestion": "请检查LLM返回格式",
                "confidence": 0.0,
                "examples": []
            }
        
        # 记录解析后的结果（用于调试）
        logger.debug(f"解析后的结果: {json.dumps(parsed_result, ensure_ascii=False, indent=2) if parsed_result else 'None'}")
        
        # 计算得分
        max_score = float(rule.max_score) if rule.max_score is not None else 10.0
        score_deduction = parsed_result.get('score_deduction', 0) if parsed_result else 0
        calculated_score = max(0, max_score - score_deduction)
        
        logger.info(
            f"规则测试完成 - ID: {rule_id}, 满分: {max_score}, 扣分: {score_deduction}, "
            f"最终得分: {calculated_score}, 置信度: {parsed_result.get('confidence', 0.0) if parsed_result else 0.0}"
        )
        
        # 构建测试结果数据
        test_result = {
            "success": True,
            "message": "规则测试完成",
            "result": {
                "section_type": rule.section_type or "",
                "section_content": section_content[:1000] + "..." if len(section_content) > 1000 else section_content,  # 章节内容（前1000字符）
                "section_content_length": len(section_content),  # 完整章节内容长度
                "prompt_used": prompt,  # 完整提示词
                "prompt_length": len(prompt),  # 提示词长度
                "llm_response": parsed_result or {},  # LLM解析后的响应
                "llm_raw_response": result,  # LLM原始响应
                "max_score": max_score,
                "score_deduction": parsed_result.get('score_deduction', 0) if parsed_result else 0,
                "calculated_score": calculated_score,
                "confidence": parsed_result.get('confidence', 0.0) if parsed_result else 0.0,
                "reason": parsed_result.get('reason', '') if parsed_result else '',
                "suggestion": parsed_result.get('suggestion', '') if parsed_result else '',
                "examples": parsed_result.get('examples', []) if parsed_result else []
            }
        }
        
        return test_result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"规则测试失败 - ID: {rule_id}",
            extra={"rule_id": rule_id, "error": str(e)},
            exc_info=True
        )
        return {
            "success": False,
            "message": f"测试失败: {str(e)}",
            "result": None
        }
    finally:
        # 立即删除临时文件（测试文件不需要保存）
        if temp_file and os.path.exists(temp_file):
            try:
                os.unlink(temp_file)
            except Exception as e:
                logger.warning(f"删除临时文件失败: {temp_file}", exc_info=True)
