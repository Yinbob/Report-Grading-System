# 快速查重参数说明

本文档整理与「快速查重」相关的全部可调参数，分为：**HTTP 请求参数**、**接口内常量**、**环境变量（`.env`）**。说明以当前 `app/config.py`、`app/api/quick_check.py` 与流水线实现为准；若你修改了默认值或 `.env`，以运行环境为准。

---

## 一、HTTP 接口参数（`multipart/form-data`）

### 1. `POST /api/quick-check/similarity`（单文件 vs 历史库）


| 参数               | 类型    | 必填  | 说明                                                                                          |
| ---------------- | ----- | --- | ------------------------------------------------------------------------------------------- |
| `file`           | 文件    | 是   | 上传的 Word：`.doc` 或 `.docx`。服务端会将 `.doc` 转为 `.docx` 再解析。                                      |
| `max_docs`       | 整数，可选 | 否   | 参与对比的**历史文档**最大条数；**不传或 `null`** 表示与库中**全部**非空正文历史文档比对（仍受数据库与内存影响）。传正整数则只取「最近创建的」前 N 条（见下）。 |
| `exclude_doc_id` | 整数，可选 | 否   | 从对比列表中排除指定 `HistoryDocument.id`（例如避免与自身或未入库的旧稿比对）。                                          |
| `use_vector`     | 布尔，可选 | 否   | 是否启用**向量检索**层。`null` 时由环境变量 `PLAGIARISM_USE_VECTOR` 决定。                                     |
| `use_reranker`   | 布尔，可选 | 否   | 是否启用 **CrossEncoder 重排**。`null` 时用 `PLAGIARISM_USE_RERANKER`。                               |
| `use_llm_judge`  | 布尔，可选 | 否   | 是否允许流水线在争议区间调用 **LLM 终审**。`null` 时用 `PLAGIARISM_USE_LLM_JUDGE`。                             |


**补充说明**

- **单文件大小**：快检校验使用 **`settings.MAX_FILE_SIZE`**（`_validate_quick_check_file_bytes`），与 `config` / `.env` 中 **`MAX_FILE_SIZE`** 一致，**非**单独硬编码 100MB。
- **正文截取**：若模板含「评阅人签字」等，会尝试从该标记后、并结合文件名中的题目定位正文起点；**失败则不再从固定页截断**，改为从第 **1** 页起的全文作为正文。**历史文档入库**（`/api/history-docs`）与快检共用 `parse_plagiarism_text_like_quick_check`（`quick_check.py`），保证 `text_content` 与快检比对用正文一致。
- **历史文档列表**：通过 `get_cached_history_docs` 读取，带内存缓存（见下文「接口内常量」）。

### 1b. `POST /api/quick-check/similarity-llm-only`（单文件 vs 历史库，纯大模型）

与 **`/similarity`** 相同的表单字段：**`file`**、**`max_docs`**、**`exclude_doc_id`**（无 `use_vector` / `use_reranker` / `use_llm_judge`，不经混合流水线）。受 **`PLAGIARISM_LLM_ONLY_*`** 与 `LLMClient` 配置约束；若 `PLAGIARISM_LLM_ONLY_ENABLED=false` 则返回 403。

另有 **`/similarity-llm-only/async`**：异步任务，轮询 **`GET /api/quick-check/task/{task_id}`**。

### 2. `POST /api/quick-check/similarity-batch`（多文件互查）


