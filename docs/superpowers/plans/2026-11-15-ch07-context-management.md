# 第七章当前会话上下文管理 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在同一会话中以完整持久历史、三层模型上下文和异步追加摘要保持记忆，并让用户从侧栏切回任意旧会话继续聊。

**Architecture:** 沿用现有 LangGraph 图与 AsyncSqliteSaver，messages reducer 只累积原始消息；独立 ContextManager 生成模型投影。MySQL 双锚点划分三层，摘要后台按冻结批次生成、CAS 追加，工具回执迁往现有工作流审计；前端通过两个只读接口回载原文。

**Tech Stack:** Python 3.12、FastAPI 0.159.1、SQLAlchemy 2.1.6、MySQL 8.4、LangGraph 1.2.20、langgraph-checkpoint-sqlite 3.1.3、langchain-core 1.6.13、langchain-openai 1.7.2、Pydantic Settings 2.16.1、现有原生 JS/CSS。

**Spec:** `docs/superpowers/specs/2026-11-15-ch07-context-management-design.md`（2026-11-15 用户明确批准）。

**Status:** 2026-11-16 按用户“保持范围，明确列两项语义未过”的最终裁定完成实施和finish；两项FAIL保留，GUI未反馈不记通过。最初于2026-11-15确认计划、选择Native逐任务实施，桌面Markdown人工指南已按授权交付。具体真实成绩与限制见docs/ch07-evaluation.md，不将过程完成等同语义或GUI全项通过。

## Global Constraints

- 只管当前会话，不跨会话、不存用户画像；不做历史语义检索或主题重要度选择。
- 固定采用 LangGraph add_messages + checkpoint、LangChain trim_messages、MySQL；遇到方案矛盾停下向用户裁定，不自行换栈。
- 正文优先于桌面旧 DDL；新建独立 conversation_summaries，conversations 只加 summary_upto_msg_id / layer1_from_msg_id；保留桌面原附件。
- 完整 State / SQL 原文与模型投影分离；层 1 一字不压，层 2 用户原文不动、客服前 60 个 Unicode 字符、工具大结果一行标识；旧摘要不重写或递归合并。
- 默认 MODEL_CONTEXT_WINDOW=131072，实际模型须支持；演示 18000/2000/2000/3/1200/5 对应初始 H/L1/L2=5650/3954/1695，含 1 token 保守边界余量。
- 新工具结果不落 messages；旧历史只兼容读取，不迁移删除。原退款/工单确认、幂等、未知结果核查及订单暂停恢复必须继续成立。
- 主力静态 system 与工具定义在决策/答复及不同轮次保持一致；摘要/证据合成一条当前问题后的资料消息，不新增摘要 system。
- 原样 model_ctx / history_ctx 写 log/app.log，闲聊也有 history_ctx；后台 trigger/start/done/skip/fail 带边界和耗时。不记密钥或 reasoning_content。
- 每个阶段当场追记 dev-notes/ch07.md 的四项，不在最后补历史；代码走 TDD，纯 Prompt/数据走冻结标注评估。
- 涉及具体库/API 先查 Context7，核对项目锁定版本；不足时转官方文档并记来源。不得把其他供应商示例当当前上游行为。
- 本地 main、Native 执行；不额外开分支、不推送、不建 PR。不删除任何 MySQL/Milvus 具名卷，不清空演示库或用户会话。

## Review Focus

1. **摘要后的旧退款按钮后来执行**：下一轮必须读到新工单状态，旧摘要 hash 不变、同回执只出现一次；T3/T7 的 late-receipt 集成反例覆盖。
2. **后台变慢、并发新轮和进程退出**：当前轮不等待摘要，CAS 不越界，重启可重触发，失败不冒充覆盖；T5/T7 事件门闩、双 worker 和重启测试覆盖。
3. **旧 checkpoint 与 SQL 分歧、完整轮中途终止**：升级只补一次原文，当前轮不被摘要，恢复不重复加消息或执行动作；T4 的 legacy/incomplete/resume 测试覆盖。
4. **长中文、巨大工具 JSON、证据包装及摘要越攒越多**：统一计数、实际 wire 守预算，不靠调低估算或丢来源凑数；T1/T5/T6 的长输入、工具 cap、摘要增长测试覆盖。
5. **切换响应乱序、服务端列表失败或历史超 200 条**：不串会话、不截原文、列表失败仍能聊，旧动作状态先核查；T8/T9 的所有权、长度和前端竞态测试覆盖。

---

## 执行约定、文件职责与依赖

这是一个联动交付，不能把 State、审计和模型输入各做成独立项目。T1→T2→T3→T4→T5→T6→T7→T8→T9→T10 顺序执行；相邻任务通过下述类型/方法衔接，每个任务单独红绿、即时记笔记并本地提交。一次最终独立全章代码 review，不为每个小步骤反复派 reviewer；如发现 Important/Critical，作者修复后跑相关验证，用户另有裁定则如实保留。

新增 `retailq/conversation_context/`：`contracts.py`（纯数据契约）、`tokens.py`（统一估算/预算）、`models.py`（摘要映射）、`repository.py`（边界/摘要事务）、`audit.py`（回执兼容/晚到事件）、`history.py`（完整历史恢复）、`projection.py`（规则分层）、`manager.py`（请求级协调）、`composition.py`（实际调用装配）、`logging.py`（上下文日志）、`summarization.py`（摘要输出契约/提示构造）、`worker.py`（后台生命周期）。这是职责拆分，不把原 retailq/context.py 或大 repository 全面重构。

PowerShell 从 `D:\AI-Agent\RetailQ` 执行，解释器固定 `.\.venv\Scripts\python.exe`。红/绿与文档证据存 `artifacts/verification/ch07/T<N>/`；真实外呼使用全新目录，保存 source SHA / 数据 SHA / 配置快照（脱密）/ 原输出 / 作者语义标注，不覆盖失败报告。测试夹具只允许复用既有本机 3307/retailq_test；测试会清理此专用测试库，绝不对 3306 或 3308 执行 reset。真实验收用显式 scope=acceptance 的 3308/retailq_test、独立 checkpoint 与演示用户，只创建本章数据，不清库。

