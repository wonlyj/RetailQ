# 第 9 章可观测性与数据飞轮 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让维护者从自部署 Langfuse 查看每轮链路和按意图的实际 token 消耗，并把客服缺口从入池、去重、审核一路送回可检索知识库。

**Architecture:** LangGraph 保持现有路由，在构图时单点绑定追踪。对话和反馈事务留下按轮证据、原话及幂等回执，独立 worker 消费问题池。人工审核走第 3 章 SQL 与索引发布，定时与手动评估共用第 4 章冻结数据和指标。

**Tech Stack:** Python 3.12、LangGraph 1.2.20、langchain-core 1.6.13、langchain-openai 1.7.2、FastAPI 0.159.1、Pydantic 2.14.1、SQLAlchemy 2.1.6、MySQL 8.4、PyMilvus 3.0.2。Langfuse 使用经依赖解析与本机实测的正式开源服务及 Python SDK。

**Spec:** `docs/superpowers/specs/2026-12-01-ch09-observability-flywheel-design.md`，用户已批准定稿。

## Global Constraints

- 用户提供的 `ch09-ddl.sql` 是迁移依据。保留三种池来源、两个新增字段以及两张新表的精确类型、索引、外键、中文枚举和字符集。
- 图构建一次绑定 Langfuse handler，追踪留在自部署实例。按最终意图统计实际 token，保留未识别与缺用量，统计范围内单次模型调用只计一次。
- 置信度闸仍位于检索和 Agent 之间。只用第 4 章 calibration 拟合，test 用于盲测对比。保留第 6 章政策门槛的版本约束。
- 入池快照为同轮真实 Top 3。SQL NULL 表示确定未检索，空数组表示检索无结果，带状态的 JSON 对象表示历史快照部分或全部无法恢复。反馈根据持久答复 ID 定位。
- 只比较待审缺口。模型作标准化、示例回答及语义判重，人工决定是否批准并确认答案。批准后的事实由第 3 章写入和发布。
- 后端逐任务 TDD。纯 Prompt 和数据用标注样例或固定评估集。前端直接 Vibe Coding，跳过 brainstorm、TDD 和代码评审。
- 涉及第三方 API 先查 Context7 锁定版本，资料不足转官方文档或对应版本源码并记录。固定技术方案遇到实质冲突时问用户。Langfuse SDK 和服务镜像到 T7 核验后才锁定具体版本。
- 在设计定稿、计划自审和批准、每个任务完成、代码评审结论、交付收尾后现场补记 `dev-notes/ch09.md`，包括用户原话、产出、纠偏与返工。

## Review Focus

| 故障或输入 | 归属与验证 |
| --- | --- |
| 用户又问了两轮、库已重建后再给老答复点 👎 | T2 绑定历史轮次、引用和原分数，禁止拿当前结果补旧轮。 |
| 审核发布一个 FAQ 后，订单政策配置仍绑定旧哈希 | T3 在纯追加 FAQ 时保留已校准政策索引，在替换政策内容后拒绝旧校准。T6 和 T11 复核两条线上线路。 |
| 两个 worker 抢同一条请求，或读候选后审核人已驳回该项 | T5 用 MySQL 并发测试断言只计一次并重查状态。 |
| SQL 插入成功后向量发布失败或应用退出 | T6 验证重试沿原决定和 chunk 恢复，能检索后才标通过。 |
| 订单选择恢复、上游没返回用量、持续跑评估引起重复统计 | T7/T8 断言同一 trace 和各次真实 generation，保留缺量桶。T9 验证同一轮落表幂等。 |

## 文件职责与执行约定