| 参数                   | 类型      | 必填 | 说明                                                                                                                                 |
| -------------------- | ------- | -- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `files`              | 多文件     | 是  | 多个 Word 文档。                                                                                                                        |
| `batch_compare_mode` | 字符串，可选 | 否  | `mutual`（默认）= 本批 **\(C_n^2\)** 无序两两互查；`vs_history` = 每篇分别与历史库比对。                                                                    |
| `check_mode`         | 字符串，可选 | 否  | `mixed`（默认）或 `llm_only`（纯大模型查重）。                                                                                                  |
| `use_vector`         | 布尔，可选   | 否  | 批量 **vs_history** 或与 `mutual`+混合流水线相关；`null` 时用 `PLAGIARISM_USE_VECTOR`。`llm_only` 时向量层不启用。                                      |
| `use_reranker`       | 布尔，可选   | 否  | 同上单文件；`null` 时用环境变量。`llm_only` 时不走重排。                                                                                              |
| `use_llm_judge`      | 布尔，可选   | 否  | 同上。`llm_only` 时每对由 `LLMJudge` 承担终审式判定，而非混合流水线里的「争议才终审」。                                                                              |
| `max_docs`           | 整数，可选   | 否  | **仅**在 **`batch_compare_mode=vs_history`**（逐篇对历史库）时生效：限制每篇所拉取的历史条数；**`mutual` 两两互查时表单传入的 `max_docs` / `exclude_doc_id` 不参与互查逻辑**（异步 manifest 中同理）。 |
| `exclude_doc_id`     | 整数，可选   | 否  | **仅 `vs_history`**：从对比列表中排除指定 `HistoryDocument.id`。                                                                                    |

**互查（`mutual` + `mixed`）流水线要点**：每对文档 \((A,B)\) 在循环中只枚举一次，但会对 **`run_pipeline_with_meta` 调用两次**（分别以 \(A\)、\(B\) 为 query），取两次相似度中的 **较高者** 作为该对最终结果并写入双方结果列表；片段字段按视角交换。互查可走 **`pairwise_in_memory`**：本批预计算嵌入、篇间 SimHash 粗筛，**与单篇快检一致**在指纹无同伴过线时仍继续向量+重排（非「只做字面」的简化互查）。

### 3. 其他相关接口（非查重核心，仅列参数名）

- `GET /api/quick-check/similarity/stream`：SSE 演示流，无查重表单参数。
- `GET /api/quick-check/task/{task_id}`：异步任务状态；完成态可含 **`result`**、顶层 **`timing`**（含批量 **`batch_request_wall_seconds`** 等），与实现保持一致。

---

## 二、接口内常量（`quick_check.py`，非 `.env`）


| 名称                                      | 值                                   | 说明                                                                                                                                                      |
| --------------------------------------- | ----------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `executor`                              | `ThreadPoolExecutor(max_workers=4)` | 查重/解析在线程池执行，避免阻塞事件循环。                                                                                                                                   |
| `_CACHE_TTL`                            | `300`（秒）                            | 历史文档列表内存缓存有效期。                                                                                                                                          |
| `get_cached_history_docs(db, max_docs)` | Python 单独调用时默认 `max_docs=100`       | 快速查重路由把表单里的 `max_docs` **原样传入**：表单**不传或为空**时一般为 `None`，数据库查询**不加 limit**，即对比**全部**非空历史文档；仅当在代码里写 `get_cached_history_docs(db)` **省略第二参数**时，才会用默认 100 条。 |
| 快检上传体积上限                             | 见 `settings.MAX_FILE_SIZE`            | 单文件与批量解析路径均通过 **`_validate_quick_check_file_bytes`** 或批量内 `len(file_content) > MAX_FILE_SIZE` 校验，**与全局 `MAX_FILE_SIZE` 一致**。                                                                 |

---

## 三、环境变量：五层查重核心（`.env`，多数无代码内默认值）

以下变量在 `Settings` 中**必填或强依赖**，需写在 `backend/.env`（名称区分大小写）。具体示例可参考 `backend/.env.example`。


