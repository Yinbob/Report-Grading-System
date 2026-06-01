"""
LLM Configuration API routes
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from pydantic import ValidationError
from app.database import get_db
from app.models.llm_config import UserLLMConfig
from app.schemas.llm_config import (
    LLMConfigCreate, LLMConfigUpdate, LLMConfigResponse,
    LLMConfigTestRequest, LLMConfigTestResponse, LLMConfigListResponse
)
from typing import List, Optional
from app.core.llm_integration.client import LLMClient
from app.config import settings
from app.utils.api_key_crypto import encrypt_api_key, decrypt_api_key
from app.utils.llm_config_owner import llm_config_owner_user_id
from datetime import datetime, timezone

router = APIRouter(prefix="/api/llm-config", tags=["llm-config"])


def _mask_api_key(api_key: Optional[str]) -> Optional[str]:
    if not api_key or len(api_key) <= 4:
        return None
    return "••••" + api_key[-4:]


@router.get("", response_model=LLMConfigListResponse)
async def get_llm_configs(
    db: Session = Depends(get_db)
):
    """Get all LLM configurations for current user"""
    uid = llm_config_owner_user_id(db)
    configs = db.query(UserLLMConfig).filter(UserLLMConfig.user_id == uid).all()

    response_configs = []
    for config in configs:
        raw_key = decrypt_api_key(config.api_key, settings.SECRET_KEY) if config.api_key else None
        masked = _mask_api_key(raw_key) if raw_key else None
        try:
            response_data = LLMConfigResponse.model_validate(config)
            response_data.api_key = masked
        except (ValidationError, AttributeError, TypeError):
            response_data = LLMConfigResponse.model_construct(
                id=config.id,
                user_id=config.user_id,
                config_name=config.config_name or "默认配置",
                api_key=masked,
                api_base=config.api_base or "https://api.deepseek.com",
                model=config.model or "deepseek-chat",
                timeout=config.timeout if config.timeout is not None else 60,
                max_retries=config.max_retries if config.max_retries is not None else 3,
                provider_name=config.provider_name or "DeepSeek",
                is_active=bool(config.is_active) if config.is_active is not None else True,
                last_tested_at=config.last_tested_at,
                last_test_result=config.last_test_result,
                created_at=config.created_at or datetime.now(timezone.utc),
                updated_at=config.updated_at,
            )
        response_configs.append(response_data)

    return LLMConfigListResponse(configs=response_configs)


@router.get("/active/current", response_model=LLMConfigResponse)
async def get_active_llm_config(
    db: Session = Depends(get_db)
):
    """Get current user's active LLM configuration"""
    uid = llm_config_owner_user_id(db)
    config = db.query(UserLLMConfig).filter(
        UserLLMConfig.user_id == uid,
        UserLLMConfig.is_active == True,
    ).first()
    
    if not config:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active LLM configuration found. Please create and activate one first."
        )
    raw_key = decrypt_api_key(config.api_key, settings.SECRET_KEY) if config.api_key else None
    try:
        response_data = LLMConfigResponse.model_validate(config)
    except AttributeError:
        response_data = LLMConfigResponse.from_orm(config)
    response_data.api_key = _mask_api_key(raw_key) if raw_key else None
    return response_data


@router.get("/{config_id}", response_model=LLMConfigResponse)
async def get_llm_config(
    config_id: int,
    db: Session = Depends(get_db)
):
    """Get a specific LLM configuration by ID"""
    uid = llm_config_owner_user_id(db)
    config = db.query(UserLLMConfig).filter(
        UserLLMConfig.id == config_id,
        UserLLMConfig.user_id == uid,
    ).first()

    if not config:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="LLM configuration not found"
        )
    raw_key = decrypt_api_key(config.api_key, settings.SECRET_KEY) if config.api_key else None
    try:
        response_data = LLMConfigResponse.model_validate(config)
    except AttributeError:
        response_data = LLMConfigResponse.from_orm(config)
    response_data.api_key = _mask_api_key(raw_key) if raw_key else None
    return response_data


@router.post("", response_model=LLMConfigResponse)
async def create_llm_config(
    config_data: LLMConfigCreate,
    db: Session = Depends(get_db)
):
    """Create LLM configuration for current user"""
    uid = llm_config_owner_user_id(db)
    # Check if config name already exists for this user
    existing = db.query(UserLLMConfig).filter(
        UserLLMConfig.user_id == uid,
        UserLLMConfig.config_name == config_data.config_name,
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"配置名称 '{config_data.config_name}' 已存在。请使用不同的名称。"
        )
    
    # If this config is set to active, deactivate all other configs for this user
    if config_data.is_active if hasattr(config_data, 'is_active') else True:
        db.query(UserLLMConfig).filter(
            UserLLMConfig.user_id == uid,
            UserLLMConfig.is_active == True,
        ).update({"is_active": False})
    
    # Create new config
    config = UserLLMConfig(
        user_id=uid,
        config_name=config_data.config_name,
        api_key=encrypt_api_key(config_data.api_key, settings.SECRET_KEY),
        api_base=config_data.api_base,
        model=config_data.model,
        timeout=config_data.timeout,
        max_retries=config_data.max_retries,
        provider_name=config_data.provider_name,
        is_active=config_data.is_active if hasattr(config_data, 'is_active') else True
    )
    
    db.add(config)
    db.commit()
    db.refresh(config)
    raw_key = decrypt_api_key(config.api_key, settings.SECRET_KEY) if config.api_key else None
    try:
        response_data = LLMConfigResponse.model_validate(config)
    except AttributeError:
        response_data = LLMConfigResponse.from_orm(config)
    response_data.api_key = _mask_api_key(raw_key) if raw_key else None
    return response_data


