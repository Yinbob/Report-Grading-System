"""
Quick Check API routes - Similarity checking and scoring without login
"""
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.history_document import HistoryDocument
from app.core.file_processor.processor import FileProcessor
from app.core.similarity.service import SimilarityService
from app.utils.logger import get_logger
import asyncio
from concurrent.futures import ThreadPoolExecutor

router = APIRouter(prefix="/api/quick-check", tags=["quick-check"])
logger = get_logger("quick_check")

# 创建线程池执行器
executor = ThreadPoolExecutor(max_workers=4)


@router.post("/similarity")
async def quick_check_similarity(
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """快速查重：与历史文档库对比"""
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
    if file.filename.endswith(".docx"):
        is_valid, validation_error = file_processor.validate_docx_content(file_content)
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"文件格式验证失败: {validation_error}"
            )

    # 解析文档内容
    try:
        if file.filename.endswith(".docx"):
            new_text = await asyncio.get_event_loop().run_in_executor(
                executor, file_processor.parse_docx_content, file_content, 5
            )
        elif file.filename.endswith(".doc"):
            new_text = await asyncio.get_event_loop().run_in_executor(
                executor, file_processor.parse_doc_content, file_content, 5
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="不支持的文件格式，仅支持.doc和.docx文件"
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
    
    # 获取所有历史文档（限制数量，避免超时）
    MAX_DOCS_TO_CHECK = 100  # 最多检查100个历史文档
    history_docs = db.query(HistoryDocument).filter(
        HistoryDocument.text_content.isnot(None),
        HistoryDocument.text_content != ""
    ).order_by(HistoryDocument.created_at.desc()).limit(MAX_DOCS_TO_CHECK).all()
    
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
        
        # 解析所有文件内容
        file_texts = {}
        for idx, file in enumerate(files):
            if not file or not file.filename:
                logger.debug(f"跳过第 {idx+1} 个文件（无文件名）")
                continue
                
            if not file.filename.endswith((".doc", ".docx")):
                logger.debug(f"跳过文件 {file.filename}（不是Word文档）")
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
                    continue
                
                if file_size == 0:
                    logger.warning(f"文件 {file.filename} 为空，跳过")
                    continue
                
                # 解析文档内容
                try:
                    if file.filename.endswith(".docx"):
                        # 添加文件内容预验证
                        is_valid, validation_error = file_processor.validate_docx_content(file_content)
                        if not is_valid:
                            logger.warning(f"文件 {file.filename} 验证失败: {validation_error}，跳过")
                            continue

                        text = await asyncio.get_event_loop().run_in_executor(
                            executor, file_processor.parse_docx_content, file_content, 5
                        )
                    elif file.filename.endswith(".doc"):
                        text = await asyncio.get_event_loop().run_in_executor(
                            executor, file_processor.parse_doc_content, file_content, 5
                        )
                    else:
                        continue  # Skip unsupported file formats

                    if text and text.strip():
                        file_texts[file.filename] = text
                        logger.debug(f"文件 {file.filename} 解析成功，文本长度: {len(text)}")
                    else:
                        logger.warning(f"文件 {file.filename} 解析后内容为空，跳过")
                except ValueError as parse_error:
                    # 对于已知的文件格式问题，给出更友好的错误信息
                    error_msg = str(parse_error)
                    if "损坏" in error_msg or "验证失败" in error_msg or "NULL" in error_msg:
                        logger.warning(f"文件 {file.filename} 格式异常: {error_msg}，跳过")
                    else:
                        logger.error(
                            f"解析文件内容失败: {file.filename} - {error_msg}",
                            extra={"filename": file.filename}
                        )
                    continue
                except Exception as parse_error:
                    logger.error(
                        f"解析文件内容失败: {file.filename}",
                        extra={"filename": file.filename},
                        exc_info=True
                    )
                    continue
                    
            except Exception as e:
                logger.error(
                    f"处理文件失败: {file.filename}",
                    extra={"filename": file.filename},
                    exc_info=True
                )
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
                        extra={"filename1": filename, "filename2": other_filename},
                        exc_info=True
                    )
                    continue
        
        # 格式化结果并排序
        formatted_results = {}
        for filename, results in all_results.items():
            # 按相似度降序排序
            results.sort(key=lambda x: x["similarity"], reverse=True)
            
            formatted_results[filename] = {
                "original_file": filename,
                "total_docs_checked": len(results),
                "results": results
            }
        
        all_results = formatted_results
        
        logger.info(f"批量查重完成，处理了 {len(all_results)} 个文件")
        return all_results
        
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
    if file.filename.endswith(".docx"):
        is_valid, validation_error = file_processor.validate_docx_content(file_content)
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"文件格式验证失败: {validation_error}"
            )

    # 解析文档内容
    try:
        if file.filename.endswith(".docx"):
            text = await asyncio.get_event_loop().run_in_executor(
                executor, file_processor.parse_docx_content, file_content, 5
            )
        elif file.filename.endswith(".doc"):
            text = await asyncio.get_event_loop().run_in_executor(
                executor, file_processor.parse_doc_content, file_content, 5
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="不支持的文件格式，仅支持.doc和.docx文件"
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
    
    # 使用LLM客户端进行评分（使用默认配置）
    from app.core.llm_integration.client import LLMClient
    llm_client = LLMClient()
    
    prompt = f"""
    请你作为一名专业的论文评分专家，根据以下评分标准对提供的论文进行评分：
    
    评分标准：
    {default_criteria}
    
    论文内容：
    {text[:8000]}  # 限制长度，避免超过token限制
    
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
        content = await llm_client._call_api([system_message, user_message], temperature=0.7)
        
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
        # 如果LLM调用失败，返回模拟评分
        logger.warning(f"LLM评分失败，使用模拟评分: {str(e)}", exc_info=True)
        return {
            "original_file": file.filename,
            "score_result": {
                "score": 75,
                "detailed_reasoning": "评分功能暂时不可用，请联系管理员配置LLM API。",
                "success": False
            }
        }

