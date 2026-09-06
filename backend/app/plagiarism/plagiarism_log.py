import time
from typing import Any, Optional
from app.config import settings

try:
    import structlog
    _STRUCTLOG_AVAILABLE = True
except ImportError:
    _STRUCTLOG_AVAILABLE = False


def get_plagiarism_logger(name: str = "plagiarism"):
    if _STRUCTLOG_AVAILABLE:
        return structlog.get_logger(name)
    import logging
    return logging.getLogger(f"course_grading.{name}")


def log_layer_time(logger: Any, layer: str, elapsed_ms: float, extra: Optional[dict] = None):
    if _STRUCTLOG_AVAILABLE:
        try:
            bound = logger.bind(layer=layer, elapsed_ms=elapsed_ms, **(extra or {}))
            bound.info("layer_finished")
            return
        except Exception:
            pass
    logger.info(f"plagiarism layer={layer} elapsed_ms={elapsed_ms} extra={extra}")


class layer_timer:
    def __init__(self, logger: Any, layer: str, extra: Optional[dict] = None):
        self.logger = logger
        self.layer = layer
        self.extra = extra or {}
        self.start = 0.0

    def __enter__(self):
        self.start = time.perf_counter()
        return self

    def __exit__(self, *args):
        elapsed_ms = (time.perf_counter() - self.start) * 1000
        log_layer_time(self.logger, self.layer, elapsed_ms, self.extra)