| 任务 | 文件范围与交付 |
| --- | --- |
| T1 数据库 | `db/init/09-flywheel.sql`、`.gitattributes`、`scripts/migrate_flywheel.py`、`scripts/migrate_rag.py`、`retailq/knowledge/rag_models.py`、`retailq/flywheel/models.py`。 |
| T2 入池依据与反馈 | `retailq/flywheel/evidence.py`、`feedback.py`、`retailq/api/feedback.py`，原工作流与 FAQ 的结果持久化。 |
| T3 闸与校准 | `retailq/flywheel/confidence.py`、`scripts/calibrate_flywheel.py`、`retailq/workflow/evidence.py`、`retailq/knowledge/workflow_policy.py`、`retailq/knowledge/runtime.py`。 |
| T4 生成自评 | `retailq/workflow/agent.py`、`graph.py`、`runtime.py`、`repository.py`、`retailq/knowledge/rag_gateway.py`、`retailq/prompts/rag_answer.txt` 及应用生命周期。Prompt 有实证需要时才改。 |
| T5 去重 worker | `retailq/flywheel/queue.py`、`model.py`、`worker.py`、`scripts/flywheel.py`、两个模型 Prompt 和判重样例。 |
| T6 人工审核 | `retailq/flywheel/review.py`、`retailq/api/flywheel.py`、第 3 章批准写入及批准来源解析。 |
| T7/T8 追踪与成本 | `retailq/observability/tracing.py`、`masking.py`、`usage.py`、`scripts/langfuse_usage.py`、`compose.langfuse.yaml`、模型及节点接入点。 |
| T9 评估 | `retailq/flywheel/evaluation.py`、原评估 runner/store/report、worker 和审核后台 API。 |
| T10 前端 | `retailq/web/app.js`、应用已用的模板样式入口、`retailq/web/flywheel.html`、`flywheel.js`、`flywheel.css`。 |
| T11 交付 | `scripts/ch09_acceptance.py`、`scripts/ch09_proof.py`、`docs/ch09-manual-acceptance.md`。 |

命令中的 `python` 指仓库下 `.\.venv\Scripts\python.exe`，`pytest` 指该解释器的 `python -m pytest`。数据库回归使用本机 3307/`retailq_test`，隔离演示验收用本机 3308/`retailq_test` 和 19531 Milvus Standalone。测试用具名卷保留。每任务使用新的 `--basetemp` 和 `artifacts/verification/ch09/T<N>` 记录红绿、用例输出与命令。模型与校准结果保存 `artifacts/evals/ch09/<run-id>`，保留身份、输入、失败回执和逐题结果。现场演示采用仓库演示知识与新测试会话。

计划批准后，按选定方式提交设计、计划和阶段记录，并记下第 9 章后端评审基线。每任务末尾在已选工作区提交本任务的代码、验证方式及章节笔记。对外推送另行授权。

---

### Task 1: 原 DDL 与可续跑迁移

**Files:** 文件表 T1，另改 `tests/support/database.py`，新增 `tests/test_flywheel_schema.py`。

**Interfaces:** 既有 `LowConfidenceQuestion` 增 `retrieved_chunks: list[dict] | dict | None`、`matched_review_id: int | None`。新增 ORM `ReviewQueueItem`、`EvalRun`。`migrate_flywheel(database: Database, ddl_path: Path) -> None`，CLI `python -m scripts.migrate_flywheel --scope test|acceptance|demo` 沿用 `validate_scope`。

- [ ] 先查 SQLAlchemy 2.1.6 / MySQL 8.4 的 ENUM、JSON 与 inspection。写 `test_flywheel_ddl_matches_attachment_and_schema`，断言 DDL SHA-256 为 `e01bdef18afa89ba6d565d1f9a3442456a042b9bbd25bafa9254f57ed910a42c`，中文枚举逐值一致，`matched_review_id → review_queue.id` 是 `ON DELETE SET NULL`，JSON 的 Python None 存 SQL NULL。写 `test_migrate_resumes_and_preserves_old_pool_rows` 覆盖无第 9 章表、第一张已迁移、全部已迁移、形状错误和既有原话。用专用旧库证明第 4 章迁移仍能初始化其原始结构，且第 9 章迁移后重跑第 4 章成功。
- [ ] 运行 `pytest tests/test_flywheel_schema.py -q`，确认红例来自缺迁移或模型。
- [ ] 复制原 SQL 并防止 Git 改写字节。预读和校验现有对象，用原 SQL 的建表和复合 ALTER 按章执行，遇到中间状态核对已有对象后补齐确切缺项。串行化迁移，校验结果后退出。沿用第 4 章迁移的签名和精确验证，按已知第 4 章或第 9 章完整结构匹配低置信度池，并维持旧字段兼容。测试夹具先按章迁移再清理新旧行，FK 顺序先清问题池后清审核队列，仅在 3307 执行原测试清理。
- [ ] 重跑新用例和 `tests/test_rag_schema.py tests/test_rag_repository.py`。通过后记账并提交 `feat: add chapter nine flywheel schema and migration`。

