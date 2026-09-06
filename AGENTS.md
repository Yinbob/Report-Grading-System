# AGENTS.md

Fast reference for agents working in this repo.

## Quick Start

```bash
# Backend
cd backend
pip install -r requirements.txt
cp .env.example .env  # Edit LLM_API_KEY, PLAGIARISM_* vars
python init_db.py      # Create tables + test accounts
python run.py          # http://localhost:8000

# Frontend
cd frontend
npm install
npm run dev            # http://localhost:3000
```

## Architecture

- **Backend**: FastAPI + SQLAlchemy (SQLite default, MySQL optional)
- **Frontend**: React 18 + Vite 5 + Ant Design
- **Proxy**: Frontend `/api/*` → Backend `:8000` (configured in `vite.config.js`)
- **DB Migrations**: Alembic (`backend/alembic/`), auto-runs on `python run.py`
- **API docs**: Swagger at `http://localhost:8000/docs`, ReDoc at `/redoc`

## Key Commands

```bash
# Backend tests (must run from backend/)
cd backend && pytest
cd backend && pytest -m native_index  # fingerprint/vector tests (needs jieba, faiss)

# Frontend build
cd frontend && npm run build

# Clear frontend cache (if weird issues)
cd frontend && npm run clear-cache
```

## Project Structure

```
backend/
├── app/
│   ├── api/          # FastAPI routes (17 modules + prompts/)
│   ├── core/         # Business logic (grading, LLM, plagiarism, PDF)
│   ├── models/       # SQLAlchemy ORM
│   ├── schemas/      # Pydantic models
│   ├── plagiarism/   # 5-layer plagiarism detection pipeline
│   ├── utils/        # Logging, merge/text tools, exception handling
│   └── config.py     # Settings from .env (pydantic-settings)
├── alembic/          # DB migrations
├── tests/            # pytest (no conftest.py; tests are standalone)
├── run.py            # Dev entrypoint (auto-migrates + uvicorn)
├── init_db.py        # Creates tables + test accounts (admin/teacher/student)
└── run_preprocess.py # Preprocessing script

frontend/
├── src/
│   ├── pages/teacher/  # Main UI (6 pages)
│   ├── pages/QuickCheck.jsx  # Quick plagiarism check page
│   ├── services/api.js # Axios instance (baseURL=/api)
│   ├── layouts/        # Router layout
│   └── utils/          # Frontend utilities
└── vite.config.js      # Proxy config
```

## Critical Config (backend/.env)

**Required** (app won't start without these):
- `PLAGIARISM_REDIS_URL` - Redis connection
- `PLAGIARISM_BGE_MODEL`, `PLAGIARISM_RERANKER_MODEL` - Model names
- `PLAGIARISM_VECTOR_TOP_K`, `PLAGIARISM_VECTOR_EF` - Vector search params
- `PLAGIARISM_RERANK_HIGH_THRESHOLD`, `PLAGIARISM_RERANK_LOW_THRESHOLD`
- `PLAGIARISM_LLM_MAX_CALLS_PER_PAPER`, `PLAGIARISM_LLM_SEMANTIC_CACHE_THRESHOLD`
- `PLAGIARISM_USE_FINGERPRINT/VECTOR/RERANKER/LLM_JUDGE` - Feature toggles
- `PLAGIARISM_EMBEDDING_BATCH_SIZE`, `PLAGIARISM_MILVUS_DIM`

**For grading**:
- `LLM_API_KEY`, `LLM_API_BASE`, `LLM_MODEL` - LLM credentials
- `GRADE_SECTION_VOTE_ATTEMPTS` - Multi-round voting (1=single, 2-5=aggregate)
- `LLM_GRADING_TEMPERATURE` - 0 for deterministic

**Separate LLM configs**: `LLM_FILENAME_EXTRACT_*`, `LLM_DOC_EXTRACT_*`, `LLM_RULE_EXTRACT_*` override defaults for specific tasks.

## Quirks & Gotchas

1. **run.py does Alembic migration automatically** - Skip with `SKIP_ALEMBIC=1`
2. **run.py sets HF_HUB_OFFLINE=1 by default** - Models must be cached locally; `HF_HUB_CACHE` defaults to `D:/huggingface/hub` (Windows path)
3. **run.py only watches `app/` for reload** - Editing `.env` won't trigger uvicorn reload
4. **Config loads .env with override=True** - System env vars are overridden by `backend/.env`
5. **alembic.ini `sqlalchemy.url` is a placeholder** - Runtime uses `DATABASE_URL` from `.env`; never edit the ini file's URL
6. **SQLite path is relative to backend/** - `course_grading.db` in backend dir (config.py resolves to absolute)
7. **Frontend Vite proxy timeout is 10min** - For large file uploads
8. **No auth in teacher frontend** - Direct access, no login required
9. **Weight field is deprecated** - `GradingRule.weight` is always 1.0, scores are summed
10. **Plagiarism pipeline needs Redis** - Core feature won't work without it
11. **requirements.txt includes heavy ML deps** - torch, transformers, sentence-transformers, faiss-cpu; install takes significant time/disk
12. **GRADE_SECTION_JSON_RETRY_ONCE** - If LLM output isn't valid JSON, one automatic retry happens (default true)

## Testing

```bash
cd backend
pytest                                    # All tests
pytest tests/test_http_exception_response.py  # Single file
pytest -k "test_name"                     # Single test
pytest -m native_index                    # Index tests (needs jieba/faiss)
```

No `conftest.py` exists; tests are self-contained. The `native_index` marker skips automatically if jieba/faiss aren't installed.

## Documentation

- `docs/系统技术文档.md` - Full technical docs
- `backend/app/plagiarism/quick_check_parameters.md` - Plagiarism config reference
- `backend/README.md` - Backend setup guide
- `docs/项目源码全览.md` - Script-generated file-by-file source index
