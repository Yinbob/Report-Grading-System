from celery import Celery
from app.config import settings

app = Celery(
    "plagiarism",
    broker=settings.PLAGIARISM_REDIS_URL,
    backend=settings.PLAGIARISM_REDIS_URL,
    include=["app.plagiarism.tasks"],
)
app.conf.task_default_queue = "plagiarism"
app.conf.task_routes = {"app.plagiarism.tasks.run_plagiarism_task": {"queue": "plagiarism"}}