### Task 2: 当轮快照与聊天点踩

**Files:** 文件表 T2，改 `retailq/workflow/{contracts,evidence,runtime,repository}.py`、`retailq/services/chat.py`、`retailq/knowledge/rag_repository.py`、`retailq/app.py`。新增 `tests/test_flywheel_feedback.py`。

**Interfaces:** `freeze_retrieved_chunks(result: RetrievalResult) -> list[dict]` 产出 `{chunk_id, rank, score, question, text, source}`，有序 Top 3。图状态和 `workflow_turns.payload` 用 `retrieved_chunks`。历史缺失对象形如 `{"status":"unavailable","chunks":[]}` 或 `{"status":"partial","chunks":[...]}`。 `POST /api/conversations/{conversation_id}/messages/{message_id}/feedback` 收 `{"user_id":"…","value":"down"}` 并返回持久 `pool_id`。ID 在 HTTP 中使用十进制字符串。

- [ ] 先查 FastAPI/Pydantic/SQLAlchemy 锁定版。写 `test_downvote_uses_older_turn_snapshot_after_index_change`，两轮使用不同正文和分数，评价较早答复后 `pool.raw_question == older_question` 且 `pool.retrieved_chunks == older_chunks`。写 `test_downvote_idempotent_and_owner_bound` 和 `test_separates_no_retrieval_empty_and_legacy_unknown`，覆盖并发重复、伪造 ID、未完成答复和旧 FAQ 部分回捞。
- [ ] 运行 `pytest tests/test_flywheel_feedback.py -q`，确认现有反馈入口和证据契约缺失。
- [ ] 在闸前从原排序生成快照，既有 fallback 路线也携带它。保存在现有回执及检索拒绝池行。反馈先定位有归属的答复和原始用户消息。主图将反馈 ID 写入逐轮回执，按现有 `_turn` 的轮次行再会话行顺序做锁内复核。已完成的旧路径按服务器消息边界和工具回执核对。没有逐轮回执的稳定旧轮次在理由里存答复 ID 标记并锁会话，保证重试去重。原审批和 SSE 协议保留。
- [ ] 重跑新用例和 `tests/test_workflow_evidence.py tests/test_workflow_repository.py tests/test_rag_repository.py`。通过后记账并提交 `feat: retain per-turn evidence and accept downvotes`。

### Task 3: 多信号置信度闸与标注校准

**Files:** 文件表 T3，改 `retailq/config.py`、`.env.example`。新增 `tests/test_flywheel_confidence.py`。

**Interfaces:** `EvidenceConfidencePolicy.load(path: Path, *, runtime_identity: dict) -> EvidenceConfidencePolicy`，`.evaluate(result: RetrievalResult) -> EvidenceConfidence`，结果字段 `score: float | None`、`threshold: float`、`top1: float | None`、`effective_count: int`、`margin: float | None`、`allowed: bool`、`policy_hash: str`。 `.allows(result: RetrievalResult) -> bool` 为原评估 runner 提供同一判断。 `scripts.calibrate_flywheel collect|fit|compare` 输出候选回执、校准 JSON 与同一独立 test 上的对照报告。配置 `FLYWHEEL_ENABLED` 和 `FLYWHEEL_CONFIDENCE_PATH`，第 9 章实例显式启用，既有各章启动命令继续可用。

