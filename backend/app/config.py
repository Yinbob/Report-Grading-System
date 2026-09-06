"""
Application configuration settings
"""
import os
# 必须在导入 faiss / torch 之前设置：faiss 与 transformers 的 OpenMP 线程并发冲突会导致
# SentenceTransformer.encode 永久挂起（表现为历史文档入库后向量索引为空、查重比对篇数为 0）。
# run.py 也会设置；这里兜底覆盖 uvicorn 直接启动 app.main:app 的场景。
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
from pydantic_settings import BaseSettings
from pydantic import Field, model_validator
from typing import Optional
from pathlib import Path

# 数据库文件：相对 backend 目录的路径，不写死绝对路径
_BACKEND_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_DATABASE_URL = f"sqlite:///{(_BACKEND_DIR / 'course_grading.db').as_posix()}"
_DEFAULT_SECRET = "your-secret-key-change-in-production"


class Settings(BaseSettings):
    """Application settings"""
    
    # Database（默认使用 backend/course_grading.db 的绝对路径，不受启动目录影响）
    DATABASE_URL: str = _DEFAULT_DATABASE_URL
    # 与 backend/.env 中 DATABASE_CONNECTION_LABEL 对应（数据库配置页写入，仅备注；勿删否则 forbid 会启动失败）
    DATABASE_CONNECTION_LABEL: Optional[str] = None

    # Security（API Key 加解密等；未实现 JWT 登录）
    SECRET_KEY: str = _DEFAULT_SECRET

    # File Storage（默认使用 backend 下绝对路径）
    UPLOAD_DIR: str = str(_BACKEND_DIR / "uploads")
    MAX_FILE_SIZE: int = 10 * 1024 * 1024  # 10MB
    ASSETS_STORAGE_DIR: str = str(_BACKEND_DIR / "uploads" / "assets")
    
    # LLM Configuration (默认配置，用于批改等功能)
    LLM_API_KEY: Optional[str] = None
    LLM_API_BASE: str = "https://api.deepseek.com"
    LLM_MODEL: str = "deepseek-chat"
    LLM_TIMEOUT: int = 60
    LLM_CONNECT_TIMEOUT: int = 30
    LLM_READ_TIMEOUT: int = 300
    LLM_MAX_RETRIES: int = 3
    # 说明：以下批改相关参数建议在 backend/.env 中显式配置，避免“代码默认值”与运行时不一致造成排查困难。
    LLM_MAX_TOKENS: int = 4096
    # LLM 全局并发上限（跨接口共享）；用于避免投票/批量批改叠加导致打爆上游或本机
    LLM_MAX_CONCURRENT_REQUESTS: int = 8
    LLM_REQUEST_INTERVAL_SECONDS: float = 0.5  # 批改/工具轮等两次请求间最小间隔（秒）；0=不间隔
    LLM_GRADING_TEMPERATURE: float = 0.0  # 批改章节 temperature；0 最利于同文重复批改稳定
    LLM_LOG_FULL_PROMPTS: bool = False
    GRADE_SECTION_VOTE_ATTEMPTS: int = 1  # 同一章并行调用次数；1=单次；2~5=多轮；有效结果的 score_deduction：2 次取均值，≥3 次取中位数（grading_failed 不参与）
    # 多篇章节批改并发上限；1=串行（章节间间隔 LLM_REQUEST_INTERVAL_SECONDS）；>1 为并行
    GRADE_SECTIONS_MAX_CONCURRENT: int = 1
    # 章节批改：首次模型输出无法解析为合法 JSON 结果时，是否自动再请求一次（仅多 1 次）
    GRADE_SECTION_JSON_RETRY_ONCE: bool = True
    # 自动批改：与规则匹配成功且能提取到正文的章节数低于此值时记「不足章节」警告（可按课程规则条数在 .env 调小）
    GRADER_MIN_REQUIRED_MATCHED_SECTIONS: int = 8

    # ---- AI评分校准 ----
    GRADING_CALIBRATION_ENABLED: bool = False  # 是否启用评分校准
    GRADING_SCORE_SCALING_FACTOR: float = 1.0  # 分数缩放因子（0.5-2.0，<1降低分数，>1提高分数）
    GRADING_MIN_DEDUCTION_RATE: float = 0.0  # 最小扣分率（0-0.3，如0.05表示至少扣5%）
    GRADING_MAX_SCORE_CAP: float = 100.0  # 单项最高分上限

    # LLM Configuration for Filename Extraction (文件名提取专用配置)
    # 如果未配置，将使用上面的默认配置
    LLM_FILENAME_EXTRACT_API_KEY: Optional[str] = None
    LLM_FILENAME_EXTRACT_API_BASE: Optional[str] = None
    LLM_FILENAME_EXTRACT_MODEL: Optional[str] = None
    LLM_FILENAME_EXTRACT_TIMEOUT: Optional[int] = None
    LLM_FILENAME_EXTRACT_MAX_RETRIES: Optional[int] = None
    
    # LLM Configuration for Document Extraction (文档内容提取专用配置)
    # 如果未配置，将使用默认配置
    LLM_DOC_EXTRACT_API_KEY: Optional[str] = None
    LLM_DOC_EXTRACT_API_BASE: Optional[str] = None
    LLM_DOC_EXTRACT_MODEL: Optional[str] = None
    LLM_DOC_EXTRACT_TIMEOUT: Optional[int] = None
    LLM_DOC_EXTRACT_MAX_RETRIES: Optional[int] = None

    # LLM Configuration for Rule Extraction (规则提取专用配置)
    # 如果未配置，将使用默认配置；规则提取往往更慢，因此给更长默认超时。
    LLM_RULE_EXTRACT_API_KEY: Optional[str] = None
    LLM_RULE_EXTRACT_API_BASE: Optional[str] = None
    LLM_RULE_EXTRACT_MODEL: Optional[str] = None
    LLM_RULE_EXTRACT_TIMEOUT: int = 300
    LLM_RULE_EXTRACT_MAX_RETRIES: Optional[int] = None

    
    # Vision Model Configuration (视觉大模型配置，用于图片描述)
    # 如果未配置，将使用默认配置
    VISION_MODEL: str = "gpt-4-vision-preview"  # 支持视觉的模型，如 gpt-4-vision-preview, qwen-vl-plus 等
    
    # CORS（可通过环境变量 CORS_ORIGINS 设置为 JSON 数组覆盖）
    CORS_ORIGINS: list = ["http://localhost:3000", "http://localhost:5173"]
    
    ENVIRONMENT: Optional[str] = None
    
    # Logging
    LOG_LEVEL: str = "DEBUG"
    LOG_FILE: Optional[str] = None  # 如果为None，则使用默认路径
    
    # Plagiarism / 五层查重（多数项须环境变量；SIMHASH 阈值见下条默认）
    PLAGIARISM_REDIS_URL: str
    HF_HUB_CACHE: Optional[str] = "D:/huggingface/hub"
    TRANSFORMERS_OFFLINE: Optional[str] = "1"
    HF_HUB_OFFLINE: Optional[str] = "1"
    PLAGIARISM_BGE_MODEL: str
    PLAGIARISM_RERANKER_MODEL: str
    PLAGIARISM_SIMHASH_THRESHOLD: int = 12  # SimHash 汉明距离上限；越大候选越多（已取消指纹第二档放宽重试）
    PLAGIARISM_VECTOR_TOP_K: int
    PLAGIARISM_VECTOR_EF: int
    PLAGIARISM_RERANK_HIGH_THRESHOLD: float
    PLAGIARISM_RERANK_LOW_THRESHOLD: float
    PLAGIARISM_LLM_MAX_CALLS_PER_PAPER: int
    PLAGIARISM_LLM_SEMANTIC_CACHE_THRESHOLD: float
    PLAGIARISM_USE_FINGERPRINT: bool
    PLAGIARISM_USE_VECTOR: bool
    PLAGIARISM_USE_RERANKER: bool
    PLAGIARISM_USE_LLM_JUDGE: bool
    PLAGIARISM_EMBEDDING_BATCH_SIZE: int
    PLAGIARISM_MILVUS_DIM: int

    # ---- 双模型投票查重 ----
    PLAGIARISM_USE_DUAL_EMBEDDING: bool = False
    PLAGIARISM_BGE_MODEL_2: Optional[str] = None
    PLAGIARISM_MILVUS_DIM_2: Optional[int] = None
    PLAGIARISM_DUAL_EMBEDDING_TOP_K: int = 80
    PLAGIARISM_DUAL_FUSION_STRATEGY: str = "candidate_merge"
    PLAGIARISM_DUAL_FUSION_ALPHA: float = 0.6
    PLAGIARISM_RERANKER_ALPHA: Optional[float] = 0.6
    PLAGIARISM_LLM_DISAGREE_THRESHOLD: Optional[float] = 0.2
    PLAGIARISM_INDEX_START_PAGE: Optional[int] = 1
    PLAGIARISM_FINGERPRINT_FAST_TEXTSIM_THRESHOLD: Optional[float] = 0.99
    PLAGIARISM_FINGERPRINT_FAST_SCORE: Optional[float] = 0.9999
    PLAGIARISM_RERANKER_MAX_CANDIDATES: Optional[int] = 10
    PLAGIARISM_RERANKER_MAX_CANDIDATES_HARD_CAP: Optional[int] = 8
    PLAGIARISM_RERANKER_MAX_QUERY_CHUNKS: Optional[int] = 2
    PLAGIARISM_RERANKER_PAIR_CACHE_MAX: Optional[int] = 8000
    PLAGIARISM_RERANK_TIMEOUT_SECONDS: Optional[int] = 30
    FILE_PARSE_TIMEOUT: Optional[int] = 30

    # ---- Plagiarism presentation / segmentation tuning knobs ----
    # 仅用于“可解释的展示效果”和“分段证据挖掘”可调参（提供默认值，避免强制改 .env）
    PLAGIARISM_EVIDENCE_MAX_CHARS: int = 1500
    PLAGIARISM_EVIDENCE_TOP_CANDIDATES: int = 10
    PLAGIARISM_EVIDENCE_MAX_SEGMENTS_PER_DOC: int = 10
    PLAGIARISM_EVIDENCE_MIN_DISPLAY_SIM: float = 0.03
    PLAGIARISM_EVIDENCE_PREVIEW_CHARS: int = 300
    PLAGIARISM_EVIDENCE_DEDUP_PREFIX_CHARS: int = 80

    PLAGIARISM_SIMILAR_SEGMENTS_WINDOW_SIZE: int = 150
    PLAGIARISM_SIMILAR_SEGMENTS_THRESHOLD_DEFAULT: float = 0.2
    PLAGIARISM_SIMILAR_SEGMENTS_MIN_LENGTH: int = 20
    PLAGIARISM_SIMILAR_SEGMENTS_OVERALL_MIN_SIM: float = 0.15
    PLAGIARISM_SIMILAR_SEGMENTS_MAX_ITEMS: int = 20
    PLAGIARISM_SIMILAR_SEGMENTS_MAX_COMPARE_SEGMENTS: int = 10
    PLAGIARISM_SIMILAR_SEGMENTS_MAX_OUTPUT: int = 10
    PLAGIARISM_SIMILAR_SEGMENTS_ADJUST_FACTOR: float = 0.7
    PLAGIARISM_SIMILAR_SEGMENTS_ADJUST_CAP: float = 0.8
    PLAGIARISM_SIMILAR_SEGMENTS_ADJUST_FLOOR: float = 0.3
    PLAGIARISM_SIMILAR_SEGMENTS_MIN_PAIR_QUALITY_PCT: float = 20.0
    PLAGIARISM_SIMILAR_SEGMENTS_MIN_SEGMENT_CHARS: int = 30

    PLAGIARISM_VECTOR_MISS_MIN_DISPLAY_SIM: float = 0.05
    PLAGIARISM_BATCH_RERANK_CHUNK_CHARS: int = 1000
    PLAGIARISM_BATCH_RERANK_MAX_CHUNKS: int = 15
    # 批量互查：全文相似度≥此值（0~1）的文档并入同一「近重复」簇，共享互查分数与 100% 互判；略低于 1 可合并 .doc/.docx 解析差
    PLAGIARISM_BATCH_DUPLICATE_CLUSTER_MIN_SIM: float = 0.985
    # 簇合并：介于 [loose, strict) 时再做过规范化 + 截断 difflib 二次判断
    PLAGIARISM_BATCH_DUPLICATE_LOOSE_SIM: float = 0.97
    PLAGIARISM_BATCH_DUPLICATE_NORM_RATIO_MIN: float = 0.99
    PLAGIARISM_BATCH_DUPLICATE_NORM_RATIO_MAX_CHARS: int = 12000

    # 批量两两互查（pairwise_in_memory）：query 侧参与挖证据的切块数；<=0 时沿用 PLAGIARISM_RERANKER_MAX_QUERY_CHUNKS
    PLAGIARISM_BATCH_PAIRWISE_RERANK_MAX_QUERY_CHUNKS: int = 6
    # 批量互查流水线失败时的字面回退：先 jieba 分词再算词级相似度，改善中文
    PLAGIARISM_BATCH_LEXICAL_JIEBA: bool = True
    # pairwise_in_memory：用 BGE 对查询/对比切块算内积得分并排序（对齐库检索语义排序，缩小与单文件查重分差）
    PLAGIARISM_PAIRWISE_IN_MEMORY_EMBEDDING: bool = True
    # 互查时为对比文档参与打分的最大块数（越大越准、越慢）
    PLAGIARISM_PAIRWISE_MAX_DOC_CHUNKS_TO_SCORE: int = 120
    # 互查块召回：内存临时 faiss.IndexFlatIP（与持久库同为 flat IP）；false 时用 numpy 内积
    PLAGIARISM_PAIRWISE_USE_TEMP_FAISS: bool = True
    # 批量互查：将本批切块合并为内存临时向量池，按篇检索时排除自身，再交给重排（互查结束即释放）
    PLAGIARISM_BATCH_USE_UNIFIED_VECTOR_POOL: bool = True
    # 每篇仅与 SimHash 汉明距离最小的 K 篇做 BGE+重排；0=对全部篇深度互查
    PLAGIARISM_BATCH_MUTUAL_TOP_K_PER_DOC: int = 0
    # 某篇在 source=batch 的最高分(%)仍低于此值时，对先前仅 batch_lexical 的篇补跑深度；0=关闭
    PLAGIARISM_BATCH_MUTUAL_EXPAND_IF_MAX_DEEP_LT: float = 0.0

    # 分段证据提取：在 reranker 给出较高相似度但局部对齐严格门槛找不到片段时，
    # 允许适度放宽阈值，避免“只剩一个文档有片段”的体验问题。
    PLAGIARISM_EVIDENCE_FIND_SEGMENTS_OVERALL_MIN_SIM_RELAX: float = 0.0
    PLAGIARISM_EVIDENCE_FIND_SEGMENTS_THRESHOLD_RELAX: float = 0.08
    PLAGIARISM_EVIDENCE_FIND_SEGMENTS_MIN_LENGTH_RELAX: int = 10

    # 证据质量门槛：如果 best_q vs cand_text 的“局部对齐片段”最高相似度太低，
    # 认为它更像“巧合片段”，直接放弃局部证据，改走整篇文档兜底。
    PLAGIARISM_EVIDENCE_LOCAL_SEG_MIN_QUALITY_PCT: float = 25.0
    # 当全文对齐挖不到片段，但 reranker 对向量块打分仍较高时，用语义块展示证据（避免“高分零片段”）
    PLAGIARISM_EVIDENCE_RERANK_FALLBACK_MIN_SCORE: float = 0.35
    # rerank 语义证据：与全文 calculate_similarity 联动，避免「语义高分但字面几乎无重合」的误导展示
    PLAGIARISM_EVIDENCE_RERANK_MIN_LEXICAL_SIM: float = 0.04
    PLAGIARISM_EVIDENCE_RERANK_MAX_SEMANTIC_LEXICAL_GAP: float = 0.56
    PLAGIARISM_EVIDENCE_RERANK_LEXICAL_CAND_CHARS: int = 2000
    PLAGIARISM_EVIDENCE_RERANK_DIRECT_MIN_SCORE: float = 0.55
    PLAGIARISM_EVIDENCE_RERANK_DIRECT_MIN_CHARS: int = 50
    PLAGIARISM_EVIDENCE_RERANK_DIRECT_MIN_LEXICAL_SIM: float = 0.06
    # rerank 分高于此值时，不再要求 qchunk/cand 的字面相似度（避免语义高、字面低时证据为空）
    PLAGIARISM_EVIDENCE_RERANK_LEXICAL_BYPASS_SCORE: Optional[float] = 0.88
    PLAGIARISM_EVIDENCE_QUERY_SNIPPET_MIN_CHUNK_CHARS: int = 380
    PLAGIARISM_EVIDENCE_QUERY_SNIPPET_MAX_CHARS: int = 650
    PLAGIARISM_EVIDENCE_QUERY_SNIPPET_WINDOW_CHARS: int = 300
    PLAGIARISM_EVIDENCE_FILTER_BIBLIOGRAPHY_CHUNKS: bool = True
    PLAGIARISM_EVIDENCE_ENABLE_RELAXED_FALLBACK: bool = True
    PLAGIARISM_EVIDENCE_USE_DIRECT_WHEN_RERANK_GE: float = 0.82
    PLAGIARISM_EVIDENCE_SKIP_WINDOWS_WHEN_STRONG_DOC: float = 0.92
    PLAGIARISM_EVIDENCE_MIN_PAIRWISE_SIM: float = 0.38
    PLAGIARISM_EVIDENCE_DIRECT_MIN_LEXPAIR: float = 0.18
    PLAGIARISM_EVIDENCE_MIN_FRAGMENT_LEX_DISPLAY: float = 0.18
    PLAGIARISM_EVIDENCE_MIN_FRAGMENT_SEGMENT_CHARS: int = 40
    PLAGIARISM_EVIDENCE_WINDOWS_MIN_RERANK_SCORE: float = 0.22
    PLAGIARISM_EVIDENCE_DISPLAY_SEMANTIC_LEXICAL_GAP_CAP: float = 0.14

    # Vector query chunking / reranker aggregation
    PLAGIARISM_VECTOR_QUERY_CHUNK_MAX_CHARS: int = 1500
    PLAGIARISM_RERANKER_TOP_SCORES_FOR_MAX_N: int = 5
    PLAGIARISM_VECTOR_MIN_FOR_RERANK: float = 0.10

    PLAGIARISM_SCORE_CALIBRATION_ENABLED: bool = True
    PLAGIARISM_SCORE_SEMANTIC_LEXICAL_GAP_THRESHOLD: float = 0.42
    PLAGIARISM_SCORE_LEXICAL_CEILING_BONUS: float = 0.30
    PLAGIARISM_SCORE_LEXICAL_WEIGHT_IN_CAP: float = 0.45
    PLAGIARISM_SIMILARITY_CAP_WHEN_NO_SEGMENTS: bool = True
    PLAGIARISM_NO_EVIDENCE_MAX_SCORE_ABOVE_LEXICAL: float = 12.0

    # 快检「同一份 Word 再传 vs 库内自身」：全文相似度算法对长文偏保守，用序列比对单独判定近重复并短路为 ~100%
    PLAGIARISM_SELF_CHECK_SEQUENCE_RATIO: float = 0.985
    PLAGIARISM_SELF_CHECK_PREVIEW_CHARS: int = 1200

    # 快检「纯大模型查重」独立路径（与混合流水线并行，不经过向量/重排）
    PLAGIARISM_LLM_ONLY_ENABLED: bool = True
    # 纯大模型查重：0=比对篇数完全由快检「对比范围」拉取的候选数决定（选「全部」即对全部候选逐篇 LLM）；>0 时再截断为该上限（防误操作）
    PLAGIARISM_LLM_ONLY_MAX_COMPARISONS: int = 0
    # 纯大模型查重送入 LLM 的单侧正文上限；<=0 表示不截断、全文送入（受 API 上下文与费用约束）
    PLAGIARISM_LLM_ONLY_MAX_CHARS_PER_DOC: int = 0
    PLAGIARISM_LLM_ONLY_TIMEOUT_SECONDS: Optional[int] = 120
    PLAGIARISM_LLM_ONLY_CONCURRENCY: int = 3
    # 纯大模型查重：两次实际调用 LLM 之间至少间隔的秒数（全局、跨线程）；0=不额外限速
    PLAGIARISM_LLM_ONLY_MIN_INTERVAL_SECONDS: float = Field(default=0.0, ge=0.0, le=120.0)
    PLAGIARISM_LLM_ONLY_PAIR_CACHE_MAX: int = 500
    # 异步快检 plagiarism_check_tasks：仅删除 completed/failed 且超过保留期的行；0=关闭
    PLAGIARISM_TASK_RETENTION_HOURS: int = Field(default=24, ge=0, le=8760)
    # 后台执行上述清理的周期（秒）
    PLAGIARISM_TASK_CLEANUP_INTERVAL_SECONDS: int = Field(default=3600, ge=60, le=86400)

    class Config:
        # 确保从 backend 目录加载 .env 文件
        env_file = Path(__file__).parent.parent / ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True

    @model_validator(mode="after")
    def check_secret_in_production(self):
        if os.getenv("ENVIRONMENT") == "production" and self.SECRET_KEY == _DEFAULT_SECRET:
            raise ValueError(
                "生产环境必须设置 SECRET_KEY 环境变量，不可使用默认值"
            )
        return self

    @model_validator(mode="after")
    def normalize_sqlite_database_url(self):
        if "sqlite" not in self.DATABASE_URL:
            return self
        prefix = "sqlite:///"
        if not self.DATABASE_URL.startswith(prefix):
            return self
        path_part = self.DATABASE_URL[len(prefix):]
        if not path_part:
            return self
        path = Path(path_part)
        if not path.is_absolute():
            path = (_BACKEND_DIR / path_part).resolve()
            self.DATABASE_URL = f"sqlite:///{path.as_posix()}"
        return self


# 先合并 .env 到 os.environ（override=True）：避免系统/conda 里残留的 DATABASE_URL=sqlite
# 覆盖本仓库 backend/.env 中已保存的 MySQL 地址，导致「保存并重启后仍显示 SQLite」。
_env_fp = _BACKEND_DIR / ".env"
if _env_fp.is_file():
    from dotenv import load_dotenv

    load_dotenv(_env_fp, encoding="utf-8", override=True)

settings = Settings()