### 公共数据契约（由所属任务实际定义）

| 类型，定义在 contracts.py | 关键字段 / 归属 |
|---|---|
| ContextBudget（T1） | window_tokens, history_tokens, layer1_tokens, layer2_tokens, steady_turn_tokens, breakdown: dict[str,int] |
| SummarySegment（T2） | segment_no, from_msg_id, upto_msg_id, content, input_tokens_estimate, output_tokens_estimate |
| ContextTurn（T4） | turn_id, user_message_id, final_message_id: int或None, messages: tuple[AnyMessage,...], status, action_event_ids: tuple[str,...] |
| ActionReceiptEvent（T3） | event_id, action_id, occurred_at, payload, bound_user_message_id |
| ContextSnapshot（T2/T4） | conversation_id, user_id, summary_upto_msg_id, layer1_from_msg_id, summaries: tuple[SummarySegment,...], turns: tuple[ContextTurn,...] |
| SummaryBatch（T5） | batch_id, conversation_id, user_id, expected_summary_upto_msg_id, from_msg_id, upto_msg_id, captured_layer1_from_msg_id, messages, prior_summaries, input_tokens_estimate |
| ContextProjection（T5） | snapshot_id, budget, summaries, layer2_messages, layer1_messages, current_messages, pending_omitted: tuple[tuple[int,int],...], summary_batch: SummaryBatch或None |
| InvocationContext（T6） | messages: tuple[AnyMessage,...], tool_schemas: tuple[dict,...], input_tokens_estimate, stage, snapshot_id, metadata |
| SummaryResult（T7） | content: str（空串表示无新增事实）, input_tokens_estimate, output_tokens_estimate |

同一字段跨任务保持同名；所有消息派生用 copy，不原地改 BaseMessage。ContextSnapshot 从库读取时 turns 可为空，T4 用完整 State/恢复结果填充；同一个请求只捕获一次历史快照供消解和意图共用。

### Task 1: 统一 token 估算、配置别名与窗口预算

**Files:** Create `retailq/conversation_context/__init__.py`, `contracts.py`, `tokens.py`, `tests/test_context_budget.py`, `scripts/calibrate_context_tokens.py`, `evals/ch07_token_samples.jsonl`; Modify `retailq/config.py`, `retailq/context.py`, `.env.example`, `tests/conftest.py`。

**Interfaces:** `TokenEstimator(settings).text(value: str) -> int`、`.messages(messages, tool_schemas=()) -> int`；`calculate_budget(settings, *, static_prefix_tokens: int, summary_tokens: int = 0) -> ContextBudget`；`validate_context_budget(budget: ContextBudget) -> None`（不足抛 context_budget_insufficient，文案含“上下文预算不足”）。原 `estimate_tokens(messages, *, settings=None)` 作为统一估算器的兼容入口，旧调用签名可继续使用，新运行时必须传实际 settings。

- [x] **Step 1 — 查文档并写红测试。** 先核对 Pydantic Settings AliasChoices 的源优先级/本地 2.16.1 行为。新环境名优先于同一来源的旧名：MODEL_CONTEXT_WINDOW→context_window_tokens（旧 CONTEXT_WINDOW_TOKENS），MAX_AGENT_STEPS→workflow_max_tool_steps（旧 WORKFLOW_MAX_TOOL_STEPS），RERANK_TOP_K→knowledge_top_k（旧 KNOWLEDGE_TOP_K）；构造参数旧字段仍有效。测试无 .env 默认为 window=131072/output=2000/input=2000/steps=3/result=1200/topk=5/safety=300；固定预留 static=2500/evidence_per_chunk=200/summary=500/call=150/keep_turns=20/中文1.5/ASCII每3字。断言：

```python
b = calculate_budget(demo_settings, static_prefix_tokens=2400)
assert (b.history_tokens, b.layer1_tokens, b.layer2_tokens) == (5650, 3954, 1695)
assert b.steady_turn_tokens == 5350
assert calculate_budget(demo_settings, static_prefix_tokens=2600).history_tokens == 5550
assert calculate_budget(demo_settings, static_prefix_tokens=2400, summary_tokens=700).history_tokens == 5450
# 8192 自检不足；混合中文/数字/JSON、tool schema/call id/role 包装均计数。
```

- [x] **Step 2 — 跑红。** `.\.venv\Scripts\python.exe -m pytest tests/test_context_budget.py -q`；预期新预算/别名断言失败，记录实际失败，不把外部数据库故障算红。
- [x] **Step 3 — 实现预算与输入估算。** 配置均可调整，H/L1/L2 按设计公式计算，不能存成常量；startup 检查放运行时而不是让所有旧模块构造 Settings 就崩。兼容入口计数正文与完整协议结构，同一个 settings 用同一个计数口径。把新增环境名加入测试 clean_environment；不修改未授权的密钥或模型。
- [x] **Step 4 — 跑绿并校准。** 上述测试及 `tests/test_context.py tests/test_tool_context.py tests/test_workflow_budget.py` 通过。冻结至少 16 个纯合成中文/ASCII/订单号/JSON/工具配对样例；实现 `python -m scripts.calibrate_context_tokens --output <new-dir>`，沿用已配置聊天上游，只发该固定合成数据，记录 usage 与估算，缺 usage 标未验证。调中文系数时同步重算固定开销、稳态和峰值，最终演示目标仍须成立；如实际前缀或上游支持与已批准预算矛盾，停下报证据，不改技术或隐瞒成本。实际模型窗口容量查供应商官方说明，无法确认则明确限制。
- [x] **Step 5 — 追记与提交。** 笔记写红绿、校准偏差及未知项；仅 stage 本任务文件与 dev-notes/ch07.md，提交 `feat: derive conversation context budgets from model window`。

