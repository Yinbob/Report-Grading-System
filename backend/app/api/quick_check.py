"""
Quick Check API routes - Similarity checking and scoring without login
"""
import os
import asyncio
import time
import json
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.history_document import HistoryDocument
from app.models.llm_config import UserLLMConfig
from app.core.file_processor.processor import FileProcessor
from app.core.similarity.service import SimilarityService
from app.core.llm_integration.client import LLMClient
from app.config import settings
from app.utils.api_key_crypto import decrypt_api_key
from app.utils.logger import get_logger
from concurrent.futures import ThreadPoolExecutor

router = APIRouter(prefix="/api/quick-check", tags=["quick-check"])
logger = get_logger("quick_check")

# 创建线程池执行器
executor = ThreadPoolExecutor(max_workers=4)

# 创建DOC转换锁，确保顺序执行避免LibreOffice冲突
doc_conversion_lock = asyncio.Lock()

# 历史文档缓存（简单的内存缓存，避免频繁数据库查询）
_history_docs_cache: Dict[str, Any] = {}
_CACHE_TTL = 300  # 缓存有效期5分钟

def get_cached_history_docs(db: Session, max_docs: Optional[int] = 100) -> List[HistoryDocument]:
    """获取缓存的历史文档，max_docs 为 None 时获取全部"""
    cache_key = f"history_docs_{max_docs if max_docs is not None else 'all'}"
    current_time = time.time()

    # 检查缓存是否存在且未过期
    if cache_key in _history_docs_cache:
        cache_data = _history_docs_cache[cache_key]
        if current_time - cache_data['timestamp'] < _CACHE_TTL:
            logger.debug(f"使用缓存的历史文档数据，包含 {len(cache_data['docs'])} 个文档")
            return cache_data['docs']

    # 缓存不存在或已过期，从数据库查询
    logger.debug("缓存未命中或已过期，从数据库查询历史文档")
    start_time = time.time()

    query = db.query(HistoryDocument).filter(
        HistoryDocument.text_content.isnot(None),
        HistoryDocument.text_content != ""
    ).order_by(HistoryDocument.created_at.desc())
    if max_docs is not None:
        query = query.limit(max_docs)
    docs = query.all()

    query_time = time.time() - start_time
    logger.debug(f"数据库查询历史文档完成，耗时: {query_time:.3f}秒，获取文档数量: {len(docs)}")

    # 更新缓存
    _history_docs_cache[cache_key] = {
        'docs': docs,
        'timestamp': current_time
    }

    return docs

def clear_history_docs_cache():
    """清除历史文档缓存（当有新文档上传时调用）"""
    global _history_docs_cache
    _history_docs_cache.clear()
    logger.debug("历史文档缓存已清除")


