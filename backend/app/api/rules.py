"""
Grading rules API routes
"""
import json
import re
from json import JSONDecoder
from pathlib import Path
from typing import List, Dict, Any, Optional
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from pydantic import BaseModel
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.grading import GradingRule
from app.models.llm_config import UserLLMConfig
from app.schemas.grading import GradingRuleCreate, GradingRuleResponse, GradingRuleUpdate
from app.config import settings
from app.utils.api_key_crypto import decrypt_api_key
from app.utils.llm_config_owner import llm_config_owner_user_id
from app.utils.logger import get_logger
from app.utils.grading_merge import clamp_ai_deduction
from app.core.prompt_config.loader import get_yaml_str
from app.core.llm_integration.client import LLMClient

router = APIRouter(prefix="/api/grading-rules", tags=["grading-rules"])
logger = get_logger("rules")

_RULES_PROMPTS = Path(__file__).resolve().parent / "prompts" / "rules.yaml"


def _strip_markdown_json_fence(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return t
    m = re.match(r"^```(?:json)?\s*\r?\n?", t, re.IGNORECASE)
    if m:
        t = t[m.end() :]
    t = t.rstrip()
    if t.endswith("```"):
        t = t[:-3].rstrip()
    return t


def _collect_json_dicts_from_text(text: str) -> List[Dict[str, Any]]:
    decoder = JSONDecoder()
    out: List[Dict[str, Any]] = []
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(text, i)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return out


def _parse_rules_extraction_json(response_text: str) -> Dict[str, Any]:
    """从 LLM 返回文本解析 {\"rules\": [...]}；支持 ```json 围栏与嵌套大括号。"""
    text = _strip_markdown_json_fence(response_text)
    for obj in _collect_json_dicts_from_text(text):
        if "rules" in obj:
            return obj
    json_start = text.find("{")
    json_end = text.rfind("}") + 1
    if json_start >= 0 and json_end > json_start:
        return json.loads(text[json_start:json_end])
    raise ValueError("未找到JSON格式的响应")


def _parse_grading_test_json(response_text: str) -> Dict[str, Any]:
    """解析规则测试 LLM 返回的单个 JSON 对象；优先含 score_deduction 的对象。"""
    text = _strip_markdown_json_fence(response_text)
    dicts = _collect_json_dicts_from_text(text)
    for obj in dicts:
        if "score_deduction" in obj:
            return obj
    if dicts:
        return dicts[0]
    json_start = text.find("{")
    json_end = text.rfind("}") + 1
    if json_start >= 0 and json_end > json_start:
        return json.loads(text[json_start:json_end])
    raise ValueError("未找到JSON格式的响应")


def _is_valid_rule_extract_api_key(key: Optional[str]) -> bool:
    if not key or not isinstance(key, str):
        return False
    return not (
        key.strip() == ""
        or key == "sk-your-api-key-here"
        or key == "sk-rule-extract-key-here"
        or key.startswith("sk-placeholder")
        or len(key.strip()) < 10
    )


def _llm_client_for_rule_extract(db: Session) -> LLMClient:
    uid = llm_config_owner_user_id(db)
    llm_config = (
        db.query(UserLLMConfig)
        .filter(UserLLMConfig.user_id == uid, UserLLMConfig.is_active == True)
        .first()
    )
    if llm_config:
        api_key = decrypt_api_key(llm_config.api_key, settings.SECRET_KEY) or llm_config.api_key
        return LLMClient(
            api_key=api_key,
            api_base=llm_config.api_base,
            model=llm_config.model,
            timeout=llm_config.timeout,
            max_retries=llm_config.max_retries,
            request_interval_seconds=getattr(llm_config, "request_interval_seconds", None),
        )
    if settings.LLM_RULE_EXTRACT_API_KEY and _is_valid_rule_extract_api_key(
        settings.LLM_RULE_EXTRACT_API_KEY
    ):
        api_key = settings.LLM_RULE_EXTRACT_API_KEY
        api_base = settings.LLM_RULE_EXTRACT_API_BASE or settings.LLM_API_BASE
        model = settings.LLM_RULE_EXTRACT_MODEL or settings.LLM_MODEL
        timeout = settings.LLM_RULE_EXTRACT_TIMEOUT or settings.LLM_TIMEOUT
        max_retries = settings.LLM_RULE_EXTRACT_MAX_RETRIES or settings.LLM_MAX_RETRIES
    else:
        api_key = settings.LLM_API_KEY
        api_base = settings.LLM_API_BASE
        model = settings.LLM_MODEL
        timeout = settings.LLM_TIMEOUT
        max_retries = settings.LLM_MAX_RETRIES
    timeout = max(int(timeout or 0), 300)
    return LLMClient(
        api_key=api_key,
        api_base=api_base,
        model=model,
        timeout=timeout,
        max_retries=max_retries,
    )


def _llm_client_for_rule_test(db: Session) -> LLMClient:
    uid = llm_config_owner_user_id(db)
    llm_config = (
        db.query(UserLLMConfig)
        .filter(UserLLMConfig.user_id == uid, UserLLMConfig.is_active == True)
        .first()
    )
    if llm_config:
        api_key = decrypt_api_key(llm_config.api_key, settings.SECRET_KEY) or llm_config.api_key
        return LLMClient(
            api_key=api_key,
            api_base=llm_config.api_base,
            model=llm_config.model,
            timeout=llm_config.timeout,
            max_retries=llm_config.max_retries,
            request_interval_seconds=getattr(llm_config, "request_interval_seconds", None),
        )
    return LLMClient(
        api_key=settings.LLM_API_KEY,
        api_base=settings.LLM_API_BASE,
        model=settings.LLM_MODEL,
        timeout=settings.LLM_TIMEOUT,
        max_retries=settings.LLM_MAX_RETRIES,
    )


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
    data = rule_data.dict()
    data["weight"] = 1.0
    new_rule = GradingRule(
        **data,
        created_by=1
    )
    db.add(new_rule)
    db.commit()
    db.refresh(new_rule)
    return new_rule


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
        if not updates:
            return {"message": "优先级更新成功", "updated_count": 0}
        id_to_priority = {u.id: u.priority for u in updates}
        ids = list(id_to_priority.keys())
        rules = db.query(GradingRule).filter(GradingRule.id.in_(ids)).all()
        updated_count = 0
        for rule in rules:
            if rule.id in id_to_priority:
                rule.priority = id_to_priority[rule.id]
                updated_count += 1
        db.commit()
        return {"message": "优先级更新成功", "updated_count": updated_count}
    except Exception as e:
        db.rollback()
        logger.error(f"批量更新优先级失败: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"批量更新优先级失败: {str(e)}"
        )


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
    update_data.pop("weight", None)
    rule.weight = 1.0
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
    from docx import Document
    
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
            safe_filename = f"rule_extract_{uuid.uuid4().hex}{file_ext}"
            temp_file = temp_dir / safe_filename
            
            # 保存临时文件
            with open(temp_file, "wb") as f:
                f.write(content)
        
        if file_ext == '.docx':
            try:
                if temp_file is None:
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail="临时文件处理错误"
                    )
                # 规则提取链路：不做正文裁切/模板裁切，直接读取全文（段落 + 表格）
                doc = Document(str(temp_file))
                parts = []
                for p in doc.paragraphs:
                    t = (p.text or "").strip()
                    if t:
                        parts.append(t)
                for table in doc.tables:
                    for row in table.rows:
                        cells = []
                        for cell in row.cells:
                            ct = (cell.text or "").strip()
                            if ct:
                                cells.append(ct)
                        if cells:
                            parts.append("\t".join(cells))
                file_text = "\n".join(parts).strip()
                if not file_text:
                    raise ValueError("解析后文档内容为空")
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
        
        llm_client = _llm_client_for_rule_extract(db)

        # 构建提示词，让 LLM 提取评分规则：不做截断/预处理，直接传全文
        file_content_preview = file_text
        
        extraction_tpl = get_yaml_str(_RULES_PROMPTS, "extraction_user")
        extraction_prompt = extraction_tpl.replace(
            "__FILE_CONTENT_PREVIEW__", file_content_preview
        )

        # 调用LLM提取规则
        system_message = {
            "role": "system",
            "content": get_yaml_str(_RULES_PROMPTS, "extraction_system"),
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
        
        # 解析JSON响应（支持 ```json 围栏、嵌套括号；避免简单 rfind 截断）
        try:
            extracted_data = _parse_rules_extraction_json(response_text)
        except (json.JSONDecodeError, ValueError):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "LLM返回格式错误，无法解析为合法 JSON。"
                    "请重试；若仍失败，请缩短文档或检查模型是否按提示输出纯 JSON（字符串内勿换行，用 \\n）。"
                    f" 响应片段: {response_text[:500]}"
                ),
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
            raw_max_score = rule.get("max_score", 10.0)
            if raw_max_score is None:
                # 兼容：LLM 可能因“从严/歧义”输出 null；DB 列 max_score 不允许为空，这里兜底为 10.0
                raw_max_score = 10.0
            try:
                max_score = float(raw_max_score)
            except (TypeError, ValueError):
                max_score = 10.0
            formatted_rules.append({
                "name": rule.get('name', '未命名规则'),
                "section_type": rule.get('section_type', ''),
                "max_score": max_score,
                "weight": 1.0,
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
        elif "429" in error_msg or "访问量过大" in error_msg or "rate limit" in error_msg.lower():
            logger.error(f"提取评分规则失败: {error_msg}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="模型服务当前繁忙（429），请稍后再试，或更换模型/错峰使用。",
            )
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
        
        llm_client = _llm_client_for_rule_test(db)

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
        
        prompt = prompt + get_yaml_str(_RULES_PROMPTS, "test_json_suffix")
        
        logger.debug(f"发送给LLM的提示词，长度: {len(prompt)} 字符")
        
        # 调用LLM
        system_msg = {
            "role": "system",
            "content": get_yaml_str(_RULES_PROMPTS, "test_system"),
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
        
        parsed_result = None
        try:
            parsed_result = _parse_grading_test_json(result)
        except (json.JSONDecodeError, ValueError) as e:
            logger.warning(f"JSON解析失败: {str(e)}")
            parsed_result = {
                "raw_response": result,
                "score_deduction": 0,
                "reason": "无法解析LLM返回的JSON格式",
                "suggestion": "请检查LLM返回格式",
                "examples": [],
            }
        
        # 记录解析后的结果（用于调试）
        logger.debug(f"解析后的结果: {json.dumps(parsed_result, ensure_ascii=False, indent=2) if parsed_result else 'None'}")
        
        # 计算得分
        max_score = float(rule.max_score) if rule.max_score is not None else 10.0
        raw_deduction = float(parsed_result.get('score_deduction', 0) or 0) if parsed_result else 0
        score_deduction = clamp_ai_deduction(raw_deduction, max_score)
        calculated_score = max(0, max_score - score_deduction)
        
        logger.info(
            f"规则测试完成 - ID: {rule_id}, 满分: {max_score}, 扣分: {score_deduction}, "
            f"最终得分: {calculated_score}"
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
                "score_deduction": score_deduction,
                "calculated_score": calculated_score,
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