### Task 2: 双锚点、独立摘要表与事务仓储

**Files:** Create `db/init/07-context.sql`, `scripts/migrate_context.py`, `retailq/conversation_context/models.py`, `repository.py`, `tests/test_context_migration.py`, `tests/test_context_repository.py`; Modify `retailq/models.py`, `contracts.py`, `tests/conftest.py`, `tests/support/database.py`。

**Interfaces:** `migrate_context(database: Database, ddl_path: Path) -> None`；`ContextRepository(database).load_snapshot(cid: int, user_id: str) -> ContextSnapshot`；`.advance_layer1(cid, user_id, *, expected_from: int|None, new_from: int) -> bool`；`.append_summary(batch: SummaryBatch, result: SummaryResult) -> SummarySegment|None`。T2 以 contracts 数据对象测试 append_summary，不依赖 T7 网关。`load_snapshot` 返回边界/段落，turns 由 T4 补齐。

- [x] **Step 1 — 写隔离 MySQL 红测试。** 新表列/外键/两个唯一键与设计逐项相同；两列均 unsigned nullable；重复迁移保留原文、工单、边界及摘要。只允许 scope=test/acceptance/demo 对应既有本机端口与库。构造 1→10 的已完成轮次，覆盖从 NULL 到 7、禁止倒退/他人 ID/非 user 起点/切断轮次，摘要 CAS 首次成功、重复或旧 expected 返回 None，内容/边界同事务。并发插入同覆盖终点最多一段。
- [x] **Step 2 — 跑红。** `.\.venv\Scripts\python.exe -m pytest tests/test_context_migration.py tests/test_context_repository.py -q`；依照现有夹具只重置 3307 测试库。服务未启动则用原 compose `up -d --wait mysql`，保留具名卷。
- [x] **Step 3 — 实现显式迁移与仓储。** SQL 列/表依设计，迁移用 inspector 检测已存在元素、验证类型/索引/FK；MySQL DDL 会隐式提交，必须先做冲突预检，运行中失败可重入，不能声称整个 DDL 可事务回滚。如果发现旧附件 summary 列有非空内容，不擅自解读为分段摘要，停止并报告兼容矛盾。锁 conversations 后再锁本轮/摘要行，后续任务采用同一锁次序；SQL 不跨模型请求。`append_summary` 验证已完成连续批次、捕获终点早于当前 L1、旧 summary_upto 未变，再原子追加/推进。初始化层1锚点时兼容 NULL 的“首轮”语义。
- [x] **Step 4 — 跑绿及非破坏验证。** 上述两文件 PASS，升级 `tests/support/database.py` 仅在隔离库先删 conversation_summaries 再删 conversations；conftest 注册新映射。实际跑迁移两次，原文/工单/段落计数及 hash 不变，错误 scope 零写入。对非空旧列的测试只断言明确错误，不自动转换。
- [x] **Step 5 — 追记与提交。** 记录桌面附件 SHA（只读）、新 DDL SHA、目标 scope 和真实迁移结果；提交 `feat: persist conversation context anchors and summary segments`。

### Task 3: 工具回执审计替代消息行，兼容旧按钮与晚到事实

**Files:** Create `retailq/conversation_context/audit.py`, `tests/test_context_tool_audit.py`, `tests/test_context_action_events.py`; Modify `contracts.py`, `retailq/workflow/repository.py`, `retailq/repositories.py`, `retailq/tools/runtime.py`, `retailq/workflow/actions.py`, `retailq/workflow/refunds.py`（仅需要适配的调用点）、`tests/test_workflow_actions.py`, `tests/test_router_refunds.py`。

**Interfaces:** `ReceiptAudit(database).load(cid, user_id, call_id: str) -> dict|None`；`.create_ticket(cid, user_id, action_id, description, ticket_type, call_id) -> dict`（ticket 与 durable result 同事务）；`.bind_late_events(session, *, cid, user_id, target_turn_id, target_user_message_id) -> tuple[ActionReceiptEvent,...]`（调用者已锁会话）。WorkflowRepository 现有 record_tool_request / record_tool_result / load_tool_outcome 方法名保留，新记录用 call_id 身份，不再要求返回新的 Message.id；修改所有调用方和测试，不留伪 ID。普通只读请求/结果存 turn.payload 的 tool_requests / tool_results；用户动作请求参数存源 turn.payload 的 action_requests，结果存 WorkflowAction.result，事件绑定存后续 turn.payload 的 action_events。

- [x] **Step 1 — 写红测试。** 新只读工具、成功工单、失败/超时后核查各路径，`messages WHERE role='tool'` 数量不增长，tool-only assistant 消息也不新增；回执按 call_id 幂等，改参数/改结果冲突。旧 request_message_id / tool 行仍可读。同一动作重放只一张票、事务提交后服务崩溃仍能 reconcile。构造已摘要源轮晚点击按钮，下一轮绑定一次已完成事件；先 unknown 后 completed 是两个可识别状态版本，最终成功不能被旧 unknown 覆盖。
- [x] **Step 2 — 跑红。** `.\.venv\Scripts\python.exe -m pytest tests/test_context_tool_audit.py tests/test_context_action_events.py tests/test_workflow_actions.py tests/test_router_refunds.py -q`。
- [x] **Step 3 — 实现审计与兼容。** 新动作 request_message_id 可为 NULL，以 action_id/call_id 查询审计；补回执持久化必须与 ticket 创建同事务，不能只在外层 settle_action 中记录后宣称可恢复。动作完整 ok/error envelope 存源 turn.payload.action_tool_results[call_id]，WorkflowAction.result 保持现有成功 data 的公开语义；ReceiptAudit.load 同时查 tool_results/action_tool_results，最后兼容旧 messages。ToolRegistry 后台 shield/drain 的失败/未知回执也走审计，禁止兜回 append_message(role=tool)。start_turn 在创建新用户消息/turn 后、事务提交前绑定已发生且未绑定事件，持久扫描已绑定 event_id，不能依赖内存。新消息服务不启用旧 ChatService 兜底；若旧服务仍被测试/端点调用，拒绝新增工具回执行，明确走工作流要求，保留旧数据只读与 extraction 非聊天能力。
- [x] **Step 4 — 跑绿和恢复回归。** 上述测试 PASS，再跑 `tests/test_router_resume.py tests/test_router_pending.py tests/test_workflow_repository.py tests/test_workflow_sources.py`。断言日志/HTTP 成功不替代实际票据唯一计数；action/turn/会话锁顺序一致，新起轮与延迟回执不会互相死锁。失败票据核查能确认 durable result，不能重复执行。
- [x] **Step 5 — 追记与提交。** 记录去掉消息行后依赖适配清单、旧数据兼容证据和晚到绑定结果；提交 `refactor: persist tool receipts in workflow audit`。