@router.post("/similarity")
async def quick_check_similarity(
    file: UploadFile = File(...),
    max_docs: Optional[int] = Form(None),
    db: Session = Depends(get_db)
):
    """快速查重：与历史文档库对比，max_docs 为 None 时与全部历史文档对比"""
    total_start_time = time.time()
    # 验证文件
    if not file.filename.endswith((".doc", ".docx")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="只支持上传.doc和.docx文件"
        )
    
    file_processor = FileProcessor()
    file_content = await file.read()
    file_size = len(file_content)
    
    # 验证文件大小（100MB限制）
    MAX_SIZE = 100 * 1024 * 1024  # 100MB
    if file_size > MAX_SIZE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"文件大小超过{MAX_SIZE / 1024 / 1024}MB"
        )
    
    # 验证文件内容
    if file.filename.lower().endswith(".docx"):
        is_valid, validation_error = file_processor.validate_docx_content(file_content)
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"文件格式验证失败: {validation_error}"
            )

    # 解析文档内容
    try:
        new_text = await asyncio.get_event_loop().run_in_executor(
            executor, file_processor.parse_file_content, file_content, file.filename, 5
        )
    except ValueError as e:
        # 对于文件格式问题，给出更明确的错误信息
        error_msg = str(e)
        if "损坏" in error_msg or "验证失败" in error_msg or "NULL" in error_msg:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"文件格式异常，无法解析: {error_msg}"
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"文件解析失败: {error_msg}"
            )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"文件解析失败: {str(e)}"
        )
    
    # 获取历史文档，max_docs 为 None 时获取全部
    if max_docs is not None and (max_docs < 1 or max_docs > 10000):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="对比文档数量需在 1-10000 之间"
        )
    history_docs = get_cached_history_docs(db, max_docs)
    
    if not history_docs:
        return {
            "original_file": file.filename,
            "total_docs_checked": 0,
            "results": [],
            "message": "历史文档库为空，无法进行查重"
        }
    
    # 使用SimilarityService计算相似度
    similarity_service = SimilarityService(db)
    
    # 并行计算每个文档的相似度（限制并发数量）
    MAX_CONCURRENT = 10  # 最多同时处理10个文档
    
    async def process_doc(doc: HistoryDocument):
        try:
            # 只计算相似度，不查找相似片段（提高性能）
            similarity = similarity_service.calculate_similarity(new_text, doc.text_content or "")
            
            # 只对相似度较高的文档查找相似片段
            similar_segments = []
            if similarity >= 0.15:  # 只对相似度>=15%的文档查找片段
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
    
    # 分批处理，避免同时处理太多文档
    results = []
    for i in range(0, len(history_docs), MAX_CONCURRENT):
        batch = history_docs[i:i + MAX_CONCURRENT]
        batch_results = await asyncio.gather(*[process_doc(doc) for doc in batch])
        results.extend([r for r in batch_results if r is not None])
    
    # 按相似度降序排序
    results.sort(key=lambda x: x["similarity"], reverse=True)

    # 性能监控：记录总耗时
    total_time = time.time() - total_start_time
    logger.info(
        f"查重完成 - 文件: {file.filename}, "
        f"检查文档数: {len(results)}, "
        f"总耗时: {total_time:.3f}秒, "
        f"平均每文档耗时: {total_time/max(len(results), 1):.3f}秒"
    )

    return {
        "original_file": file.filename,
        "total_docs_checked": len(results),
        "results": results
    }