| 变量名                                       | 含义                                                   |
| ----------------------------------------- | ---------------------------------------------------- |
| `PLAGIARISM_REDIS_URL`                    | Celery/任务等使用的 Redis（若流水线同步路径不强制，仍以项目实际引用为准）。         |
| `PLAGIARISM_BGE_MODEL`                    | 句向量模型名（如 `BAAI/bge-m3`），用于嵌入与向量库维度。                  |
| `PLAGIARISM_RERANKER_MODEL`               | CrossEncoder 模型名（如 `BAAI/bge-reranker-v2-m3`）。       |
| `PLAGIARISM_SIMHASH_THRESHOLD`            | SimHash 汉明距离阈值：指纹粗筛时，小于等于该距离的桶视为候选相关。值**越小**越严、候选越少。 |
| `PLAGIARISM_VECTOR_TOP_K`                 | 单次向量检索返回的 top-K 片段数（每查询块）。                           |
| `PLAGIARISM_VECTOR_EF`                    | HNSW 等索引的 `ef` 搜索宽度（依 Milvus/向量层实现而定）。               |
| `PLAGIARISM_RERANK_HIGH_THRESHOLD`        | 重排分数高于此值时，可视为高置信，减少进入 LLM 争议区（与流水线逻辑配合）。             |
| `PLAGIARISM_RERANK_LOW_THRESHOLD`         | 重排分数低于此值时，偏保守或走其它策略（与 `RerankerService` 配合）。         |
| `PLAGIARISM_LLM_MAX_CALLS_PER_PAPER`      | 单篇论文 LLM 调用次数上限。                                     |
| `PLAGIARISM_LLM_SEMANTIC_CACHE_THRESHOLD` | LLM 语义缓存触发阈值（与实现一致）。                                 |
| `PLAGIARISM_USE_FINGERPRINT`              | 是否启用指纹层（SimHash 粗筛）。                                 |
| `PLAGIARISM_USE_VECTOR`                   | 是否启用向量检索。                                            |
| `PLAGIARISM_USE_RERANKER`                 | 是否启用 CrossEncoder 重排。                                |
| `PLAGIARISM_USE_LLM_JUDGE`                | 是否启用 LLM 终审。                                         |
| `PLAGIARISM_EMBEDDING_BATCH_SIZE`         | 嵌入批大小。                                               |
| `PLAGIARISM_MILVUS_DIM`                   | 向量维度，须与所选 `PLAGIARISM_BGE_MODEL` 一致。                 |


**常用可选（有代码默认值，可被 `.env` 覆盖）**


| 变量名                                                        | 默认值（约）   | 含义                                                       |
| ---------------------------------------------------------- | -------- | -------------------------------------------------------- |
| `PLAGIARISM_RERANKER_ALPHA`                                | `0.6`    | 最终分数融合：`alpha * rerank_max + (1-alpha) * 全文字面相似度`。       |
| `PLAGIARISM_LLM_DISAGREE_THRESHOLD`                        | `0.2`    | 重排与全文相似度差超过此值时，更易触发 LLM。                                 |
| `PLAGIARISM_INDEX_START_PAGE`                              | `1`      | 历史文档指纹/向量从文件重算时的起始页（默认与全文入库一致；快检模板失败时亦用第 1 页起全文）。 |
| `PLAGIARISM_FINGERPRINT_FAST_TEXTSIM_THRESHOLD`            | `0.99`   | 指纹命中且全文相似度极高时的「快路径」阈值。                                   |
| `PLAGIARISM_FINGERPRINT_FAST_SCORE`                        | `0.9999` | 快路径加分用的分数上界（与实现一致）。                                      |
| `PLAGIARISM_RERANKER_MAX_CANDIDATES`                       | `10`     | 每篇库文档参与重排的向量片段**最大数量**（与 `HARD_CAP` 取 min）。              |
| `PLAGIARISM_RERANKER_MAX_CANDIDATES_HARD_CAP`              | `8`      | 重排候选硬上限。                                                 |
| `PLAGIARISM_RERANKER_MAX_QUERY_CHUNKS`                     | `2`      | 查询侧切块数，与候选做笛卡尔积后送入 CrossEncoder，**越大越慢**。                |
| `PLAGIARISM_RERANKER_PAIR_CACHE_MAX`                       | `8000`   | `(query_chunk, cand)` 对的得分 LRU 缓存条数；`0` 表示关闭。            |
| `PLAGIARISM_RERANK_TIMEOUT_SECONDS`                        | `30`     | 重排相关超时（若被调用方使用）。                                         |
| `FILE_PARSE_TIMEOUT`                                       | `30`     | 文件解析超时。                                                  |
| `LLM_MAX_CONCURRENT_REQUESTS`                              | `8`      | **同一事件循环内** LLM HTTP 并发上限（`LLMClient` 信号量）；纯大模型查重在线程池内多次 `asyncio.run` 时每个循环各有一套上限。 |
| `HF_HUB_CACHE` / `TRANSFORMERS_OFFLINE` / `HF_HUB_OFFLINE` | —        | HuggingFace 缓存与离线推理，影响模型加载。                              |


