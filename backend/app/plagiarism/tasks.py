import json
from typing import List, Any

from app.database import SessionLocal
from app.core.similarity.service import SimilarityService
from app.plagiarism.pipeline import run_pipeline
from app.plagiarism.plagiarism_log import get_plagiarism_logger

logger = get_plagiarism_logger("tasks")

try:
    from app.plagiarism.celery_app import app as celery_app
except Exception:
    celery_app = None


def _run_sync(task_id: str, new_text: str, comparison_docs_json: str) -> None:
    import redis
    from app.config import settings
    r = redis.from_url(settings.PLAGIARISM_REDIS_URL, decode_responses=True)
    key = f"plagiarism:task:{task_id}"
    try:
        r.hset(key, mapping={"status": "running", "progress": "50"})
        comparison_docs = json.loads(comparison_docs_json)
        db = SessionLocal()
        try:
            similarity_service = SimilarityService(db)
            results, _ = run_pipeline(new_text, comparison_docs, similarity_service, query_sentences=None)
            report = {
                "overall_similarity": max((r["similarity"] for r in results), default=0) / 100.0,
                "flagged_segments": [r for r in results if r["similarity"] >= 70],
                "per_layer_results": {},
                "generated_at": __import__("datetime").datetime.utcnow().isoformat() + "Z",
                "results": results,
            }
            r.hset(key, mapping={
                "status": "completed",
                "progress": "100",
                "report": json.dumps(report, ensure_ascii=False),
            })
        finally:
            db.close()
    except Exception as e:
        logger.exception("plagiarism task failed")
        r.hset(key, mapping={"status": "failed", "progress": "0", "error": str(e)})


if celery_app is not None:

    @celery_app.task(bind=True)
    def run_plagiarism_task(self, task_id: str, new_text: str, comparison_docs_json: str):
        _run_sync(task_id, new_text, comparison_docs_json)
        return {"task_id": task_id, "status": "completed"}