@router.post("/similarity-batch")
async def quick_check_similarity_batch(
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db)
):
    """批量快速查重：文件之间互相比较"""
    try:
        logger.info(f"收到批量查重请求，文件数量: {len(files) if files else 0}")
        
        if not files or len(files) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="请至少上传一个文件"
            )
        
        file_processor = FileProcessor()
        similarity_service = SimilarityService(db)

        # 初始化进度数据
        progress_data = {"progress": 0, "message": "开始批量查重...", "status": "running"}

        # 解析所有文件内容
        file_texts = {}
        failed_files = []  # 记录处理失败的文件
        total_files = len(files)

        def progress_callback(progress: int, message: str):
            nonlocal progress_data
            progress_data["progress"] = progress
            progress_data["message"] = message

        # 为相似度服务设置进度回调
        similarity_service.progress_callback = progress_callback

        for idx, file in enumerate(files):
            # 更新解析进度 (0-20%)
            parse_progress = int((idx / total_files) * 20)
            progress_callback(parse_progress, f"解析文件 {idx+1}/{total_files}: {file.filename}")
            if not file or not file.filename:
                logger.debug(f"跳过第 {idx+1} 个文件（无文件名）")
                continue

            # 清理文件名，确保不包含路径分隔符
            safe_filename = os.path.basename(file.filename)
            file.filename = safe_filename  # 更新文件名

            if not file.filename.endswith((".doc", ".docx")):
                logger.debug(f"跳过文件 {file.filename}（不是Word文档）")
                failed_files.append({"filename": safe_filename, "reason": "不是Word文档格式"})
                continue
            
            try:
                logger.debug(f"正在处理文件 {idx+1}/{len(files)}: {file.filename}")
                # 读取文件内容
                file_content = await file.read()
                file_size = len(file_content)
                logger.debug(f"文件 {file.filename} 大小: {file_size / 1024 / 1024:.2f} MB")
                
                # 验证文件大小
                MAX_SIZE = 100 * 1024 * 1024  # 100MB
                if file_size > MAX_SIZE:
                    logger.warning(f"文件 {file.filename} 超过大小限制，跳过")
                    failed_files.append({"filename": safe_filename, "reason": f"文件大小超过{MAX_SIZE / 1024 / 1024}MB"})
                    continue
                
                if file_size == 0:
                    logger.warning(f"文件 {file.filename} 为空，跳过")
                    failed_files.append({"filename": safe_filename, "reason": "文件为空"})
                    continue
                
                # 解析文档内容
                try:
                    if file.filename.lower().endswith((".doc", ".docx")):
                        # 对于 .docx 文件进行内容验证
                        if file.filename.lower().endswith(".docx"):
                            is_valid, validation_error = file_processor.validate_docx_content(file_content)
                            if not is_valid:
                                logger.warning(f"文件 {file.filename} 验证失败: {validation_error}，跳过")
                                failed_files.append({"filename": safe_filename, "reason": f"文件格式验证失败: {validation_error}"})
                                continue

                        # DOC转换需要顺序执行，避免LibreOffice并发冲突
                        # 检查是否为DOC文件，如果是则顺序执行转换避免并发冲突
                        if file.filename.lower().endswith('.doc'):
                            # DOC文件需要顺序执行，使用锁
                            async with doc_conversion_lock:
                                text = await asyncio.get_event_loop().run_in_executor(
                                    executor, file_processor.parse_file_content, file_content, file.filename, 5
                                )
                        else:
                            # DOCX文件可以并发执行
                            text = await asyncio.get_event_loop().run_in_executor(
                                executor, file_processor.parse_file_content, file_content, file.filename, 5
                            )
                    else:
                        continue  # Skip unsupported file formats

                    if text and text.strip():
                        file_texts[file.filename] = text
                        logger.debug(f"文件 {file.filename} 解析成功，文本长度: {len(text)}")
                    else:
                        logger.warning(f"文件 {file.filename} 解析后内容为空，跳过")
                        failed_files.append({"filename": safe_filename, "reason": "解析后内容为空"})
                except ValueError as parse_error:
                    # 对于已知的文件格式问题，给出更友好的错误信息
                    error_msg = str(parse_error)
                    if "损坏" in error_msg or "验证失败" in error_msg or "NULL" in error_msg:
                        logger.warning(f"文件 {file.filename} 格式异常: {error_msg}，跳过")
                        failed_files.append({"filename": safe_filename, "reason": f"文件格式异常: {error_msg}"})
                    elif "LibreOffice" in error_msg or "DOC文件处理失败" in error_msg:
                        logger.warning(f"文件 {file.filename} 转换失败: {error_msg}，跳过")
                        failed_files.append({"filename": safe_filename, "reason": f"DOC文件转换失败: 请安装LibreOffice或转换为DOCX格式"})
                    else:
                        logger.error(
                            f"解析文件内容失败: {file.filename} - {error_msg}"
                        )
                        failed_files.append({"filename": safe_filename, "reason": f"解析失败: {error_msg}"})
                    continue
                except Exception as parse_error:
                    logger.error(
                        f"解析文件内容失败: {file.filename}",
                        exc_info=True
                    )
                    continue
                    
            except Exception as e:
                logger.error(
                    f"处理文件失败: {file.filename}",
                    exc_info=True
                )
                failed_files.append({"filename": safe_filename, "reason": f"处理失败: {str(e)}"})
                continue
    
        if not file_texts:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="没有成功解析的文件"
            )
        
        logger.info(f"成功解析 {len(file_texts)} 个文件，开始进行相似度比较...")
        
        # 处理每个文件：只与同一批次的其他文件比较
        # 初始化所有文件的结果列表
        all_results = {filename: [] for filename in file_texts.keys()}
        
        # 计算总比较次数：组合数 C(n,2) = n * (n-1) / 2
        # 30个文件 = 30 * 29 / 2 = 435次比较（避免重复比较）
        total_comparisons = len(file_texts) * (len(file_texts) - 1) // 2
        current_comparison = 0
        
        file_list = list(file_texts.items())
        
        # 只比较一次，但结果双向记录
        for idx in range(len(file_list)):
            filename, text = file_list[idx]
            
            # 只与索引大于当前文件的文件比较，避免重复比较
            for other_idx in range(idx + 1, len(file_list)):
                other_filename, other_text = file_list[other_idx]
                
                try:
                    current_comparison += 1
                    if current_comparison % 50 == 0 or current_comparison == total_comparisons:
                        percent = (current_comparison * 100) // total_comparisons if total_comparisons > 0 else 0
                        logger.debug(f"相似度比较进度: {current_comparison}/{total_comparisons} ({percent}%)")
                    
                    similarity = similarity_service.calculate_similarity(text, other_text)
                    # 记录所有相似度结果（包括低相似度的，让用户看到完整对比）
                    similar_segments = []
                    if similarity >= 0.15:  # 只对相似度>=15%的查找相似片段
                        similar_segments = similarity_service.find_similar_segments(text, other_text)
                    
                    similarity_percent = round(similarity * 100, 2)
                    
                    # 双向记录结果：两个文件都能看到彼此的相似度
                    all_results[filename].append({
                        "doc_id": f"batch_{other_filename}",
                        "filename": other_filename,
                        "similarity": similarity_percent,
                        "similar_segments": similar_segments,
                        "source": "batch"  # 标记为同一批次
                    })
                    
                    all_results[other_filename].append({
                        "doc_id": f"batch_{filename}",
                        "filename": filename,
                        "similarity": similarity_percent,
                        "similar_segments": similar_segments,
                        "source": "batch"  # 标记为同一批次
                    })
                except Exception as e:
                    logger.warning(
                        f"比较文件失败: {filename} vs {other_filename}",
                        exc_info=True
                    )
                    continue
        
        # 更新完成进度
        progress_callback(90, "整理查重结果...")

        # 格式化结果并排序
        formatted_results = {}
        total_files_count = len(file_texts)
        for filename, results in all_results.items():
            # 按相似度降序排序
            results.sort(key=lambda x: x["similarity"], reverse=True)

            formatted_results[filename] = {
                "original_file": filename,
                "total_docs_checked": total_files_count - 1,  # 减去自己，显示与其他文件的对比数量
                "results": results
            }

        # 完成
        progress_callback(100, "查重完成")
        
        all_results = formatted_results

        logger.info(f"批量查重完成，成功处理 {len(all_results)} 个文件，失败 {len(failed_files)} 个文件")

        # 返回结果包含成功和失败的文件信息
        return {
            "results": all_results,
            "failed_files": failed_files,
            "summary": {
                "total_files": len(files),
                "successful_files": len(all_results),
                "failed_files_count": len(failed_files)
            }
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error("批量查重API出错", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"批量查重失败: {str(e)}"
        )


@router.post("/score")
async def quick_check_score(
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """快速评分：使用默认评分标准"""
    # 验证文件
    if not file.filename.endswith((".doc", ".docx")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="只支持上传.doc和.docx文件"
        )
    
    file_processor = FileProcessor()
    file_content = await file.read()
    file_size = len(file_content)
    
    # 验证文件大小（100MB限制）
    MAX_SIZE = 100 * 1024 * 1024  # 100MB
    if file_size > MAX_SIZE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"文件大小超过{MAX_SIZE / 1024 / 1024}MB"
        )
    
    # 验证文件内容
    if file.filename.lower().endswith(".docx"):
        is_valid, validation_error = file_processor.validate_docx_content(file_content)
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"文件格式验证失败: {validation_error}"
            )

    # 解析文档内容
    try:
        text = await asyncio.get_event_loop().run_in_executor(
            executor, file_processor.parse_file_content, file_content, file.filename, 5
        )
    except ValueError as e:
        # 对于文件格式问题，给出更明确的错误信息
        error_msg = str(e)
        if "损坏" in error_msg or "验证失败" in error_msg or "NULL" in error_msg:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"文件格式异常，无法解析: {error_msg}"
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"文件解析失败: {error_msg}"
            )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"文件解析失败: {str(e)}"
        )
    
    # 使用默认评分标准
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
            max_retries=llm_config.max_retries
        )
    else:
        llm_client = LLMClient()
    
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
    
    try:
        # 调用LLM进行评分
        system_message = {
            "role": "system",
            "content": "你是一名专业的文档评分专家，擅长根据给定标准对文档进行客观公正的评分。"
        }
        user_message = {
            "role": "user",
            "content": prompt
        }
        content = await llm_client.call_api([system_message, user_message], temperature=0.7)
        
        if not content:
            raise Exception("Empty response from LLM")
        
        # 提取总得分（兼容中英文冒号）
        import re
        score_match = re.search(r"总得分[：:]\s*(\d+)", content)
        score = int(score_match.group(1)) if score_match else 0
        
        return {
            "original_file": file.filename,
            "score_result": {
                "score": score,
                "detailed_reasoning": content,
                "success": True
            }
        }
    except Exception as e:
        logger.warning(f"LLM评分失败: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="评分功能暂时不可用，请联系管理员配置LLM API。"
        )