---

## 四、环境变量：展示 / 分段证据 / 分数校准（`config.py` 中带默认值）

这类参数主要影响：**相似片段是否展示**、**展示分与字面是否一致**、**弱相关文档是否跳过重排**，以及**无片段时总分是否封顶**。

### 4.1 通用展示与 `find_similar_segments`


| 变量名                                        | 默认值    | 说明                                                                                        |
| ------------------------------------------ | ------ | ----------------------------------------------------------------------------------------- |
| `PLAGIARISM_EVIDENCE_MAX_CHARS`            | `1500` | 查询侧证据切块最大字符数（用于与重排候选对齐）。                                                                  |
| `PLAGIARISM_EVIDENCE_TOP_CANDIDATES`       | `10`   | 每文档取重排结果前 N 条做片段挖掘。                                                                       |
| `PLAGIARISM_EVIDENCE_MAX_SEGMENTS_PER_DOC` | `10`   | 每篇对比文档最多返回的相似片段条数。                                                                        |
| `PLAGIARISM_EVIDENCE_MIN_DISPLAY_SIM`      | `0.03` | 候选对的「展示用相似度」下限过滤（与 `best_q`/cand 相关）。                                                     |
| `PLAGIARISM_EVIDENCE_PREVIEW_CHARS`        | `300`  | 预览片段基准长度，参与 t1/t2 截断长度计算。                                                                 |
| `PLAGIARISM_EVIDENCE_DEDUP_PREFIX_CHARS`   | `80`   | 片段去重用的前缀长度。                                                                               |
| `PLAGIARISM_SIMILAR_SEGMENTS_*`            | 多字段    | `service.find_similar_segments` 的窗口大小、默认阈值、整体最低相似度、调整因子等（见 `core/similarity/service.py`）。 |
| `PLAGIARISM_VECTOR_MISS_MIN_DISPLAY_SIM`   | `0.05` | 向量层未命中某些路径时，仍用全文相似度展示进结果列表的最低门限。                                                          |
| `PLAGIARISM_VECTOR_QUERY_CHUNK_MAX_CHARS`  | `1500` | 向量检索时对查询文本切块长度。                                                                           |
| `PLAGIARISM_RERANKER_TOP_SCORES_FOR_MAX_N` | `5`    | 取重排前若干名的分数用于 `reranker_max` 聚合（与实现一致）。                                                    |
| `PLAGIARISM_VECTOR_MIN_FOR_RERANK`         | `0.10` | 若该文档向量候选中**最大向量分**低于此值，则**跳过 CrossEncoder**，仅用全文相似度 + 分段，显著降耗时；设为 `0` 关闭。                 |


### 4.2 证据链与「直出 / 滑窗」分支