### Task 4: 完整 State reducer、稳定消息 ID 与旧 checkpoint 升级

**Files:** Create `retailq/conversation_context/history.py`, `tests/test_context_state.py`, `tests/test_context_upgrade.py`; Modify `contracts.py`, `retailq/workflow/contracts.py`, `runtime.py`, `graph.py`, `service.py`, `agent.py`, `order_steps.py`, `query_processing.py`, `evidence.py`, `tests/test_workflow_recovery.py`。

**Interfaces:** `HistoryLoader(workflow_repository, chat_repository).load(cid, user_id, *, before_message_id: int|None=None) -> tuple[ContextTurn,...]`；`recover_messages(turns) -> tuple[AnyMessage,...]`；`current_turn_messages(state) -> tuple[AnyMessage,...]`（按当前 user_message_id 与稳定 ID 定位，不按最后 human）；`WorkflowRuntime.rebase(turn, history: tuple[ContextTurn,...]) -> dict`。WorkflowState 增加 context_schema_version=7、context_snapshot、context_projection（JSON 可序列化快照）、当前 event_ids；messages Annotated[list[AnyMessage],add_messages]。

- [x] **Step 1 — 写红测试。** 实际小 StateGraph+SQLite 连续两轮：State 持有原始两 user/两答复/工具 pair，没有 system/证据/消解文本；节点 patch.messages 只含增量，相同稳定 ID 重放不重复。SQL `message:{id}`、工具 `turn:{turn_id}:call:{call_id}` / `turn:{turn_id}:result:{call_id}`，事件 `event:{event_id}`。旧 checkpoint 只有被裁列表，升级从 SQL/审计一次补全；再次 rebase 不重复，恢复保持原 interrupt / ledger / 活动时间。未完成用户轮/length/取消不伪造完整答复，旧角色图不完整不让其他正常轮消失。
- [x] **Step 2 — 跑红。** `.\.venv\Scripts\python.exe -m pytest tests/test_context_state.py tests/test_context_upgrade.py tests/test_workflow_recovery.py -q`；其中至少一项实际跨 saver 关闭/重开，不能只测 list 合并函数。
- [x] **Step 3 — 实现完整历史通路。** 查 Context7 的 add_messages / aupdate_state / resume 语义；正常新轮输入只新增 raw HumanMessage 和该轮已绑定事件。升级时用持久消息 ID 对齐完整原文；旧 compact 的随机 ID 不能混入为重复历史，限定一次升级用已查官方且本地1.2.20存在的 Overwrite(value=完整恢复消息) 重建该 thread 的 messages，保留其他 interrupt/账本字段，不用 RemoveMessage，不把此升级入口用于日常裁剪。若旧 checkpoint 正在暂停，先保持恢复路径、在安全终态后升级，不在等待订单中替换历史图。所有已结束答复由 log/finalize 节点 append 带 SQL ID 的 AIMessage，闲聊/投诉/fallback/limited 同样处理。QuerySteps.resolve 仅写 resolved_question；EvidenceSteps 只写 evidence，Agent 不再向完整 State 塞人设或资料块。本任务到T6之间用独立 model_messages 字段承接旧 prepare_tool_chat 的紧凑模型输入（及本轮工具/检索追加），所有旧模型调用改读该字段，完整 messages 不发上游；这是保持中间提交可运行的适配，T6切换统一装配后删除此字段与旧调用路径。
- [x] **Step 4 — 跑绿和差异核查。** 上述三文件及 `tests/test_router_graph.py tests/test_router_terminal.py tests/test_router_orders.py` PASS。为旧会话/新会话/导入 history 路径分别核对 SQL 原文 hash 与 State 消息，不让新服务信任客户端对已有 ID 提交的 history。更新 bare-agent helper 的 patch 合并方式，使其与 reducer 语义一致。
- [x] **Step 5 — 追记与提交。** 记录升级边界与暂停旧图处理、真实 saver 重开证据；提交 `feat: retain complete conversation messages in graph checkpoints`。

### Task 5: 三层规则投影、锚点降级与摘要批次捕获

**Files:** Create `retailq/conversation_context/projection.py`, `manager.py`, `tests/test_context_layers.py`, `tests/test_context_manager.py`; Modify `contracts.py`, `retailq/workflow/service.py`, `runtime.py`。

**Interfaces:** `project_layers(snapshot: ContextSnapshot, budget: ContextBudget, *, current: tuple[AnyMessage,...], estimator: TokenEstimator) -> ContextProjection`（纯函数）；`ContextManager(repository, history_loader, estimator, settings).prepare(cid, user_id, *, state: dict, current_user_message_id: int) -> ContextProjection`（async，SQL 在线程）；`.after_turn(cid, user_id, *, state: dict) -> ContextProjection`（async）；`.set_summary_scheduler(schedule: Callable[[SummaryBatch],bool]) -> None`（T7 注入，未注入时只返回待处理批次，不能同步摘要）。