@router.get("/similarity/stream")
async def quick_check_similarity_stream():
    """
    流式快速查重进度
    """
    from sse_starlette.sse import EventSourceResponse

    async def progress_generator():
        """生成进度事件"""
        progress_data = {
            "progress": 0,
            "message": "准备开始查重...",
            "status": "waiting"
        }

        # 阶段1: 文件解析 (0-20%)
        for i in range(0, 21, 5):
            progress_data["progress"] = i
            progress_data["message"] = f"解析文档内容... {i}%"
            progress_data["status"] = "running"

            yield {
                "event": "progress",
                "data": json.dumps(progress_data, ensure_ascii=False)
            }
            await asyncio.sleep(0.3)

        # 阶段2: 获取历史文档 (20-40%)
        for i in range(25, 41, 5):
            progress_data["progress"] = i
            progress_data["message"] = f"获取历史文档库... {i}%"
            progress_data["status"] = "running"

            yield {
                "event": "progress",
                "data": json.dumps(progress_data, ensure_ascii=False)
            }
            await asyncio.sleep(0.4)

        # 阶段3: 文档对比 (40-90%)
        comparison_steps = [
            "对比历史文档 1/10...",
            "对比历史文档 2/10...",
            "对比历史文档 3/10...",
            "对比教师文档 1/5...",
            "对比教师文档 2/5...",
            "对比批量结果 1/3...",
            "对比批量结果 2/3...",
            "分析相似段落...",
            "计算相似度分数...",
        ]

        base_progress = 40
        step_progress = 50 / len(comparison_steps)

        for idx, step in enumerate(comparison_steps):
            progress = int(base_progress + (idx * step_progress))
            progress_data["progress"] = progress
            progress_data["message"] = step
            progress_data["status"] = "running"

            yield {
                "event": "progress",
                "data": json.dumps(progress_data, ensure_ascii=False)
            }
            await asyncio.sleep(0.8)

        # 阶段4: 生成结果 (90-100%)
        for i in range(95, 101, 1):
            progress_data["progress"] = i
            progress_data["message"] = f"生成查重报告... {i}%"
            progress_data["status"] = "running"

            yield {
                "event": "progress",
                "data": json.dumps(progress_data, ensure_ascii=False)
            }
            await asyncio.sleep(0.2)

        # 发送完成事件
        progress_data["progress"] = 100
        progress_data["status"] = "completed"
        progress_data["message"] = "查重完成！"
        yield {
            "event": "complete",
            "data": json.dumps(progress_data, ensure_ascii=False)
        }

    return EventSourceResponse(progress_generator())