- [ ] 先核对 Milvus 3.0.2 与项目重排适配器的实际分数。写 `test_gate_features_and_frozen_identity`，断言数值有限、候选去重、单证据 margin 缺失、空候选拒绝、阈值边界、坏身份配置报错。写 `test_policy_pin_survives_approved_faq_append_only` 及一个修改基础政策导致旧版本无效的反例。
- [ ] 运行 `pytest tests/test_flywheel_confidence.py -q`，确认缺少新策略和版本兼容。
- [ ] 原位调用新 scorer。校准从冻结 calibration 内实际出现的 rerank 分数枚举候选分数下限，并按标准答案的标注等价组覆盖 Top 10 构造充分标签。按拟合集最小值和最大值把 Top1、margin 裁剪到 0–1，常量维贡献取 0。计数取 `effective_count / 10`。无第二候选时 margin 贡献取 0，审计字段仍为 null。遍历正整数权重和为 10 的组合，并用样本分数边界搜索判定阈值。选平衡准确率最高的组合，同分优先保留充分题，再用固定字典序解决同分。绑定标注、实际分数、代码、查询模型及基础语料身份。只有新增经第 3 章核验的 FAQ 时，纯知识线可读取新索引，旧政策线仍读取与原配置严格匹配的已发布快照。版本缺失或基础变动以现有明确错误失败。
- [ ] 用 `pytest tests/test_flywheel_confidence.py tests/test_workflow_evidence.py tests/test_router_retrieval.py -q` 跑绿。然后执行 `python -m scripts.calibrate_flywheel collect --split calibration --output <cal-dir>`、`fit --checkpoint <cal-dir>/checkpoint.json --output <policy.json>`、`collect --split test --output <test-dir>`、`compare --checkpoint <test-dir>/checkpoint.json --policy <policy.json> --output <comparison.json>`。依据逐题表核验分割、误拒及漏放。不得从 test 回改阈值。
- [ ] 记账并提交 `feat: calibrate multifeature evidence confidence`。

### Task 4: 主 LangGraph 知识答复自评

**Files:** 文件表 T4，保留 `retailq/knowledge/answer.py` 的结构化校验。新增 `tests/test_flywheel_self_check.py`。

**Interfaces:** 原 `OpenAIRAGGateway.answer(bundle)` 继续返回 `RAGDecision`。主图调用 `answer_with_usage(bundle: EvidenceBundle, *, max_tokens: int) -> tuple[RAGDecision, UsageCharge | None]`。图到落库的新字段为 `knowledge_refusal_reason: str | None`，有值且属于知识线路时落 `self_check`。

- [ ] 查 LangChain、LangChain OpenAI、LangGraph 的结构化输出和 usage_metadata。写 `test_generation_abstention_falls_back_and_persists_original_evidence`，测试通过检索闸后模型给出 `useful=false`。断言 SSE 只收到兜底、池 source 为 self_check、保存的是原始候选快照，重放只产生一次。写 `test_invalid_structured_answer_does_not_masquerade_as_abstention`，覆盖模型格式错误和原有政策、工具、工单线路。
- [ ] 运行 `pytest tests/test_flywheel_self_check.py -q`，确认现有主图还缺自评。
- [ ] 重用第 4 章结构化生成 Prompt 与相同的引文编号、校验和 fallback。先保留整份模型结果，验证后沿原 SSE 输出，预算与用量计入现有 ledger。知识入池沿 T2 事务落地。业务和有副作用的路径保持现有生成和恢复语义。
- [ ] 重跑新用例和 `tests/test_rag_answer.py tests/test_workflow_chat.py tests/test_tool_chat.py tests/test_ticket_interrupt.py`。对 `evals/ch04_prompt_checks.jsonl` 做 Prompt 前后比对，保留 evidence 不足、否定条件、可答且带引用的判定。修改 Prompt 时用完整标注样例重跑。通过后记账并提交 `feat: connect knowledge self-check to the flywheel`。

### Task 5: 标准化、语义查重与轮询

**Files:** 文件表 T5，新增 `retailq/prompts/flywheel_normalize.txt`、`flywheel_dedup.txt`、`evals/ch09_flywheel_cases.jsonl` 和 `tests/test_flywheel_queue.py`。

**Interfaces:** `async normalize(question: str, retrieved_chunks: list[dict]) -> NormalizedGap`，字段 `question: str`、`suggested_answer: str`。`async match(question: str, candidates: tuple[PendingGap, ...]) -> int | None`，`PendingGap(review_id: int, question: str)`。`async process_batch(*, limit: int) -> BatchResult`，返回 `processed`、`merged`、`created`、`failed`。 `python -m scripts.flywheel process --limit 20` 和 `python -m scripts.flywheel worker`。