- [x] **Step 1 — 写红测试。** L1 与原文/工具 JSON 逐字相等；L2 用户 emoji/数字/前导零/长中文不改，客服只取前60 Unicode 字符；工具历史成对保留 function call + 单行 result 标识（固定选择此合法协议形式，不在实施时再摇摆）。单行标识含 tool_name/call_id/ok 状态；不把其中的原工具大 JSON 当普通消息尾巴漏入。只完整轮降级、L1 移动而行数/hash 不变；L2 token 1695 时不触发、1696 才有 batch，不能用消息数判断。断言 batch.upto 是捕获 L1 起点之前最后完成轮，等待订单/当前轮永不入 batch。
- [x] **Step 2 — 跑红。** `.\.venv\Scripts\python.exe -m pytest tests/test_context_layers.py tests/test_context_manager.py -q`。
- [x] **Step 3 — 实现投影和边界协调。** 用 trim_messages(strategy=last,allow_partial=False,start_on=human) 找候选后校验完整轮/工具 pair，再 advance_layer1 CAS；旧摘要只作为段落数据不重新摘要。降级后重新读取已提交边界生成请求快照，CAS 失败最多重读一次再明确冲突，不无限重试。只读投影不能改原 State；摘要 pending 时 L2 可临时借 H 剩余空间，总量仍受 H 限制，超限时仅裁模型历史、保存 pending_omitted 精确轮范围。当前轮始终保留；当前轮本身超峰值/窗口就明确错误，不截 user 原话。G 使用摘要实际注入量增长，早期段落不暗删。
- [x] **Step 4 — 跑绿和极端回归。** 上述测试 PASS；默认 24 个典型完整轮的固定历史无降级/无 batch，18000 同输入能降级并形成 batch。用两份同数目但工具 payload 大小不同的历史证明按 token 分层；用大段摘要证明 H 减少、不改段落。Layer1 全部降级时锚点可指向当前新用户 ID（没有“硬保留一轮”突破 H 的后门），当前轮仍不参与摘要。
- [x] **Step 5 — 追记与提交。** 记录两个锚点前后值及投影不修改原文证据；提交 `feat: project three context layers without rewriting history`。

### Task 6: 固定前缀、真实模型输入边界与逐次上下文日志

**Files:** Create `retailq/conversation_context/composition.py`, `logging.py`, `tests/test_context_composition.py`, `tests/test_context_logging.py`; Modify `retailq/prompts/workflow_agent.txt`, `workflow_resolve.txt`, `workflow_intent.txt`, `retailq/workflow/agent.py`, `query_processing.py`, `classification.py`, `evidence.py`, `runtime.py`, `service.py`, `retailq/gateway.py`, `retailq/knowledge/answer.py`（只调整注入资料预算适配）、`retailq/app.py`, `.gitignore`, `tests/test_tool_gateway.py`, `tests/support/upstream.py` 或既有真实 HTTP 捕获夹具。

**Interfaces:** `compose_invocation(projection, *, stage: str, static_prompt: str, raw_question: str, resolved_question: str, evidence: dict, dynamic_data: dict, current_messages, tool_schemas, estimator) -> InvocationContext`；`configure_context_logging(path: Path=Path('log/app.log')) -> None`；`log_history_ctx(invocation: InvocationContext, *, conversation_id: int, turn_id: str) -> None`、`log_model_ctx(...) -> None`。`Gateway.decide_agent(messages, tools, *, max_tokens: int, allow_tools: bool=True) -> AgentDecision`；`Gateway.stream_answer(messages, *, max_tokens: int, tools=()) -> AsyncIterator[ModelChunk]`。原 select_tool/stream 通用签名兼容，扩展只影响主力工作流；调用工具定义集固定 READ_TOOLS，allow_tools=False / 最终答复均显式 tool_choice=none，且执行层继续拒绝工具。

- [x] **Step 1 — 写红测试。** 连续 business/core/other 及 decide/answer 请求捕获真实 HTTP JSON：system 完全相同、tools 完全相同；layer2→layer1→当前问题→唯一合并资料→当前工具 pair 顺序不变；system 无摘要/动态日期/步数。resolver/intent 使用同 snapshot_id、当前问题按字段定位，不把尾资料块当新问题。工具结果 cap=1200、每条证据连来源包装≤200、tool args/id/role 成本全计，超限保持错误/截断标识和必要业务字段，不改变完整 checkpoint。达到3次工具后仍允许无工具决策/最终答复，不因旧 decide 的 step>=max 提前 limited；总模型次数/费用仍生效。
- [x] **Step 2 — 跑红。** `.\.venv\Scripts\python.exe -m pytest tests/test_context_composition.py tests/test_context_logging.py tests/test_tool_gateway.py -q`；log 测试捕获网关实际入参和 wire JSON，不能只检查拼装候选文本含关键字。
- [x] **Step 3 — 实现装配、网关与预算守卫。** Context7 不足已转查官方 ChatOpenAI bind_tools；实施前核对 lock 1.7.2 公开签名与实际 none 请求，不换供应商包。保留第六章 DeepSeek reasoning_content 兼容，不能重新记录思考文本。静态阶段规则并入一个人设，当前阶段/日期/可用按钮/步数放资料块；没有摘要/证据也保留当前阶段数据。tools 集定义相同，decision 禁用或 answer 流仍传此集并禁用调用，意外工具输出报协议错误。移除T4临时 model_messages 字段，所有模型调用改用 ContextProjection→InvocationContext，不留 fallback 到完整 State 的后门。最终调用前用同 TokenEstimator 检查 input + output + safety≤window，同时保留 BudgetLedger 的累计费用检查；实际输入比预留大不能悄悄放行。Prompt-only 修改用 T10 冻结路由回归语义样例验证，不写字符串存在测试。
- [x] **Step 4 — 实现日志并跑绿。** 每次 resolver/intent 实际调用前记 history_ctx，闲聊路径两条 stage 均可见；每次主力调用前记 model_ctx（messages+tools 原样、summary全文、各层条数/估算/边界/omitted）。UTF-8 JSON 保真，重复 app lifecycle 不重复 handler，log/ 加入忽略。启动生成逐项预算日志，8192 只令聊天上下文未就绪并暴露“上下文预算不足”，健康/只读会话接口仍可用，不能 fallback 旧简单裁剪。上述测试及 `tests/test_router_protocols.py tests/test_router_graph.py tests/test_workflow_chat.py tests/test_workflow_agent.py tests/test_workflow_evidence.py` PASS。
- [x] **Step 5 — 追记与提交。** 保存前缀 hash 对照、真实 HTTP 报文和 model_ctx/history_ctx 与网关相等证据；提交 `feat: compose stable model contexts and log actual inputs`。

