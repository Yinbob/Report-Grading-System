from typing import Optional


class PlagiarismBaseError(Exception):
    def __init__(self, message: str, cause: Optional[Exception] = None):
        self.message = message
        self.cause = cause
        super().__init__(message)


class PlagiarismPreprocessError(PlagiarismBaseError):
    pass


class FingerprintIndexError(PlagiarismBaseError):
    pass


class VectorIndexError(PlagiarismBaseError):
    pass


class RerankerError(PlagiarismBaseError):
    pass


class LLMJudgeError(PlagiarismBaseError):
    pass