- [ ] 查模型结构化输出和 MySQL 会话锁。写 `test_two_workers_apply_one_pool_row_once`、`test_rechecks_matched_row_after_review_change`，断言每个 pool ID 只写一次 matched_review_id、归并后 occurrence_count 正确、审核已驳回则重选。覆盖坏 ID、失联、同进程重启和旧池行。
- [ ] 运行 `pytest tests/test_flywheel_queue.py -q`，确认缺 worker 和归并事务。
- [ ] 用固定命名锁串行处理候选比对与归并，SQL 行锁限于最终事务。按稳定 ID 顺序分页读取所有待审候选，遇到明确匹配按稳定先后归并。历史快照只传真实已恢复的片段，缺失时传空片段列表。模型临时失败的源记录保留未处理并允许后续条目继续。一轮按 keyset 前移，下一次扫描再重试失败，避免前几条一直挡住后续问题。标准化建议标记为待核对。实际批准始终人工执行。
- [ ] 跑绿并验证 Prompt 标注样例。样例至少覆盖口语近义应合并、差一个型号/否定/适用条件不合并、示例答案无证据时的明确保留。CLI `python -m scripts.flywheel validate-prompts --cases evals/ch09_flywheel_cases.jsonl --output <new-run-dir>` 保留逐条判定和返工。通过后记账并提交 `feat: normalize and merge pending knowledge gaps`。

### Task 6: 待审接口与第 3 章知识发布

**Files:** 文件表 T6，主要复用 `retailq/knowledge/{review_repository,review_store,review_application,corpus_import,indexing}.py` 的写入、回执核验和发布能力。新增 `tests/test_flywheel_review.py`。

**Interfaces:** `GET /api/flywheel/reviews?status=pending&offset=0&limit=20`、`GET /api/flywheel/reviews/{id}`、`POST /api/flywheel/reviews/{id}/decision`。写入 JSON `{"decision":"approve","approved_answer":"…","category":"…"}` 或 `{"decision":"reject"}`。中文状态沿用 DDL。详情包含 `sources`、`publication_state` 和已发布时的 `chunk_id`。 `ReviewPublisher.publish(review_id: int, approved_answer: str, category: str) -> int` 幂等返回已有或新发布的 chunk。

- [ ] 查 FastAPI route_class、SQLAlchemy 事务和现有 Milvus 发布接口。写 `test_approve_retries_one_sql_chunk_after_vector_failure`，断言发布前 SQL 有一条精确核准原文、状态仍待审，重启继续用同一 chunk，能在有效索引检出才标通过。写 `test_review_detail_exposes_each_linked_occurrence`、`test_review_access_and_conflicting_decisions`，覆盖远端访问、重复及冲突原文、驳回无索引写入。
- [ ] 运行 `pytest tests/test_flywheel_review.py -q`，确认接口或发布能力缺失。
- [ ] 采用现有 `ConsoleRoute` 与 no-store。以 review ID 为稳定操作标识，在第 3 章持久审核目录绑定批准内容及指纹，核验 SQL 和现有 `publish_approved` 回执。抽出第 3 章已有 FAQ SQL 写入的共享接缝。Flywheel 用真实池行作来源，以该 review ID 派生的 `飞轮审核 / <review_id>` 作为 chunk 溯源。持有 review 级互斥时以溯源和内容指纹查回已提交 SQL 行。缺失则调用共享写入，重复或指纹不同则明确报冲突。让批准来源解析器验证该来源后走相同的发布入口。驳回仅改审核状态。API 明确区分发布中、失败可恢复和发布成功。
- [ ] 跑绿并执行 `pytest tests/test_review_application.py tests/test_review_recovery.py tests/test_index_publication.py -q`。在 Standalone 验证一次新增 FAQ 可被线上知识图检索、已校准政策线仍可用。通过后记账并提交 `feat: publish approved flywheel answers through knowledge review`。

### Task 7: 自部署 Langfuse 完整追踪

**Files:** 文件表 T7/T8 中的 tracing、masking 与 Compose，改 `requirements*.{in,lock}`、`.env.example`、`retailq/app.py`、`retailq/gateway.py`、`retailq/workflow/{graph,service,runtime}.py`、检索和工具执行适配点。新增 `tests/test_flywheel_tracing.py`。

