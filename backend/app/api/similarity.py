"""
Similarity checking API routes
"""
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.submission import Submission, SubmissionVersion
from app.core.similarity.service import SimilarityService
import json
from concurrent.futures import ThreadPoolExecutor
import asyncio

router = APIRouter(prefix="/api/similarity", tags=["similarity"])


@router.post("/submissions/{submission_id}/check")
async def check_submission_similarity(
    submission_id: int,
    check_scope: str = "assignment",  # "assignment", "course", or "all"
    background_tasks: BackgroundTasks = None,
    db: Session = Depends(get_db)
):
    """
    Check similarity of a submission against other submissions
    
    Args:
        submission_id: ID of the submission to check
        check_scope: Scope of checking - "assignment" (same assignment), 
                    "course" (same course), or "all" (all submissions)
    """
    submission = db.query(Submission).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
    if not submission.versions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No submission versions found"
        )
    
    latest_version = submission.versions[-1]
    
    # Run similarity check
    similarity_service = SimilarityService(db)
    result = similarity_service.check_submission_similarity(
        latest_version.id,
        check_scope=check_scope
    )
    
    # Save result to database
    latest_version.similarity_check_json = json.dumps(result, ensure_ascii=False)
    db.commit()
    
    return result


@router.get("/submissions/{submission_id}/result")
async def get_similarity_result(
    submission_id: int,
    db: Session = Depends(get_db)
):
    """Get similarity check result for a submission"""
    submission = db.query(Submission).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
    if not submission.versions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No submission versions found"
        )
    
    latest_version = submission.versions[-1]
    
    if not latest_version.similarity_check_json:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Similarity check result not found. Please run similarity check first."
        )
    
    try:
        result = json.loads(latest_version.similarity_check_json)
        return result
    except json.JSONDecodeError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to parse similarity check result"
        )


@router.post("/submissions/{submission_id}/auto-check")
async def auto_check_similarity(
    submission_id: int,
    check_scope: str = "assignment",
    background_tasks: BackgroundTasks = None,
    db: Session = Depends(get_db)
):
    """
    Automatically check similarity when a submission is created/updated
    This is typically called automatically during submission process
    """
    submission = db.query(Submission).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )

    if not submission.versions:
        return {"message": "No versions to check", "status": "skipped"}

    latest_version = submission.versions[-1]

    # Run similarity check in background if background_tasks is available
    if background_tasks:
        async def run_similarity_check():
            from app.database import SessionLocal
            background_db = SessionLocal()
            try:
                background_submission = background_db.query(Submission).filter(
                    Submission.id == submission_id
                ).first()
                if background_submission and background_submission.versions:
                    background_latest_version = background_submission.versions[-1]
                    similarity_service = SimilarityService(background_db)
                    result = similarity_service.check_submission_similarity(
                        background_latest_version.id,
                        check_scope=check_scope
                    )
                    background_latest_version.similarity_check_json = json.dumps(result, ensure_ascii=False)
                    background_db.commit()
            finally:
                background_db.close()

        background_tasks.add_task(run_similarity_check)
        return {"message": "Similarity check started in background", "status": "started"}
    else:
        # Run synchronously
        similarity_service = SimilarityService(db)
        result = similarity_service.check_submission_similarity(
            latest_version.id,
            check_scope=check_scope
        )
        latest_version.similarity_check_json = json.dumps(result, ensure_ascii=False)
        db.commit()
        return result


@router.get("/submissions/{submission_id}/auto-check/stream")
async def auto_check_similarity_stream(
    submission_id: int,
    check_scope: str = "assignment",
    db: Session = Depends(get_db)
):
    """
    Stream auto similarity check progress for a submission
    """
    from sse_starlette.sse import EventSourceResponse
    import asyncio

    submission = db.query(Submission).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )

    if not submission.versions:
        return EventSourceResponse(
            [{"event": "complete", "data": json.dumps({"message": "No versions to check", "status": "skipped"})}]
        )

    latest_version = submission.versions[-1]

    async def progress_generator():
        """Generate progress events"""
        progress_data = {"progress": 0, "message": "开始自动查重...", "status": "running"}

        def progress_callback(progress: int, message: str):
            nonlocal progress_data
            progress_data["progress"] = progress
            progress_data["message"] = message

        try:
            # Start similarity check in background thread
            def run_similarity_check():
                try:
                    similarity_service = SimilarityService(db)
                    similarity_service.progress_callback = progress_callback
                    result = similarity_service.check_submission_similarity(
                        latest_version.id,
                        check_scope=check_scope
                    )

                    # Save result to database
                    latest_version.similarity_check_json = json.dumps(result, ensure_ascii=False)
                    db.commit()

                    # Send completion event
                    progress_data["progress"] = 100
                    progress_data["message"] = "自动查重完成"
                    progress_data["status"] = "completed"
                    progress_data["result"] = result

                except Exception as e:
                    progress_data["status"] = "error"
                    progress_data["message"] = str(e)
                    logger.error(f"Auto similarity check failed for submission {submission_id}: {e}", exc_info=True)

            # Run in thread pool to avoid blocking
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as executor:
                future = executor.submit(run_similarity_check)

                # Stream progress updates
                while not future.done() or progress_data["progress"] < 100:
                    if progress_data["progress"] > 0:  # Only send if we have updates
                        yield {
                            "event": "progress",
                            "data": json.dumps(progress_data, ensure_ascii=False)
                        }
                    await asyncio.sleep(0.5)  # Check every 500ms

                # Send final result
                if future.exception():
                    progress_data["status"] = "error"
                    progress_data["message"] = str(future.exception())
                else:
                    progress_data["status"] = "completed"

                yield {
                    "event": "complete",
                    "data": json.dumps(progress_data, ensure_ascii=False)
                }

        except Exception as e:
            error_data = {
                "progress": 0,
                "message": str(e),
                "status": "error"
            }
            yield {
                "event": "error",
                "data": json.dumps(error_data, ensure_ascii=False)
            }

    return EventSourceResponse(progress_generator())