| 变量名                                                    | 默认值    | 说明                                                                       |
| ------------------------------------------------------ | ------ | ------------------------------------------------------------------------ |
| `PLAGIARISM_EVIDENCE_USE_DIRECT_WHEN_RERANK_GE`        | `0.82` | 当某候选 **rerank 分 ≥ 此值**，优先用「query 块直接截断 + 字面校验」生成片段，减少滑窗错位。               |
| `PLAGIARISM_EVIDENCE_SKIP_WINDOWS_WHEN_STRONG_DOC`     | `0.92` | 当文档级 `reranker_max` 很高且已有片段时，可跳过更多低档候选的滑窗，减少噪声。                          |
| `PLAGIARISM_EVIDENCE_MIN_PAIRWISE_SIM`                 | `0.38` | 滑窗对齐后，左右段 `calculate_similarity` 的最低门槛，低于则丢弃该条。                          |
| `PLAGIARISM_EVIDENCE_DIRECT_MIN_LEXPAIR`               | `0.18` | 「直出」路径上，左右截断后字面相似度最低门槛。                                                  |
| `PLAGIARISM_EVIDENCE_DISPLAY_SEMANTIC_LEXICAL_GAP_CAP` | `0.14` | 展示分：`min(rerank分, 字面 + cap)`，限制语义高分、字面极低时的展示上限。                          |
| `PLAGIARISM_EVIDENCE_WINDOWS_MIN_RERANK_SCORE`         | `0.22` | 未走直出时，若候选 rerank 分低于此且未达直出门槛，则**不做** `find_similar_segments` 滑窗，避免低分噪声段。 |
| `PLAGIARISM_EVIDENCE_FIND_SEGMENTS_*_RELAX`            | 若干     | 全文兜底合并片段时放宽 `find_similar_segments` 的阈值/长度。                              |
| `PLAGIARISM_EVIDENCE_LOCAL_SEG_MIN_QUALITY_PCT`        | `25.0` | 局部对齐片段列表的最低质量（百分比刻度，与返回的 `similarity` 字段一致）。                             |
| `PLAGIARISM_EVIDENCE_ENABLE_RELAXED_FALLBACK`          | `true` | 是否允许在证据不足时用放宽阈值合并全文级片段。                                                  |


### 4.3 Rerank 语义兜底片段（`_evidence_segments_from_rerank`）


| 变量名                                                                                                | 默认值    | 说明                                         |
| -------------------------------------------------------------------------------------------------- | ------ | ------------------------------------------ |
| `PLAGIARISM_EVIDENCE_RERANK_FALLBACK_MIN_SCORE`                                                    | `0.35` | 全文挖不到片段但 rerank 仍较高时，用语义块展示证据的最低 rerank 分。 |
| `PLAGIARISM_EVIDENCE_RERANK_DIRECT_MIN_SCORE`                                                      | `0.55` | 语义兜底条目的最低 rerank 分。                        |
| `PLAGIARISM_EVIDENCE_RERANK_DIRECT_MIN_CHARS`                                                      | `50`   | 对比侧片段最短字符数。                                |
| `PLAGIARISM_EVIDENCE_RERANK_DIRECT_MIN_LEXICAL_SIM` / `PLAGIARISM_EVIDENCE_RERANK_MIN_LEXICAL_SIM` | 等      | 与字面、语义差、参考文献过滤等相关。                         |
| `PLAGIARISM_EVIDENCE_RERANK_LEXICAL_BYPASS_SCORE`                                                  | `0.88` | 高于此 rerank 分可放宽字面约束（避免语义正确但字面极低时无证据）。      |
| `PLAGIARISM_EVIDENCE_FILTER_BIBLIOGRAPHY_CHUNKS`                                                   | `true` | 过滤参考文献样式块，减少「正文对参考文献」误展示。                  |
| `PLAGIARISM_EVIDENCE_QUERY_SNIPPET_*`                                                              | 若干     | 从长 query 块中选句/窗口展示时的长度与滑动窗口。               |


### 4.4 输出前统一片段门控（`pipeline._gate_similar_segments`）


| 变量名                                              | 默认值    | 说明                                                                                   |
| ------------------------------------------------ | ------ | ------------------------------------------------------------------------------------ |
| `PLAGIARISM_EVIDENCE_MIN_FRAGMENT_LEX_DISPLAY`   | `0.18` | 返回前对每段 `text1`/`text2` 再算一遍字面相似度；**低于则整条不返回**；返回的 `similarity` 同步为字面×100，避免展示分与文本脱节。 |
| `PLAGIARISM_EVIDENCE_MIN_FRAGMENT_SEGMENT_CHARS` | `40`   | 单侧片段短于该长度则丢弃，减少无意义短串对齐。                                                              |