**Interfaces:** `TraceRuntime.from_settings(settings) -> TraceRuntime`，`.callbacks` 是构图配置的 handler 序列，`.turn(turn_id, *, conversation_id, phase)` 是实际图生产任务的 trace scope，`.intent(intent, confidence)` 更新该轮标签，`.aclose()` flush。普通节点、模型、工具、检索通过同一 trace scope 归属。 `LANGFUSE_BASE_URL`、`LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY`。

- [ ] 查 Langfuse SDK/服务器兼容矩阵、LangChain callbacks 和流式 usage、LangGraph 1.2.20 本地行为。写 `test_graph_one_trace_across_pause_resume_and_parallel_turns`，断言无重复 callback、trace ID 不串轮、每次模型调用一条 generation，模型、工具、检索和节点的父子关系、耗时符合真实执行。写 `test_redacts_trace_data_and_does_not_interrupt_chat_on_export_failure`，覆盖 prompt 和手工观察项、错误路径、图外关闭和缺用量。
- [ ] 运行 `pytest tests/test_flywheel_tracing.py -q`，确认缺配置或无观测输出。
- [ ] 解析并锁定 SDK 和自部署 OSS 服务镜像。Compose 分开运行并仅暴露所需本地端口。进程生命周期建立 handler，构建主图时调用一次 `compile(...).with_config(...)`。scope 放入真正消费 `astream` 的生产任务，按持久 turn ID 派生 trace ID；恢复进入同一树的独立执行段。补未被捕获的线程检索和工具执行，清理重复观察项。共享遮盖函数同时覆盖图与手工观察项，启用配置校验，禁止 Langfuse Cloud 与默认目的地。实测流式上游支持后请求 usage，缺失计覆盖率。
- [ ] 跑绿、执行 `python -m pip check` 和 `docker compose -f compose.langfuse.yaml config --quiet`。在本机实例抓取知识、业务、闲聊和恢复四类原始 trace，核验 UI、父子 ID、prompt/工具/检索与上游 token 对账。通过后记账并提交 `feat: trace chat turns in self-hosted Langfuse`。

### Task 8: 按最终意图汇总 token

**Files:** 新增 `retailq/observability/usage.py`、`scripts/langfuse_usage.py`、`tests/test_flywheel_usage.py`。

**Interfaces:** `summarize_intent_usage(traces: Iterable[TraceIntent], generations: Iterable[GenerationUsage]) -> list[IntentUsage]`。每行含 `intent`、`requests`、`generations`、`input_tokens`、`output_tokens`、`total_tokens`、`missing_usage`。 `python -m scripts.langfuse_usage --since <ISO8601> --until <ISO8601> --output <usage.json>`。

- [ ] 查已锁定自部署服务的 OSS API、分页与 token 字段。写 `test_usage_uses_final_intent_for_preclassification_calls` 和 `test_usage_handles_duplicates_partial_and_unclassified`，包含跨页重复、延迟 tag、恢复及没返回 usage 的实际 generation。断言同一 ID 只计一次，总量按上游 total 或成对输入输出计算。
- [ ] 运行 `pytest tests/test_flywheel_usage.py -q`，确认缺聚合功能。
- [ ] 用自部署 OSS 接口按 trace ID 关联最终意图与实际 generation。以首请求时间限定区间并读全该区间 trace 的恢复段。使用已验证的分页，输出精确范围及缺量桶。后台评估或归并 scope 用 trace 类型筛出。不得用预算估算填补 token。
- [ ] 跑绿，并用 T7 采集的多意图请求对账统计文件。通过后记账并提交 `feat: report actual model token usage by intent`。

### Task 9: 两种触发共用评估与趋势

**Files:** 文件表 T9，改 `retailq/config.py`、`.env.example`，新增 `tests/test_flywheel_evaluation.py`。

**Interfaces:** `async run_evaluation(*, triggered_by: Literal['定时','手动'], run_key: str, output: Path) -> EvalRun`，`evaluation_due(last_scheduled_at, now, interval) -> bool`。手动命令 `python -m scripts.flywheel evaluate --output <new-run-dir>` 与 worker 使用同一入口。 `GET /api/flywheel/evaluations?limit=30` 按时间返回指标、分母、运行身份和与上轮的变化。