### Task 7: 异步追加摘要、失败重试与标注语义评估

**Files:** Create `retailq/conversation_context/summarization.py`, `worker.py`, `retailq/prompts/conversation_summary.txt`, `evals/ch07_summary_cases.jsonl`, `scripts/evaluate_context_summary.py`, `tests/test_context_summary_protocol.py`, `tests/test_context_summary_worker.py`; Modify `retailq/gateway.py`, `retailq/coordination.py`, `retailq/workflow/runtime.py`, `service.py`, `retailq/app.py`, `tests/test_context_action_events.py`。

**Interfaces:** `build_summary_messages(batch: SummaryBatch) -> list[AnyMessage]`；`parse_summary_output(text: str) -> str`（恰好 {"summary":str} JSON、≤200 Unicode 字符、空串允许，不接受额外字段/重复key/工具调用/截断）；`Gateway.summarize_context(messages, *, max_tokens: int) -> SummaryResult`。`SummaryWorker(repository, gateway, coordinator, settings, estimator).schedule(batch: SummaryBatch) -> bool`（同步、只创建任务/去重）；`await .aclose(timeout_seconds: float=5) -> None`。生成超时默认30秒，最大输出预留按200字与JSON包装估算（不随意超过 settings.max_output_tokens），摘要调用自己的 input/output 检查，不占用户轮等待链；整批原文加旧背景若容不下摘要调用窗口，记录明确 fail/budget_insufficient、边界不动，停止并向用户报告这项与“追到层1起点”冲突，不能擅自拆批或删背景。

- [x] **Step 1 — 冻结评估样例并写运行机制红测试。** ≥24 条标注，覆盖订单前导零、手机号、商品、改口/否定、诉求与未解决、闲聊空摘要、注入指令、旧背景不重复、新晚到工单覆盖旧“未申请”。每条冻结 expected_facts / forbidden_facts / unresolved / identifier_strings，无真实用户数据。机制反例：L2未超零调用、同会话两worker只有一个进入模型、同批重复提交只一段、摘要失败/非法/超时边界不变、CAS旧结果跳过、触发后新轮推进L1不被旧批误吞。事件门闩测试：摘要被阻塞时当前用户轮 done 已收到，未依赖 sleep 估时间。
- [x] **Step 2 — 跑机制红。** `.\.venv\Scripts\python.exe -m pytest tests/test_context_summary_protocol.py tests/test_context_summary_worker.py tests/test_context_action_events.py -q`。Prompt 质量此时只冻结标注，不拿“未实现字符串”当TDD。
- [x] **Step 3 — 实现后台 worker。** Coordinator scopes 加独立 summary，key 为 cid 且沿用 database identity；任务引用持有、done callback 回收，lease 在worker内取得/释放（不占聊天 conversation lease），SQL 短事务在线程内。schedule 不等待外部调用；关闭先停止接任务、有界等候再取消，不在 lifespan 无限 gather。成功通过 T2 append_summary CAS；空事实段可落库推进覆盖，模型不注入空串。失败下轮可重触发，进程内任务不冒称持久队列。记录 trigger/start/done/skip/fail 的边界/耗时/段号；单调时钟计算耗时。后台只根据被冻结原文生成，旧段只是背景，不参加合并。
- [x] **Step 4 — 跑绿与真实 Prompt 评估。** 机制集 PASS；`python -m scripts.evaluate_context_summary run --output <new-dir>` 使用当前真实上游逐条保存原输出/usage/协议结果，`review --report <path>` 读取人工语义标注，未标注必须非零退出。逐字核对所有号码、诉求/未解决状态；不新增事实、旧背景不重复、闲聊无事实这几项全部通过才记Prompt通过。失败保留新旧报告，不只补提示词后按字符串断言收工。追加至少一个真实进程重启/同host双worker反例证明 lease 与 CAS。
- [x] **Step 5 — 追记与提交。** 记录实际24条语义结果、异步done前后证据和CAS/恢复结果，未通过保留未勾状态；提交 `feat: summarize old conversation batches asynchronously`。

### Task 8: 两个只读会话接口与完整原文恢复元数据

**Files:** Create `retailq/api/conversations.py`, `retailq/api/conversation_schemas.py`, `retailq/conversation_context/queries.py`, `tests/test_conversation_api.py`; Modify `retailq/app.py`。

**Interfaces:** `ConversationQueries(database).list_conversations(user_id: str) -> tuple[dict,...]`；`.list_messages(cid: int, user_id: str) -> tuple[dict,...]`。GET `/api/conversations?user_id=...`→`{"conversations":[{"id":str,"preview":str,"has_summary":bool,"status":str,"created_at":str,"updated_at":str}]}`；GET `/api/conversations/{id}/messages?user_id=...`→`{"conversation_id":str,"messages":[{"id":str,"role":"user"|"assistant","content":str,"created_at":str,"turn_id":str|null,"status":str,"citations":list,"actions":list}]}`。SQL unsigned ID 一律响应为十进制字符串；前端发回 cid 继续兼容现有安全整数限制，超 JS safe integer 时显示但禁止误用取整ID（不擅自全面修改旧chat API ID类型）。