### 4.5 总分校准与「无片段封顶」


| 变量名                                                                                 | 默认值    | 说明                                                     |
| ----------------------------------------------------------------------------------- | ------ | ------------------------------------------------------ |
| `PLAGIARISM_SCORE_CALIBRATION_ENABLED`                                              | `true` | 是否启用「语义-字面差」时的融合分封顶（`pipeline` 内 `gap`/`ceiling` 逻辑）。  |
| `PLAGIARISM_SCORE_SEMANTIC_LEXICAL_GAP_THRESHOLD`                                   | `0.42` | 当 `rerank_max - text_sim` 超过此值，认为语义与字面脱节，启用 `ceiling`。 |
| `PLAGIARISM_SCORE_LEXICAL_CEILING_BONUS` / `PLAGIARISM_SCORE_LEXICAL_WEIGHT_IN_CAP` | 等      | 计算 `ceiling` 时加在全文相似度上的奖励与权重。                          |
| `PLAGIARISM_SIMILARITY_CAP_WHEN_NO_SEGMENTS`                                        | `true` | 无合格相似片段时，是否将展示总分限制在「全文相似度 + 少量缓冲」以内。                   |
| `PLAGIARISM_NO_EVIDENCE_MAX_SCORE_ABOVE_LEXICAL`                                    | `12.0` | 无片段时，总分相对「lexical 百分制」最多再高出多少个百分点（与实现一致）。              |


---

## 五、批量互查专用（`pairwise_in_memory` / `PLAGIARISM_BATCH_*`）

快检 **`mutual`** 路径对每一对调用 `run_pipeline(..., batch_mode=False, pairwise_in_memory=True, ...)`：走完整指纹（篇间 SimHash）/向量/重排等逻辑，但**不**走 `pipeline.py` 里 **`batch_mode=True` → `_run_batch_pipeline`** 那条「仅重排+字面」的旧批量专用分支。

| 变量名                                   | 默认值    | 说明                     |
| ------------------------------------- | ------ | ---------------------- |
| `PLAGIARISM_BATCH_RERANK_CHUNK_CHARS` | `1000` | 互查时把每篇文档切成多块作为重排候选的长度。 |
| `PLAGIARISM_BATCH_RERANK_MAX_CHUNKS`  | `15`   | 每篇文档最多取多少块参与重排。        |

其它与批量 Top-K、近重复聚类、补跑深度互查相关的项见 `config.py` 中 `PLAGIARISM_BATCH_*`、`PLAGIARISM_PAIRWISE_*`（如 `PLAGIARISM_BATCH_MUTUAL_TOP_K_PER_DOC`、`PLAGIARISM_PAIRWISE_MAX_DOC_CHUNKS_TO_SCORE` 等）。

---

## 六、纯大模型查重（`check_mode=llm_only`）

与混合流水线独立；实现见 `app/plagiarism/llm_only/pipeline.py`，终审提示词与混合第五层共用 `app/plagiarism/llm_judge/`（`quick_screen` 模式）。


| 变量名                                   | 默认值（约） | 说明 |
| --------------------------------------- | ----------- | ---- |
| `PLAGIARISM_LLM_ONLY_ENABLED`           | `true`      | 是否启用纯大模型查重路径。 |
| `PLAGIARISM_LLM_ONLY_MAX_COMPARISONS`   | `0`         | `0` = 不限制比对篇数（由快检对比范围决定）；`>0` 时最多比对该篇数。 |
| `PLAGIARISM_LLM_ONLY_MAX_CHARS_PER_DOC` | `0`         | **`<=0`：单侧正文不截断，全文送入 LLM**；`>0`：单侧最多该字符数（且不少于 500，按句边界截断）。 |
| `PLAGIARISM_LLM_ONLY_TIMEOUT_SECONDS`   | `120`       | 异步任务侧可选超时（若被调用方使用）。 |
| `PLAGIARISM_LLM_ONLY_CONCURRENCY`       | `3`         | 线程池并发比对数，代码中限制在 `1～32`。 |
| `PLAGIARISM_LLM_ONLY_MIN_INTERVAL_SECONDS` | `0.0`    | **全局**：两次实际发起 LLM 比对之间的最小间隔（秒）；`0` 表示不额外限速。 |
| `PLAGIARISM_LLM_ONLY_PAIR_CACHE_MAX`    | `500`       | 同模型同文本对的 LRU 结果缓存条数。 |