@router.put("/{config_id}", response_model=LLMConfigResponse)
async def update_llm_config(
    config_id: int,
    config_update: LLMConfigUpdate,
    db: Session = Depends(get_db)
):
    """Update a specific LLM configuration"""
    uid = llm_config_owner_user_id(db)
    config = db.query(UserLLMConfig).filter(
        UserLLMConfig.id == config_id,
        UserLLMConfig.user_id == uid,
    ).first()

    if not config:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="LLM configuration not found"
        )
    
    # If updating config name, check for duplicates
    if config_update.config_name is not None and config_update.config_name != config.config_name:
        existing = db.query(UserLLMConfig).filter(
            UserLLMConfig.user_id == uid,
            UserLLMConfig.config_name == config_update.config_name,
            UserLLMConfig.id != config_id,
        ).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"配置名称 '{config_update.config_name}' 已存在"
            )
    
    # If setting this config to active, deactivate all other configs
    if config_update.is_active is True:
        db.query(UserLLMConfig).filter(
            UserLLMConfig.user_id == uid,
            UserLLMConfig.id != config_id,
            UserLLMConfig.is_active == True,
        ).update({"is_active": False})
    
    # Update fields
    if config_update.config_name is not None:
        config.config_name = config_update.config_name
    if config_update.api_key is not None:
        config.api_key = encrypt_api_key(config_update.api_key, settings.SECRET_KEY)
    if config_update.api_base is not None:
        config.api_base = config_update.api_base
    if config_update.model is not None:
        config.model = config_update.model
    if config_update.timeout is not None:
        config.timeout = config_update.timeout
    if config_update.max_retries is not None:
        config.max_retries = config_update.max_retries
    if config_update.provider_name is not None:
        config.provider_name = config_update.provider_name
    if config_update.is_active is not None:
        config.is_active = config_update.is_active
    
    db.commit()
    db.refresh(config)
    raw_key = decrypt_api_key(config.api_key, settings.SECRET_KEY) if config.api_key else None
    try:
        response_data = LLMConfigResponse.model_validate(config)
    except AttributeError:
        response_data = LLMConfigResponse.from_orm(config)
    response_data.api_key = _mask_api_key(raw_key) if raw_key else None
    return response_data


@router.post("/test", response_model=LLMConfigTestResponse)
async def test_llm_config(
    test_data: LLMConfigTestRequest
):
    """Test LLM configuration without saving"""
    try:
        # Create temporary client with test configuration
        test_client = LLMClient(
            api_key=test_data.api_key,
            api_base=test_data.api_base,
            model=test_data.model,
            timeout=test_data.timeout or 60,
            max_retries=test_data.max_retries or 3
        )
        
        # Test with a simple prompt
        test_messages = [
            {
                "role": "system",
                "content": "You are a helpful assistant."
            },
            {
                "role": "user",
                "content": "Say 'test' if you can read this."
            }
        ]
        
        response = await test_client.call_api(test_messages, temperature=0.1)
        
        if response:
            return LLMConfigTestResponse(
                success=True,
                message="连接成功！API 配置正确。",
                model_info={"model": test_data.model, "response_preview": response[:100]}
            )
        else:
            return LLMConfigTestResponse(
                success=False,
                message="连接失败：未收到有效响应"
            )
            
    except Exception as e:
        error_msg = str(e)
        # Provide more user-friendly error messages
        if "401" in error_msg or "Unauthorized" in error_msg:
            error_msg = "API Key 无效，请检查您的密钥是否正确"
        elif "404" in error_msg or "Not Found" in error_msg:
            error_msg = "API 端点或模型名称不正确，请检查配置"
        elif "timeout" in error_msg.lower():
            error_msg = "连接超时，请检查网络或增加超时时间"
        elif "LLM API Key 未配置" in error_msg:
            error_msg = "API Key 不能为空"
        
        return LLMConfigTestResponse(
            success=False,
            message=f"连接失败：{error_msg}"
        )


@router.delete("/{config_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_llm_config(
    config_id: int,
    db: Session = Depends(get_db)
):
    """Delete a specific LLM configuration"""
    uid = llm_config_owner_user_id(db)
    config = db.query(UserLLMConfig).filter(
        UserLLMConfig.id == config_id,
        UserLLMConfig.user_id == uid,
    ).first()
    
    if not config:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="LLM configuration not found"
        )
    
    db.delete(config)
    db.commit()
    
    return None


@router.post("/{config_id}/activate", response_model=LLMConfigResponse)
async def activate_llm_config(
    config_id: int,
    db: Session = Depends(get_db)
):
    """Activate a specific LLM configuration (deactivates all others)"""
    uid = llm_config_owner_user_id(db)
    config = db.query(UserLLMConfig).filter(
        UserLLMConfig.id == config_id,
        UserLLMConfig.user_id == uid,
    ).first()

    if not config:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="LLM configuration not found"
        )
    
    # Deactivate all other configs for this user
    db.query(UserLLMConfig).filter(
        UserLLMConfig.user_id == uid,
        UserLLMConfig.id != config_id,
    ).update({"is_active": False})
    
    # Activate this config
    config.is_active = True
    db.commit()
    db.refresh(config)
    raw_key = decrypt_api_key(config.api_key, settings.SECRET_KEY) if config.api_key else None
    try:
        response_data = LLMConfigResponse.model_validate(config)
    except AttributeError:
        response_data = LLMConfigResponse.from_orm(config)
    response_data.api_key = _mask_api_key(raw_key) if raw_key else None
    return response_data