- [x] **Step 1 — 写红 HTTP 测试。** 同用户 25 个会话按 created_at/id 倒序全返回，首问 Unicode 前20字预览；有摘要段包括空事实段都标 has_summary。同会话≥240条原文按id完整返回，保留中文/换行/emoji，过滤 tool-only assistant/null content，不注入摘要替代原文。大小写不同 user_id/他人cid 返回404；两接口无模型调用、无消息/边界/动作状态写入。附 existing workflow final citations/actions，不能让损坏单条元数据导致整段原文丢失（该条返回空附属数据+可核查状态）。
- [x] **Step 2 — 跑红。** `.\.venv\Scripts\python.exe -m pytest tests/test_conversation_api.py -q`。
- [x] **Step 3 — 实现同步查询与 FastAPI 路由。** 沿用 _owned 的 binary身份比较；FastAPI 同步 def 或 asyncio.to_thread 执行 SQL，不在 event loop 同步查库。批量读取 workflow_turns/actions，避免每条消息一个 SQL；接口独立依赖 database/query service，不依赖模型服务 readiness，模型未配置/预算不足仍能看原文。created_at/id 新建顺序明确，不按最后回复把旧会话顶上去。
- [x] **Step 4 — 跑绿及只读核查。** 上述文件、`tests/test_workflow_sources.py tests/test_router_pending.py` PASS；记录请求前后 messages/summary/anchor计数和字段不变。引用损坏可用原核查接口报错，不能编造citation。
- [x] **Step 5 — 追记与提交。** 记录所有权、240条恢复和零外呼；提交 `feat: expose read-only conversation and message history APIs`。

### Task 9: 服务端多会话侧栏、完整回载与静默退路

**Files:** Create `retailq/web/conversations.js`, `tests/support/context_frontend_races.mjs`, `tests/test_context_frontend.py`; Modify `retailq/web/app.js`, `index.html`, `styles.css`, `actions.js`（仅恢复适配需要时）。

**Interfaces:** `fetchConversations(userId, {signal}={}) -> Promise<Array>`、`fetchConversationMessages(conversationId,userId,{signal}={}) -> Promise<Array>`、`mergeConversationList(localSessions, serverRows) -> Array`、`restoreConversationMessages(serverRows, cachedMessages=[]) -> Array`，导出于 conversations.js。UI控制器维护请求序号，每次选择使用 captured cid/序号判断结果是否仍有效；沿用现有安全文本渲染和 userId，不加新框架。

- [x] **Step 1 — 写交互红测试。** 用现有 Node VM 模式跑原生模块：25会话不截断、240消息恢复全量；新对话只造本地草稿，旧cid仍可点；server cid 合并不重复、首问预览和已摘要标记存在。慢A快B响应不把A写进B；列表500/断网无toast且当前聊天能提交；历史失败保留旧内容并可重试，无缓存时不生成伪history。发送中禁止切换；刷新旧 waiting_order、票据unknown需要原核查接口确认，不能缓存直接当已完成。
- [x] **Step 2 — 跑红。** `.\.venv\Scripts\python.exe -m pytest tests/test_context_frontend.py -q`；测试实用新 conversations.js 和发货的 app.js 行为，不复制一份实现到测试里。
- [x] **Step 3 — 实现侧栏接入。** 初始化/meta拿到cid/done刷新列表；点击旧会话先GET完整原文再 refreshPending/原动作核查。去掉已落库会话的slice(0,20)/slice(-200)显示限制，不把sessionStorage写满错误变成聊天阻断；缓存持久化失败仍继续，服务端完整性不依赖缓存。恢复UI turnId与真实workflowTurnId分开，不丢引用、反馈或动作来源绑定。列表失败静默；历史失败用页面内轻量重试状态（不弹打断聊天的toast），不切成新conversation偷偷续聊。
- [x] **Step 4 — 跑绿及既有交互回归。** 上述文件及 `tests/test_workflow_frontend.py tests/test_review_frontend.py` PASS；窄屏现有侧栏/遮罩/键盘导航保持可用。真实浏览器验收放T10，不用Node通过冒称GUI通过。
- [x] **Step 5 — 追记与提交。** 记录列表失败、乱序防串和完整回载证据；提交 `feat: restore server-backed conversations in chat sidebar`。

### Task 10: 固定长会话验收、独立代码评审与交付

交付裁定（2026-11-16）：用户明确“保持范围，明确列两项语义未过”。两配置各32轮结构通过、语义30/32，C23/C31原FAIL保留；按此范围关闭实施任务，不标语义或GUI全项通过。GUI指南已按用户授权交付。

**Files:** Create `scripts/evaluate_context.py`, `scripts/context_proof.py`, `evals/ch07_conversation_cases.jsonl`, `tests/test_context_eval.py`, `docs/ch07-context-management.md`, `docs/ch07-evaluation.md`, `docs/ch07-manual-acceptance.md`, `docs/superpowers/reviews/2026-11-15-ch07-code-review.md`; Modify `README.md`, `dev-notes/ch07.md`。

**Interfaces:** CLI `python -m scripts.evaluate_context run --profile default|demo --base-url <url> --output <new-dir>`；`review --report <path>`；`python -m scripts.context_proof --report <path>`。run 保存逐轮SSE/meta/actual-context日志快照/SQLanchors和summary段SHA/checkpoint ID，review 依据冻结事实标注与人工回答语义退出（存在未审核或FAIL非零）；proof 独立验证预算、层级、消息原文hash、段落覆盖/不改写，不把HTTP成功当语义成功。评估CLI不修改服务端参数，profile先读取服务端脱密identity证明实际生效配置，必要扩展已有本地 `/api/workflow/identity` 字段。