- [ ] 查库接口并复核第 4 章 runner 和 report。写 `test_completed_eval_runs_once_under_retries`、`test_two_runs_preserve_denominators_and_nulls`、`test_new_publication_does_not_change_running_snapshot`。断言半轮失败无趋势行，成功重跑同 key 只一行，两种触发方式各一条，空分母 null。短间隔时钟夹具验证重启后超期只补一次。
- [ ] 运行 `pytest tests/test_flywheel_evaluation.py -q`，确认缺运行入口与持久结果。
- [ ] 复用 runner/store/report，增加兼容的单策略运行配置，保留原多策略默认行为。使用 T3 真闸、T4 生成契约及 ch04 映射和 judge，后台无问题池副作用。固定 Milvus 集合、策略、标注与模型，完整成功后以数据库互斥做 run_key 归档。worker 中评估与短周期归并允许独立推进，定时默认 24 小时。趋势给 Recall@1/3/5/10、MRR@10、Faithfulness、分母、作答/拒答与版本分界。有不兼容口径时变化值为 null。
- [ ] 跑绿并执行 `pytest tests/test_rag_metrics.py tests/test_rag_eval_store.py tests/test_rag_evaluation.py tests/test_rag_eval_cli.py -q`。两轮真实评估留到 T11 整体收据采集。通过后记账并提交 `feat: persist scheduled and manual RAG evaluation trends`。

### Task 10: 前端 Vibe Coding

**Files:** 文件表 T10。用 `retailq/app.py` 的同源页面路由将 `/flywheel` 接到后台页面。使用本章 API 与现有聊天和知识后台样式。

- [ ] 用户点 👎 时从完整助手消息取服务端 ID，等待后台成功后点亮。失败时给出可重试状态。历史对话能对准确答复反馈，👍 沿用已有显示。
- [ ] 待审后台默认展示待审，显示标准问法、次数、示例答案。详情展开用户原话、三种来源、片段原文与分数，显示空检索和历史缺失的区别。通过时可输入核准答案和分类，驳回仅改状态。使用安全文本渲染。发布中保留状态和重试，收到服务端已完成再显示已生效。
- [ ] 趋势页面按时间展示三组指标和两轮差值，下降可直接看见，标明分母和语料身份。测试主要浏览器视口、返回刷新、加载错误与空数据。使用浏览器正常操作和 `node --check` 核查，记录已实际观察到的界面。
- [ ] 记账并提交 `feat: show flywheel review and evaluation in the console`。

### Task 11: 端到端收据、代码评审与交付

**Files:** 文件表 T11、`tests/test_ch09_proof.py`、`dev-notes/ch09.md`。

- [ ] 先给证明器写会失败的输入。 `test_ch09_proof_rejects_mismatched_turn_and_eval_receipts` 断言错轮快照、只通过 SQL 的发布、漏用量字段、两份同轮评估报告和缺真实 trace 树均无法通过。运行 `pytest tests/test_ch09_proof.py -q` 确认红例，补证明器并跑绿。
- [ ] 用 `python -m scripts.ch09_acceptance --output <acceptance-dir>` 采集原始 HTTP/SSE、池及归并 SQL、Milvus 生效回执、Langfuse 树与真实 token、两轮评估完整报告。通过陌生知识兜底、人工审核发布、同题重问有引文、较早答复 👎 保留原快照、意图消耗和趋势六项。其中评估一轮手动和一轮经过定时路径，均跑 `evals/ch04_cases.jsonl` 的 80 条 test 样本。保存开启、关闭追踪与两种路由的回归证据。执行 `python -m scripts.ch09_proof <acceptance-dir>` 并检查独立证据齐全。
- [ ] 调用 Superpowers 的代码评审技能，对本章产品后端按规格和仓库标准评审，排除前端实现。记评审结论、具体修复及复跑，覆盖部署配置和迁移。后端回归在隔离依赖上跑 `pytest -q`，保留真实结果。如有跳过说明原因和补跑情况。
- [ ] 写 `docs/ch09-manual-acceptance.md`，覆盖自部署 Compose、迁移、校准、客服服务、worker、手动评估、按意图用量以及完整的浏览器演示命令。逐项核对步骤和实际运行回执。按实际执行方式完成 finish 与当场笔记，再交付命令、测试结论和开发记录。提交 `docs: deliver verified chapter nine flywheel demonstrations`。
