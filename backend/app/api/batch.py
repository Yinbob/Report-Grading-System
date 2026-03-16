"""
Batch Processing API routes - Process multiple files at once
"""
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from sqlalchemy.orm import Session
from app.database import get_db
from app.core.file_processor.processor import FileProcessor
from app.core.similarity.service import SimilarityService
from app.models.history_document import HistoryDocument
from app.models.llm_config import UserLLMConfig
from app.core.llm_integration.client import LLMClient
from app.config import settings
from app.utils.api_key_crypto import decrypt_api_key
from app.utils.logger import get_logger
import asyncio
from concurrent.futures import ThreadPoolExecutor
from pydantic import BaseModel
from typing import Dict, Any

router = APIRouter(prefix="/api/batch", tags=["batch"])
logger = get_logger("batch")

# 创建线程池执行器
executor = ThreadPoolExecutor(max_workers=4)


class BatchSimilarityResult(BaseModel):
    """批量查重结果"""
    filename: str
    success: bool
    total_docs_checked: int = 0
    results: List[Dict[str, Any]] = []
    error: str = None


class BatchScoreResult(BaseModel):
    """批量评分结果"""
    filename: str
    success: bool
    score_result: Dict[str, Any] = None
    error: str = None


class BatchSimilarityResponse(BaseModel):
    """批量查重响应"""
    total_files: int
    processed_files: int
    results: List[BatchSimilarityResult]


class BatchScoreResponse(BaseModel):
    """批量评分响应"""
    total_files: int
    processed_files: int
    results: List[BatchScoreResult]


@router.post("/check-similarity", response_model=BatchSimilarityResponse)
async def batch_check_similarity(
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db)
):
    """批量查重：一次性处理多个文件"""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请至少上传一个文件"
        )
    
    # 验证文件
    valid_files = []
    for file in files:
        if not file.filename.endswith((".doc", ".docx")):
            continue
        file_size = 0
        try:
            content = await file.read()
            file_size = len(content)
        except Exception as e:
            logger.warning(f"读取文件失败 {getattr(file, 'filename', '')}: {e}")
            continue
        
        MAX_SIZE = 100 * 1024 * 1024  # 100MB
        if file_size > MAX_SIZE:
            continue
        
        valid_files.append((file, content, file_size))
    
    if not valid_files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="没有有效的文件（只支持.doc和.docx格式，单个文件不超过100MB）"
        )
    
    # 获取所有历史文档
    history_docs = db.query(HistoryDocument).filter(
        HistoryDocument.text_content.isnot(None),
        HistoryDocument.text_content != ""
    ).all()
    
    file_processor = FileProcessor()
    similarity_service = SimilarityService(db)
    
    # 处理每个文件
    async def process_file(file_info):
        file, content, file_size = file_info
        result = BatchSimilarityResult(
            filename=file.filename,
            success=False
        )
        
        try:
            # 解析文档内容
            new_text = await asyncio.get_event_loop().run_in_executor(
                executor, file_processor.parse_file_content, content, file.filename, 5
            )
            
            if not history_docs:
                result.total_docs_checked = 0
                result.success = True
                return result
            
            # 计算与每个历史文档的相似度
            async def process_doc(doc: HistoryDocument):
                try:
                    similarity = similarity_service.calculate_similarity(new_text, doc.text_content or "")
                    similar_segments = similarity_service.find_similar_segments(new_text, doc.text_content or "")
                    return {
                        "doc_id": doc.id,
                        "filename": doc.filename,
                        "similarity": round(similarity * 100, 2),
                        "similar_segments": similar_segments
                    }
                except Exception as e:
                    logger.warning(
                        f"处理文档失败 - 文档ID: {doc.id}",
                        extra={"doc_id": doc.id},
                        exc_info=True
                    )
                    return None
            
            # 并行处理所有历史文档
            doc_results = await asyncio.gather(*[process_doc(doc) for doc in history_docs])
            doc_results = [r for r in doc_results if r is not None]
            
            # 按相似度降序排序
            doc_results.sort(key=lambda x: x["similarity"], reverse=True)
            
            result.results = doc_results
            result.total_docs_checked = len(doc_results)
            result.success = True
            
        except Exception as e:
            result.error = str(e)
            result.success = False
        
        return result
    
    # 并行处理所有文件
    results = await asyncio.gather(*[process_file(file_info) for file_info in valid_files])
    
    return BatchSimilarityResponse(
        total_files=len(valid_files),
        processed_files=len([r for r in results if r.success]),
        results=results
    )