@router.post("/batch-results/{batch_result_id}/check")
async def check_batch_result_similarity(
    batch_result_id: int,
    check_scope: str = "course",  # "course", or "all"
    background_tasks: BackgroundTasks = None,
    db: Session = Depends(get_db)
):
    """
    Check similarity of a batch result against other documents

    Args:
        batch_result_id: ID of the batch result to check
        check_scope: Scope of checking - "course" (same course), or "all" (all documents)
    """
    from app.models.grading import BatchGradingResult

    batch_result = db.query(BatchGradingResult).filter(BatchGradingResult.id == batch_result_id).first()
    if not batch_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch result not found"
        )

    if not batch_result.file_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Batch result has no file path"
        )

    # Run similarity check
    similarity_service = SimilarityService(db)
    result = similarity_service.check_batch_result_similarity(
        batch_result_id,
        check_scope=check_scope
    )

    # Save result to database (store in metadata_json or create a new field)
    import json
    metadata = {}
    if batch_result.metadata_json:
        try:
            metadata = json.loads(batch_result.metadata_json)
        except:
            metadata = {}

    metadata['similarity_check'] = result
    metadata['similarity_check_time'] = result.get('checked_at')

    batch_result.metadata_json = json.dumps(metadata, ensure_ascii=False)
    db.commit()

    return result


@router.get("/batch-results/{batch_result_id}/check/stream")
async def check_batch_result_similarity_stream(
    batch_result_id: int,
    check_scope: str = "course",  # "course", or "all"
    db: Session = Depends(get_db)
):
    """
    Stream batch result similarity check progress
    """
    from sse_starlette.sse import EventSourceResponse
    from app.models.grading import BatchGradingResult

    batch_result = db.query(BatchGradingResult).filter(BatchGradingResult.id == batch_result_id).first()
    if not batch_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch result not found"
        )

    if not batch_result.file_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Batch result has no file path"
        )

    async def progress_generator():
        """Generate progress events"""
        progress_data = {"progress": 0, "message": "开始批量结果查重...", "status": "running"}

        def progress_callback(progress: int, message: str):
            nonlocal progress_data
            progress_data["progress"] = progress
            progress_data["message"] = message

        try:
            # Start similarity check in background thread
            def run_similarity_check():
                try:
                    similarity_service = SimilarityService(db)
                    similarity_service.progress_callback = progress_callback
                    result = similarity_service.check_batch_result_similarity(
                        batch_result_id,
                        check_scope=check_scope
                    )

                    # Save result to database
                    metadata = {}
                    if batch_result.metadata_json:
                        try:
                            metadata = json.loads(batch_result.metadata_json)
                        except:
                            metadata = {}

                    metadata['similarity_check'] = result
                    metadata['similarity_check_time'] = result.get('checked_at')
                    batch_result.metadata_json = json.dumps(metadata, ensure_ascii=False)
                    db.commit()

                    # Send completion event
                    progress_data["progress"] = 100
                    progress_data["message"] = "批量结果查重完成"
                    progress_data["status"] = "completed"
                    progress_data["result"] = result

                except Exception as e:
                    progress_data["status"] = "error"
                    progress_data["message"] = str(e)
                    logger.error(f"Batch similarity check failed for batch result {batch_result_id}: {e}", exc_info=True)

            # Run in thread pool to avoid blocking
            with ThreadPoolExecutor() as executor:
                future = executor.submit(run_similarity_check)

                # Stream progress updates
                last_progress = -1
                while not future.done() or progress_data["progress"] < 100:
                    if progress_data["progress"] != last_progress and progress_data["progress"] > 0:
                        yield {
                            "event": "progress",
                            "data": json.dumps(progress_data, ensure_ascii=False)
                        }
                        last_progress = progress_data["progress"]
                    await asyncio.sleep(0.2)  # Check every 200ms

                # Send final result
                if future.exception():
                    progress_data["status"] = "error"
                    progress_data["message"] = str(future.exception())
                else:
                    progress_data["status"] = "completed"

                yield {
                    "event": "complete",
                    "data": json.dumps(progress_data, ensure_ascii=False)
                }

        except Exception as e:
            error_data = {
                "progress": 0,
                "message": str(e),
                "status": "error"
            }
            yield {
                "event": "error",
                "data": json.dumps(error_data, ensure_ascii=False)
            }

    return EventSourceResponse(progress_generator())


@router.get("/batch-results/{batch_result_id}/result")
async def get_batch_result_similarity_result(
    batch_result_id: int,
    db: Session = Depends(get_db)
):
    """Get similarity check result for a batch result"""
    from app.models.grading import BatchGradingResult
    import json

    batch_result = db.query(BatchGradingResult).filter(
        BatchGradingResult.id == batch_result_id
    ).first()

    if not batch_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch result not found"
        )

    # Get result from metadata
    if batch_result.metadata_json:
        try:
            metadata = json.loads(batch_result.metadata_json)
            result = metadata.get('similarity_check')
            if result:
                return result
        except:
            pass

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Similarity check result not found. Please run similarity check first."
    )