**批量互查 + `llm_only`**：每一无序对仍做 **正向、反向各一次** `run_llm_only_pipeline`（与混合互查对称），再取较高分合并展示。

---

## 七、调参建议（简要）

1. **速度优先**：减小 `PLAGIARISM_RERANKER_MAX_CANDIDATES` / `HARD_CAP`、`PLAGIARISM_RERANKER_MAX_QUERY_CHUNKS`；适当提高 `PLAGIARISM_VECTOR_MIN_FOR_RERANK` 以跳过弱相关文档的重排；保持 `PLAGIARISM_RERANKER_PAIR_CACHE_MAX` > 0 以复用跨文档相同 query-段落对。
2. **可解释性 / 少误报片段**：保持或略提高 `PLAGIARISM_EVIDENCE_MIN_FRAGMENT_LEX_DISPLAY`、`PLAGIARISM_EVIDENCE_MIN_PAIRWISE_SIM`、`PLAGIARISM_EVIDENCE_DIRECT_MIN_LEXPAIR`；必要时降低 `PLAGIARISM_EVIDENCE_RERANK_LEXICAL_BYPASS_SCORE`（更依赖字面）。
3. **指纹召回偏少**：略放宽 `PLAGIARISM_SIMHASH_THRESHOLD`（注意误报）；并确保历史库指纹与 `text_content` 已同步索引（重索引脚本）。

---

## 八、同稿 / 自身再传（近重复短路）

| 变量名 | 默认值 | 说明 |
|--------|--------|------|
| `PLAGIARISM_SELF_CHECK_SEQUENCE_RATIO` | `0.985` | 去空白后，对正文头/尾与必要时全文做 `difflib.SequenceMatcher` 比例，≥ 此值视为「同稿」，流水线对该文档**不再走向量+重排**，直接 **100%** 并给出对齐预览片段。 |
| `PLAGIARISM_SELF_CHECK_PREVIEW_CHARS` | `1200` | 短路结果中 `text1_segment` / `text2_segment` 各取前若干字符用于展示（两侧同源但解析起点可能略有差异时仍依赖 `texts_near_duplicate` 对**全文**判定）。 |

另：`calculate_similarity` 在 **Jaccard/序列相似度已很高且长度比接近 1** 时会跳过 `**1.3` 曲线，减轻「同稿被压到 0.6」的现象。片段门控 `_gate_similar_segments` 会合并 **字面相似度** 与 **前 6000 字序列比例**，避免仅靠旧字面算法误杀。

---

## 九、与主技术文档的关系

- 架构、接口路径与流水线步骤见 **`docs/系统技术文档.md`**（§2A.12.11 批量互查与 pairwise、§5.4 快检）。
- 本文档仅覆盖**参数与环境变量**；代码路径以 `app/plagiarism/pipeline.py`、`app/api/quick_check.py`、`app/core/similarity/service.py`、`app/plagiarism/reranker/service.py`、`app/core/llm_integration/client.py` 为准。

**LLM HTTP 客户端**：`LLMClient` 内共享 `httpx.AsyncClient` 按 **Python 事件循环** 分桶缓存；避免在线程池内多次 `asyncio.run` 复用已关闭循环上的客户端（`RuntimeError: Event loop is closed`）。应用退出时 `close_shared_httpx_client()` 关闭全部桶内客户端。