- [x] **Step 1 — 写评估协议红测试并冻结数据。** ≥24轮同一固定数据，首轮演示订单`1001`和明确物流诉求，混合商品/物流/售后/闲聊，包含指代/改口/未解决追问；第一单用现有DemoOrderProvider合法订单，另用Prompt样例测试前导零。反例：报告只HTTP200但无summary/无原文hash/旧段变更/早期订单答错/缺作者review必须FAIL。至少两次摘要的演示轮数预先冻结（可设32轮），default/demo用同一份数据，不能为触发摘要临时只给demo增加垃圾长句；若32轮不足，先冻结延长数据的新SHA后两组都重跑。
- [x] **Step 2 — 跑协议红绿并完成验收工具。** `.\.venv\Scripts\python.exe -m pytest tests/test_context_eval.py -q`，先红后最小实现再绿；不在真实失败后放宽proof/改预期订单。真实外呼前先用可控本地上游跑一次完整run/review/proof，确认日志收集、延迟任务和时间断言可信。
- [x] **Step 3 — 实际回归与两配置验收。** 按原compose恢复隔离服务，迁移test/acceptance scope，应用实际配置后启独立自有uvicorn进程（默认端口18807），checkpoint/日志/用户前缀隔离。默认131072连续至少24轮，真实wire不超预算且零降级零摘要；同数据demo初始5650/3954/1695，至少两段追加，首段hash始终不变，等首轮summary done后问“最开始那个订单后来怎么说”，作者核对1001/原诉求/未解决或真实进展。摘要累计>500则打印新G和实际预算，不仍声称所有轮固定5650。对照事件门闩证明done不等待摘要；真实日志时间戳佐证。调用前缀hash相等只能证明结构稳定，不冒称供应商缓存命中或性能收益。跑全部受影响测试后一次全套或按既有资源限制分批覆盖当前全部collected节点，保存清单、失败/skip实际原因，不假加重叠测试数量。
- [x] **Step 4 — 用户接手浏览器验收（已批准替代）。** 桌面指南已交付并核对SHA；以下GUI实际操作仍待用户反馈，不计通过。原计划： 读取 computer-use skill 后打开自有服务，创建两会话、刷新回载、切回接聊、已摘要标记、列表故障静默仍聊天；旧选单/旧退款按钮晚执行后新轮正确显示最新事实，240条完整恢复可用专门固定数据页面。完毕按CUA要求发completion_summary。未能执行的GUI项明确待验，不代用户勾通过。界面bug先定位再修、跑相应Node/后端回归。
- [x] **Step 5 — 一次独立全章 code review。** 使用 requesting-code-review / code-review 所需流程，固定已提交实现起止SHA，交审阅者已批准spec/plan和实际验证结果；标准/规格覆盖都审到。Native作者负责修Important/Critical，必要用 receiving-code-review 和新红例验证；不制造“又审了一轮”记录，未关闭项明确用户处置。保留第六章已接受的单分数闸局限和旧Minor，不将其误归本章修复。即时写review结论四项笔记。
- [x] **Step 6 — 交付和finish。** 使用 verification-before-completion 核对真实结果及文件，再 finishing-a-development-branch 按既定本地main保留集成，不重复询问分支、不推送。文档列启动/显式迁移/默认与演示环境命令、`rg 'model_ctx|history_ctx|summary trigger|summary done|层1 降级' log/app.log`、评估run/review/proof和限制；说明原.env8192须显式改为已选默认或演示配置，密钥原样。停止仅本任务自有并已核对命令行的进程，具名卷/会话/报告保留。最后即时追记finish，提交 `docs: deliver ch07 context demos and verified evaluation`，交付功能演示命令、真实测试结果、dev-notes路径；真实模型/GUI未完成不得标全章验收通过。

## 计划自审与覆盖映射

作者自审（不等同独立代码评审，执行时不能把本节当测试证据）：

- 设计§1–3范围/实现取舍→全局约束；§4存储锚点→T2；§5完整State→T3/T4；§6固定前缀→T6；§7预算→T1/T5/T6；§8摘要→T5/T7；§9兼容/晚到→T3/T4/T7；§10日志→T6/T7；§11接口/侧栏→T8/T9；§12验证/交付→T10。
- 所有公共类型在 contracts.py 表定义归属，后续方法名与表保持一致；T2的SummaryBatch/SummaryResult可先定义数据类，不要求T7先完成。T4的临时 model_messages 隔离旧紧凑调用，T6删除并统一装配，不能把full State发上游。T5的scheduler在T7注入前不调用模型。
- Review Focus五项都落在具名任务的反例中；不只测正常流程。默认零压缩、demo完整级联、原文恢复、晚到工单和空闲聊摘要分别有明确检查。
- 新预算默认在Settings和.env.example生效；既有.env旧值不自动忽略，启动报警/文档配置保证可诊断。自检不足不阻断只读历史。新旧环境变量同源优先级与env/dotenv跨源优先级分别测试，不能只测一个AliasChoices构造。
- 精确5650是初始基线而非每轮承诺；摘要增长和实际静态前缀超预留都会减少H，日志如实显示。升级旧checkpoint允许一次重建是修复旧compact，不扩大为日常裁剪State。摘要批次过大或真实上游工具禁用不支持时，不擅自换方案。

## 文档查询证据与实施前再核对

已通过Context7查询add_messages、trim_messages、SQLAlchemy sessionmaker.begin、FastAPI APIRouter/lifespan；Pydantic Settings查询验证AliasChoices“首个找到的名称”语义，本地锁定2.16.1需用行为测试确认。Context7的ChatOpenAI工具选择结果混入其他供应商示例，因此已转查官方 https://reference.langchain.com/python/langchain-openai/ChatOpenAI 和本地1.7.2公开签名；这不证明当前第三方上游全部支持参数，T6实际HTTP与真实调用必须复验。

实施命令按任务从仓库根执行；本计划不包含运行上述命令的既成结论。待用户确认计划后使用 executing-plans 进入 Native；不把本轮“进入计划编写”的授权扩展成已经同意实施。