@router.post("/score", response_model=BatchScoreResponse)
async def batch_score(
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db)
):
    """批量评分：一次性处理多个文件"""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请至少上传一个文件"
        )
    
    # 验证文件
    valid_files = []
    for file in files:
        if not file.filename.endswith((".doc", ".docx")):
            continue
        file_size = 0
        try:
            content = await file.read()
            file_size = len(content)
        except Exception as e:
            logger.warning(f"读取文件失败 {getattr(file, 'filename', '')}: {e}")
            continue
        
        MAX_SIZE = 100 * 1024 * 1024  # 100MB
        if file_size > MAX_SIZE:
            continue
        
        valid_files.append((file, content, file_size))
    
    if not valid_files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="没有有效的文件（只支持.doc和.docx格式，单个文件不超过100MB）"
        )
    
    file_processor = FileProcessor()
    
    # 默认评分标准
    default_criteria = """
    指标体系 	 最高分值 	 评分标准 
    专业术语列表 	 10 	 一个1分； 
    发展历史 	 10 	 太简单，扣3-5分；不按年代编写的，扣3分； 
    相关理论、技术及算法介绍 	 30 	 没有图、表、公式，扣10分；太简单的，扣5-10分；没有改进算法的（只有一个传统算法），扣5分； 
    应用案例及分析 	 20 	 2个案例，每个案例得10分；没有分析，每个案例扣5分； 
    相关技术的未来发展趋势及你的评价 	 10 	 没有自己的观点，扣5分； 
    必读经典著作 	 5 	 1篇1分； 
    必读经典论文 	 5 	 1篇1分； 
    参考文献 	 10 	 1篇1分；格式不正确，扣1分；没有引用，扣1分；5年前的大于5篇，扣1分；外文小于等于3篇，扣1分；
    """
    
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
        llm_client = LLMClient()
    
    request_interval = getattr(settings, "LLM_REQUEST_INTERVAL_SECONDS", 2.0)
    
    # 处理每个文件
    async def process_file(file_info):
        file, content, file_size = file_info
        result = BatchScoreResult(
            filename=file.filename,
            success=False
        )
        
        try:
            # 解析文档内容
            text = await asyncio.get_event_loop().run_in_executor(
                executor, file_processor.parse_file_content, content, file.filename, 5
            )
            text_preview = text[:8000]
            prompt = f"""
            请你作为一名专业的论文评分专家，根据以下评分标准对提供的论文进行评分：
            
            评分标准：
            {default_criteria}
            
            论文内容：
            {text_preview}
            
            请按照以下格式输出评分结果：
            1. 总得分：[0-100之间的数字]
            2. 评分理由：详细说明论文的优点和不足之处，每个要点都要有具体的依据，严格按照评分标准的每个指标进行评分
            3. 改进建议：针对论文的不足提出具体的改进建议
            
            请确保评分客观公正，理由充分，建议具体可行，严格按照评分标准进行评分。
            """
            
            # 调用LLM进行评分
            system_message = {
                "role": "system",
                "content": "你是一名专业的文档评分专家，擅长根据给定标准对文档进行客观公正的评分。"
            }
            user_message = {
                "role": "user",
                "content": prompt
            }
            response_content = await llm_client.call_api([system_message, user_message], temperature=0.7)
            
            if not response_content:
                raise Exception("Empty response from LLM")
            
            await asyncio.sleep(request_interval)
            
            # 提取总得分
            import re
            score_match = re.search(r"总得分[：:]\s*(\d+)", response_content)
            score = int(score_match.group(1)) if score_match else 0
            
            result.score_result = {
                "score": score,
                "detailed_reasoning": response_content,
                "success": True
            }
            result.success = True
            
        except Exception as e:
            result.error = str(e)
            result.score_result = {
                "score": 0,
                "detailed_reasoning": f"评分失败: {str(e)}",
                "success": False
            }
            result.success = False
        
        return result
    
    # 串行处理并加请求间隔，避免触发 API 限流
    semaphore = asyncio.Semaphore(1)
    
    async def process_with_semaphore(file_info):
        async with semaphore:
            return await process_file(file_info)
    
    results = await asyncio.gather(*[process_with_semaphore(file_info) for file_info in valid_files])
    
    return BatchScoreResponse(
        total_files=len(valid_files),
        processed_files=len([r for r in results if r.success]),
        results=results
    )

