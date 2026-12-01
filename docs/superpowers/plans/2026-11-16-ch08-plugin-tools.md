# 第八章即插即用工具系统 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把内置和 MCP 工具汇入进程内动态目录，通过统一校验、权限、执行、格式化与审计，让主力 Agent 安全使用新工具并完成聊天工单预览确认。

**Architecture:** 原位升级 `retailq/tools/runtime.py` 门面，拆出目录、校验、权限、执行和审计职责；内置启动扫包、MCP 每轮发现，按本地策略绑定请求级快照。沿用 LangGraph/AsyncSqliteSaver，在 agent_tools 顶置 interrupt，确认后按持久参数执行幂等建单；前端直接 Vibe Coding。

**Tech Stack:** Python 3.12；现有 FastAPI 0.159.1、SQLAlchemy 2.1.6、langchain-core 1.6.13、LangGraph 1.2.20、langgraph-checkpoint-sqlite 3.1.3、MySQL；新增官方 MCP Python SDK v1、langchain-mcp-adapters、jsonschema 的兼容正式版本，T1/T4 核实发布元数据后精确锁定，不预写未经安装验证的版本号。

**Spec:** `docs/superpowers/specs/2026-11-16-ch08-plugin-tools-design.md`，用户2026-11-16批准：“批准这份规格及上述权限规则，进入计划阶段”。

**Status:** 用户已确认计划，Native逐任务实施中。沿用 RetailQ 的 Native 执行选择、本地 main，不推送。

## Global Constraints

- 用户已定：进程内动态注册表；registry/infra 原位升级；内置扫包注册；MCP 每轮现拉合并；四段式执行管道；agent_tools 节点顶置 interrupt 确认。
- 技术固定为官方 MCP Python SDK、Streamable HTTP、LangChain 官方 langchain-mcp-adapters 的 MultiServerMCPClient；发现冲突停下来问用户，不自行换方案。
- 新 MCP 工具默认 deny，补本地 JSON 权限规则后下一轮可用；不看 Server 的 readOnlyHint，不让模型决定权限。外部 write 本章拒绝。
- create_ticket 是本系统唯一写工具；聊天路径必须有明确请求、真实问题描述及前端确认，取消按权限拒绝审计；原投诉按钮及退款专用确认保持有效。
- 只读只重试暂时性网络错误；业务空结果不重试；写工具 retry_count 恒为 0，超时结果未知须核查。
- 审计字段、中文 ENUM、索引、utf8mb4、无外键严格跟桌面 ch08-ddl.sql；审计独立短事务，失败不阻塞执行。
- JSON Schema 不隐式转换类型；JSON 中文 ensure_ascii=False；原始结果与回答用投影区分，不能把 MCP isError 当成功。
- 所有工具调用走统一门面；新工具不用改核心工具枚举。动态 Schema 计入每轮预算，不原地覆盖共享会话成本。
- 每任务后端代码 TDD；纯 Prompt/数据用标注评估；工单卡片前端直接 Vibe Coding，不做 brainstorm/TDD/code review。
- 涉及新增库/API 先用 Context7 查询与锁定版本相符的文档；不足则官方来源并记录。不得用 SDK v2 文档写 v1 API。
- 每阶段现场追记 dev-notes/ch08.md 四项；本地 main、Native、不推送、不建 PR、不新开工作树；不删除数据卷、不清演示库或用户会话。

## Review Focus

1. **确认后 SQL 提交、checkpoint 未保存或客户端断开**：恢复只能回原工单号、不能重复写；T7 的提交后中断/恢复测试和 T8 的真实图重放测试覆盖。
2. **同轮订单选择之后再工单预览**：两次 interrupt 使用不同 claim、预算单调递减，旧确认不能确认新卡；T8 的双暂停测试覆盖。
3. **两个会话同时发现不同大小工具清单**：Schema 成本不串会话，登记后按新预算运行，超预算明确失败；T5/T6 并发快照和预算测试覆盖。
4. **MCP 删除工具、重名、伪装只读、Schema 更新或一服失联**：不回退内置物流，不覆盖工具，不误授权，不拖垮另一服；T5 的真实双进程及故障夹具覆盖。
5. **否定、引用、历史已撤销请求、伪造确认和空描述**：不能凭“工单”二字预览或执行，普通投诉保留旧按钮；T6 标签评估、T7 授权来源及 T8 后端反例覆盖。

## 执行约定与文件职责

这是同一个工具生命周期的联动改造，采用一份计划、T1→T10 顺序执行；各任务有独立可测交付和本地提交，不拆成多套执行层。使用 `executing-plans` 的 Native 协议；不要进入逐任务子代理实施。实现完成后一次独立全章后端 code review，排除 `retailq/web/` 的卡片实现；作者修复真实问题后验证，不反复派 reviewer。

从 `D:\AI-Agent\RetailQ` 使用 `.\.venv\Scripts\python.exe`。每次红/绿、文档查询与异常证据保存 `artifacts/verification/ch08/T<N>/`；Prompt真实评估使用新的 `artifacts/evals/ch08/<run-id>/`，保留输入、输出、来源hash、脱密配置与语义标注，不覆盖失败运行。PowerShell 每条检查显式处理非零退出，不让后续命令掩盖错误。

测试只允许既有本机3307/retailq_test夹具清理专用测试数据；3308/retailq_test用于独立验收、3306/retailq演示，只追加本章数据，不 reset。迁移复用 validate_scope。测试启动依赖用原 compose 项目及文件 `up -d --wait`，保留具名卷。服务/双Server使用隐藏进程，记录 PID、端口、日志并只退出自己启动的进程。

| 路径 | 职责和归属任务 |
|---|---|
| tools/runtime.py | 保留 ToolContext/ToolOutcome/build_registry 的兼容导出，门面委托 engine，不保留第二条执行路径；T1/T3/T5 |
| tools/contracts.py、catalog.py、validation.py | 不可变定义/快照、运行中注册与扫包、原始 JSON Schema；T1 |
| tools/plugins/__init__.py、orders.py、products.py、knowledge.py、tickets.py | 各自 register(catalog)，工厂绑定每轮上下文；原 business.py 留兼容委托；T1/T5 |
| tools/models.py、audit.py；db/init/08-tool-audit.sql；scripts/migrate_tools.py | 原 DDL 映射、独立审计与显式非破坏迁移；T2 |
| tools/permissions.py、engine.py、results.py | 本地策略/确认核验、四段管道、投影/中文错误；T3 |
| mcp_servers/__init__.py、logistics.py、after_sales.py | 两个官方SDK业务Server，无数据库依赖；T4 |
| tools/mcp.py、config/mcp-tools.json、config/tool-permissions.json | MultiServerMCPClient、逐服发现、连接和本地权限配置；T5 |
| workflow/ticket_requests.py、ticket_receipts.py | 明确建单证据/请求指纹、聊天来源事务和回执恢复；T6/T7 |
| workflow/ticket_steps.py | agent_tools 顶置预览、恢复结果验证；T8 |
| web/ticket-preview.js、app.js、styles.css | 卡片、按钮及刷新/断线恢复；T9，前端例外 |
| scripts/smoke_mcp.py、demo_tool_registration.py、evaluate_plugin_tools.py、ch08_proof.py | 双进程演示、运行中注册、模型评估及独立证据核查；T4/T6/T10 |

### 跨任务公共接口

T1 在 contracts.py 定义下列 frozen 数据类型；参数字典深复制，不能仅依靠 frozen dataclass 防止内部 dict 被改：

- `ToolKey(source: Literal['builtin','mcp'], name: str, server: str | None = None)`：完整本地权限身份。
- `ToolPolicy(access: Literal['read','write','deny'], retry_safe: bool = False, timeout_seconds: float | None = None, result_fields: tuple[str,...] = (), enum_labels: dict[str,dict[str,str]] | None = None)`。
- `ToolDefinition(key: ToolKey, description: str, input_schema: dict, bind: Callable[[object,ToolContext],BaseTool], policy: ToolPolicy)`；暴露名用 key.name；MCP policy由本地配置生成。
- `ToolSnapshot(definitions: tuple[ToolDefinition,...], fingerprint: str, diagnostics: tuple[dict,...] = ())`；绑定统一使用下述 build_registry 的snapshot参数，不另设第二套bind方法。
- `ValidationIssue(path: str, constraint: str, message: str)`；`Preflight(definition: ToolDefinition | None, arguments: dict | None, issues: tuple[ValidationIssue,...], denial: str | None)`。
- `ConfirmationGrant(source: Literal['button','chat'], conversation_id: int, user_id: str, turn_id: str, tool_call_id: str, arguments_hash: str, definition_hash: str, interrupt_id: str | None)`：仅服务端创建，最终还要核验持久确认，不能仅凭持有对象授权。

保留 ToolContext 现有前五字段，追加 `turn_id: str | None=None`、`user_message_id: int | None=None`、`confirmation_grant: ConfirmationGrant | None=None`，不破坏旧位置参数。ToolOutcome 保持 payload/receipt_state；metadata 不塞进模型参数。执行时引擎复制每次调用上下文并设置当前call_id/grant，再调用definition.bind；不能在共享目录或已交给另一调用的context上原地改权限。tickets插件从内部context读取grant并交ChatTicketReceipts，模型Schema不含该字段；runtime/contracts循环类型引用用TYPE_CHECKING或延迟注解。

`ToolCatalog.register(definition: ToolDefinition) -> None`、`.snapshot() -> ToolSnapshot`；`scan_builtin_plugins(catalog: ToolCatalog) -> None`；`build_registry(repository, context, settings, *, snapshot: ToolSnapshot | None = None, audit: ToolAuditWriter | None = None) -> ToolRegistry`。

T3门面：`ToolRegistry.preflight(call: dict) -> Preflight`（纯函数式，不执行/不审计）；`async execute(call: dict, *, grant: ConfirmationGrant | None = None, denial_reason: str | None = None) -> ToolOutcome`（四段+审计）；`async drain() -> None`；`.tools -> list[BaseTool]` 与 `.snapshot -> ToolSnapshot`。denial_reason仅服务器取消分支使用，不能由模型参数控制。

T5：`ToolSystem(settings, catalog, audit)` 持有共享目录/Client；`async discover(context: ToolContext) -> ToolSnapshot`、`async aclose() -> None`。Client连接配置只启动时读取；权限每轮重读。`.catalog` 供受信任运行进程注册，不暴露执行任意代码的管理 HTTP 入口。

### Task 1: 动态目录、Schema契约及内置扫包

**Files:** Create `retailq/tools/contracts.py`, `catalog.py`, `validation.py`, `plugins/__init__.py`, `orders.py`, `products.py`, `knowledge.py`, `tickets.py`, `tests/test_tool_catalog.py`, `tests/test_tool_validation.py`；Modify `retailq/tools/runtime.py`, `business.py`, `schemas.py`, `requirements.in`, `requirements.lock`, `requirements-dev.lock`。

**Interfaces:** 产生上述 T1 类型及目录接口；`validate_arguments(schema: dict, arguments: object) -> tuple[ValidationIssue,...]`、`schema_fingerprint(definition: ToolDefinition) -> str`。插件 `register(catalog: ToolCatalog) -> None` 只登记工厂，不闭包捕获某个用户。过渡阶段保留旧工具行为，生产内置物流在T5原子下线。

- [x] **Step 1 — 核对文档并写红例。** Context7查 jsonschema、LangChain BaseTool/原始 dict args_schema；已查询 jsonschema v4.26.0，安装前核对发布元数据，使用兼容正式版精确锁定。采用明确Draft2020-12/声明支持的Draft7，缺省2020-12，未知方言拒绝注册；允许本地`#/$defs`引用，禁止隐式网络/文件取Schema。新增测试关键断言：

```python
assert fresh.names == (*old.names, 'query_store_hours')  # 注册后新快照可见
assert old.names == original_names                     # 原快照不变
assert validate_arguments(schema, {'count': '2'})[0].constraint == 'type'
assert {i.constraint for i in issues} >= {'required', 'maximum'}
```

测试夹具在同文件定义，fresh.names为测试从definitions派生的元组，不要求产品额外添加names接口。另测 enum/extra/组合约束、非法Schema、外部引用不外呼、重复名不覆盖及两用户绑定不串上下文。
- [x] **Step 2 — 跑红例。** `.\.venv\Scripts\python.exe -m pytest tests/test_tool_catalog.py tests/test_tool_validation.py -q`；因新接口未实现而FAIL，保存红回执，不接受环境断线作红。
- [x] **Step 3 — 实现目录及插件迁移。** runtime保留导出；稳定扫包，只调用包内明确register；校验用原始Schema，错误路径用`$.field`/`$[0]`，不泄漏整个入参；注册深复制并生成稳定指纹。旧Pydantic业务校验保留在统一Schema之后，失败归invalid_arguments。
- [x] **Step 4 — 验证绿及旧工具回归。** 同一命令加 `tests/test_tools.py`；全部PASS，旧“五工具”断言此任务仍成立；`python -m pip check`无损坏依赖。
- [x] **Step 5 — 当场记录并提交。** 记录红绿/实际版本/文档来源、四项过程；显式暂存本任务路径及dev-notes，提交 `feat: add dynamic tool catalog and schema validation`。

### Task 2: 原DDL迁移与可降级审计存储

**Files:** Create `db/init/08-tool-audit.sql`, `retailq/tools/models.py`, `audit.py`, `scripts/migrate_tools.py`, `tests/test_tool_audit_schema.py`, `test_tool_audit.py`；Modify `tests/conftest.py`, `tests/support/database.py`。

**Interfaces:** `ToolAuditRecord` 在audit.py定义DDL全部字段，created_at可由数据库默认生成；`ToolAuditWriter(database, *, timeout_seconds: float = 1.0)`、`async write(record: ToolAuditRecord) -> bool`、`async drain() -> None`。成功返回True，写失败/超时返回False和脱密日志。`migrate_tools(database, ddl_path: Path) -> None`、CLI `--scope test|demo|acceptance`。

- [x] **Step 1 — 查SQLAlchemy 2.1.6映射/inspect文档、写红例。** 桌面SQL字节复制并计算固定SHA256；assert `sha256(repo_ddl)==sha256(source_ddl)`，`get_foreign_keys('tool_audit_logs') == []`，状态ENUM逐字为`成功/失败/超时/校验拦下/权限拒绝`，源、字段长度、无符号类型、索引/引擎/字符集一致；第二次迁移不删行，错表定义拒绝。审计普通写入测试用真实3307。
- [x] **Step 2 — 跑红例。** `python -m pytest tests/test_tool_audit_schema.py tests/test_tool_audit.py -q`（全部命令的python均指上文.venv）；预期缺映射/迁移FAIL。
- [x] **Step 3 — 实现映射、显式迁移和审计。** 独立Session，不复用业务事务；数据库NULL会话允许写入；错误512字符、摘要按本地4096字符上限截断，原结果不修改；不做不受控后台无限排队。线程DB调用超时后仍须有有界连接/语句超时和tracked drain，不能把wait_for当作已停止线程。fixture新增仅测试库审计清理，生产不用create_all。
- [x] **Step 4 — 跑绿与降级验证。** 同命令PASS；故障writer立即异常/受控阻塞均返回False，elapsed有界且任务可drain，未占业务事务；scope不符时零DDL；SHA核对桌面原件不变。
- [x] **Step 5 — 记笔记并提交。** `feat: add non-blocking tool audit storage and migration`；此任务不迁移3306演示库。

### Task 3: 四段执行引擎、本地权限与结果契约

**Files:** Create `retailq/tools/permissions.py`, `engine.py`, `results.py`, `tests/test_tool_engine.py`, `test_tool_permissions.py`, `test_tool_results.py`；Modify `runtime.py`, `retailq/workflow/actions.py`, `tests/test_tools.py`, `tests/test_workflow_actions.py`。本任务实现已有button来源的实际持久核验，chat来源在T7补齐前一律拒绝。

**Interfaces:** `LocalToolPolicy.from_file(path: Path) -> LocalToolPolicy`、`.for_key(key: ToolKey) -> ToolPolicy`；`async verify_confirmation(repository, context: ToolContext, call: dict, grant: ConfirmationGrant) -> bool`。结果函数 `format_result(value: object, policy: ToolPolicy) -> dict`；`ToolEngine(settings, snapshot, repository, context, audit)` 实现门面execute/preflight/drain，runtime委托给它。JSON配置顶层`version:1`、`tools:[{source,server,name,access,retry_safe,result_fields,enum_labels}]`，重复身份/非法值整份fail closed。

- [x] **Step 1 — 写红例。** fake handler/audit/verifier在测试内定义计数器与事件门闩：

```python
assert denied.payload['error']['code'] == 'permission_denied'
assert handler_calls == 0
assert audit_records[-1].status == '权限拒绝'
assert invalid.payload['error']['details'][0]['path'] == '$.order_id'
assert timeout_audit.retry_count == 1 and read_calls == 2
assert write_timeout_audit.retry_count == 0 and write_calls == 1
```

另测not_found一次、永久异常一次、暂时网络错误后成功两次、读持续超时、写迟到结果可drain、中文不转义、枚举投影、MCP错误包、未知工具也审计、writer失败不改变业务结果；参数内confirmed=true不能授权。
- [x] **Step 2 — 跑红例。** `python -m pytest tests/test_tool_engine.py tests/test_tool_permissions.py tests/test_tool_results.py -q`；预期统一校验/权限/审计未接通FAIL。
- [x] **Step 3 — 实现四段及包络。** 继承现有tool_timeout_seconds/只读1次重试上限；明确枚举暂时错误，不用所有OSError或database_unavailable泛化为网络抖动；退避固定有界0.05秒初值。审计duration从调用入口计到业务终态，不把writer耗时算执行耗时。finally中每次execute只尝试一条审计，取消保留收尾。retain写任务不重发；超时保留pending状态和未知回执。取消denial_reason通过同一执行入口落权限拒绝，不调用handler。外部write无确认协议恒拒绝。同步更新TicketActionService在已claim_action之后生成button来源grant，核对数据库动作、参数、call_id；不能留到T7才恢复旧按钮。
- [x] **Step 4 — 跑绿。** 上述命令加 `tests/test_tools.py`；全部PASS。旧写测试改为验证明确可信确认路径，不能为测试保留无确认写漏洞。
- [x] **Step 5 — 记笔记并提交。** `feat: unify tool execution validation permissions and audits`。

### Task 4: 两个官方SDK Streamable HTTP业务Server

**Files:** Create `retailq/mcp_servers/__init__.py`, `logistics.py`, `after_sales.py`, `tests/support/mcp_process.py`, `tests/test_mcp_servers.py`, `scripts/smoke_mcp.py`；Modify `requirements.in`, `requirements.lock`, `requirements-dev.lock`。

**Interfaces:** 每Server暴露 `create_server()` 返回安装版本官方FastMCP实例，CLI `python -m retailq.mcp_servers.logistics --host 127.0.0.1 --port 8101`、after_sales默认8102，端点`/mcp`。工具签名 `query_logistics(order_id: str) -> dict`、`query_warranty(product_id: str) -> dict`、`query_return_progress(order_id: str) -> dict`。CLI参数验证本地host/port，mock无数据库依赖。

- [x] **Step 1 — 核对版本后写协议红例。** Context7读所选v1的FastMCP构造/run、Streamable HTTP和MCP结果模型；核对adapters发布包要求mcp<2及现有core范围。锁兼容正式版、两份lock一致，不全量无关升级；确定API后用真实HTTP `initialize/list_tools/call_tool` 测三工具name/description/inputSchema及结果。断言每结果 `source=='demo'`、ID前导零原样、物流有`events`列表，未知mock状态不误报真实业务。
- [x] **Step 2 — 跑红例。** `python -m pytest tests/test_mcp_servers.py -q`；新模块不存在导致Server启动FAIL，不把端口冲突当业务红例。
- [x] **Step 3 — 实现两个Server及进程夹具。** SDK v1准确参数见查询记录；随机业务字段使用可枚举中文状态、时间字符串。夹具分配空闲端口、HTTP握手就绪、有界等待及finally清理自己PID，不连接DB。不创建测试专用非官方Server替代验收进程。
- [x] **Step 4 — 跑绿和smoke。** 单文件PASS；`python -m scripts.smoke_mcp --logistics-url http://127.0.0.1:8101/mcp --after-sales-url http://127.0.0.1:8102/mcp`输出三个真实协议结果和PID，exit0；`python -m pip check`无损坏依赖。
- [x] **Step 5 — 记笔记并提交。** `feat: add logistics and after-sales MCP servers`。

### Task 5: 每轮MCP发现、热权限和共享ToolSystem接入

**Files:** Create `retailq/tools/mcp.py`, `config/mcp-tools.json`, `config/tool-permissions.json`, `tests/test_mcp_discovery.py`, `test_tool_system.py`；Modify `retailq/app.py`, `config.py`, `tools/runtime.py`, `tools/business.py`, `tools/plugins/__init__.py`, `workflow/runtime.py`, `workflow/service.py`, `workflow/actions.py`, `services/chat.py`, `.env.example`, `tests/conftest.py`, `tests/test_tools.py`。

**Interfaces:** 产生ToolSystem；Settings新增 `mcp_config_path='config/mcp-tools.json'`、`tool_permissions_path='config/tool-permissions.json'`、`mcp_discovery_timeout_seconds=3.0`、`tool_audit_timeout_seconds=1.0`（均正数有上限）；mcp配置为`version:1, servers:{logistics:{url:...},after_sales:{url:...}}`，服务端连接transport由本地固定streamable_http。app.state.tool_system共享一个实例；WorkflowRuntime/WorkflowChatService/TicketActionService注入同一实例；兼容旧显式测试依赖注入，不用模块全局单例跨app。

- [x] **Step 1 — 查adapters/FastAPI生命周期后写红例。** 同一Client `get_tools(server_name=...)`逐服发现并带超时；adapter的dict args_schema保留。真实两服夹具记录：授权新工具前handler_calls=0且审计拒绝，原子替换本地配置后next_round可用；Server重启后删除/新增/Schema更新生效；一服超时仍有另一服工具。构造create_ticket同名远端工具，断言不能覆盖本地；builtin目录不含query_logistics；并发两会话上下文隔离。
- [x] **Step 2 — 跑红例。** `python -m pytest tests/test_mcp_discovery.py tests/test_tool_system.py -q`；固定目录/无ToolSystem FAIL。
- [x] **Step 3 — 接入生命周期与生产清单。** lifespan扫包、创建audit/Client、关机drain；每轮discover一次，无长期MCP工具缓存；权限加载失败对MCP全部deny，builtin受信策略不受远端影响。保留discovered但未授权的定义供手工执行拒绝审计，Agent只看本地许可可执行清单；冲突隔离且诊断，不静默改名。物流在此任务从所有生产内置列表下线，依赖它的旧测试迁到真实MCP或显式fake MCP fixture，不留兼容回退实现。
- [x] **Step 4 — 跑绿与旧入口检查。** 上述命令加 `tests/test_tools.py tests/test_workflow_actions.py tests/test_tool_chat.py tests/test_workflow_chat.py`。确认Legacy ChatService不得重建不同snapshot，直接写仍被引擎拒绝，旧按钮确认走grant核验；`rg`核查每个活调用入口均委托engine。
- [x] **Step 5 — 记笔记并提交。** `feat: discover MCP tools each turn with local hot permissions`。

### Task 6: 主力Agent动态能力、通用分流与请求级预算

**Files:** Create `retailq/workflow/ticket_requests.py`, `tests/test_dynamic_agent_tools.py`, `test_dynamic_tool_budget.py`, `test_ticket_requests.py`, `test_plugin_tool_eval.py`, `evals/ch08_tool_cases.jsonl`, `scripts/evaluate_plugin_tools.py`, `scripts/demo_tool_registration.py`；Modify `workflow/agent.py`, `classification.py`, `router_contracts.py`, `contracts.py`, `runtime.py`, `service.py`, `retailq/gateway.py`, `conversation_context/manager.py`, `prompts/workflow_agent.txt`, `prompts/workflow_intent.txt`。

**Interfaces:** `ContextManager.prepare(..., current_user_message_id, static_prefix_tokens: int | None = None)`显式传本轮成本，after_turn从state持久化`tool_schema_tokens/static_prefix_tokens`取同值；不改共享 `.static_prefix_tokens` 来实现动态。IntentResult保持八类解析兼容，新增`工具办理`枚举路由business，模型输入带本轮本地可用能力；不得每新增工具再改枚举。`TicketRequestEvidence(request_message_id: int, description_message_ids: tuple[int,...], description: str, ticket_type: str)`，`resolve_ticket_request(user_messages: tuple[dict,...]) -> TicketRequestEvidence | None` 为保守的用户原文规则，不接受MCP/摘要/模型代写片段；确认“帮我建个工单”保留未完成请求，后续事实补齐可合并，否定/取消会撤销。

- [x] **Step 1 — 查LangChain schema绑定后写后端红例，冻结Prompt样例。** 受控gateway从实际schemas选新增query_store_hours，断言模型工具清单有它且engine审计成功；READ_TOOLS不再挡新注册工具；校验失败ToolMessage回灌后模型可修正。两会话不同schema长度并发断言成本彼此独立，越预算返回明确错误。新增Schema的optional/union保持语义；不得为strict=True强行把可选改必填，必要时工具绑定按官方支持选择strict=None/False，并保留引擎严格验证。冻结至少24条标签，包含Review Focus第5项与退款/政策/旧投诉回归。

```python
assert selected_tool == 'query_store_hours' and handler_calls == 1
assert first_cost == before_second_conversation_cost
assert no_request_evidence is None  # “别帮我建工单”/引用/只有历史摘要
```

- [x] **Step 2 — 运行后端红例和修改前评估。** `python -m pytest tests/test_dynamic_agent_tools.py tests/test_dynamic_tool_budget.py tests/test_ticket_requests.py tests/test_plugin_tool_eval.py -q`；新工具被硬白名单挡住FAIL。评估脚本本身用受控upstream先红绿：缺答案、漏标签、错误工具或缺审计须exit1，完整匹配才exit0，不能只检查HTTP200。最小采集器可用后执行 `python -m scripts.evaluate_plugin_tools --cases evals/ch08_tool_cases.jsonl --output artifacts/evals/ch08/prompt-before`，先跑现Prompt基线，失败保留；不是用代码红例替代Prompt评估。
- [x] **Step 3 — 实现动态路由和预算接口，再改Prompt。** 删除活路径READ_TOOLS过滤和固定点名能力约束；core/other仍按流程限制，但明确新能力及聊天请求先走工具办理。调用超出本轮清单仍进统一拒绝/未知工具结果，不能在Agent抛异常吞审计。模型提出create_ticket不等于授权，证据由原始用户轮次检查。具体识别规则以标签验证保守范围，不假称覆盖所有中文表达。现有workflow_max_tool_steps/model_calls不变。
- [x] **Step 4 — 跑绿与评估。** 三份新单测加 `tests/test_router_protocols.py tests/test_router_graph.py tests/test_context_budget.py tests/test_context_manager.py tests/test_context_composition.py tests/test_workflow_budget.py` PASS；`--output artifacts/evals/ch08/prompt-after`逐条比标签并作者审读。直接新工具/在保/退货进度实际抵达Agent，普通退款政策走旧路径，普通投诉保留旧建议；每条失败有原文，未达到要求则修Prompt重新用新目录评估。
- [x] **Step 5 — 记笔记并提交。** `feat: expose dynamic tool capabilities to the customer agent`；demo_tool_registration通过同一运行进程catalog注册样例工具，不做动态Python上传HTTP接口。

### Task 7: 聊天建单持久授权、原子回执与旧按钮兼容

**Files:** Create `retailq/workflow/ticket_receipts.py`, `tests/test_chat_ticket_receipts.py`；Modify `workflow/ticket_requests.py`, `repository.py`, `actions.py`, `retailq/repositories.py`, `conversation_context/audit.py`, `history.py`, `tools/permissions.py`, `tools/plugins/tickets.py`, `tests/test_workflow_actions.py`。

**Interfaces:** `ChatTicketReceipts(database).confirm(turn: TurnRef, user_id: str, *, interrupt_id: str, call: dict, definition_hash: str, request_key: str) -> ConfirmationGrant`；`.create(context: ToolContext, call: dict, grant: ConfirmationGrant) -> dict`；`.load(turn, user_id, call_id) -> dict | None`；`.record_failure(context, call_id, payload) -> None`。同步DB方法由调用者to_thread/write_sql执行。`verify_confirmation`按grant来源分别查旧WorkflowAction或workflow payload，不单信grant字段。

- [x] **Step 1 — 查SQLAlchemy事务/锁并写真实MySQL红例。** 无确认、跨用户、改description、改definition_hash、退款型聊天请求均拒绝，tickets增量0；有效确认重复提交返回同ticket_no，tickets增量1。事件门闩在提交之后checkpoint之前抛错，重建服务再load/create得到同号。写超时handler_count=1、retry_count=0，drain后能查回真实成功。旧按钮claim_action→grant仍完成，原接口不改。
- [x] **Step 2 — 跑红例。** `python -m pytest tests/test_chat_ticket_receipts.py tests/test_workflow_actions.py -q`，聊天来源不能建单/授权核验未实现FAIL。
- [x] **Step 3 — 实现聊天来源事务。** 会话锁下核对当前turn、pending、resume claim、用户原始证据、确认参数指纹，原子写Ticket+chat_tool_results；失败结果/未知状态不被重新发起写。旧按钮保留ReceiptAudit.create_ticket路径。chat事件说明“用户确认工单预览”，不写成“用户通过旧按钮”；历史投影读到真实动作结果，不能污染其他会话。取消只记录不可执行状态，留给T8引擎审计。
- [x] **Step 4 — 跑绿。** 同命令加 `tests/test_context_tool_audit.py tests/test_context_action_events.py tests/test_context_state.py`，全部PASS；真实SQL验证未增额外业务表，只用tickets和现有workflow payload。
- [x] **Step 5 — 记笔记并提交。** `feat: persist confirmed chat tickets with idempotent receipts`。

### Task 8: agent_tools顶置interrupt、多种pending与恢复协议

**Files:** Create `retailq/workflow/ticket_steps.py`, `tests/test_ticket_interrupt.py`, `test_ticket_resume_api.py`；Modify `workflow/agent.py`, `graph.py`, `contracts.py`, `pending.py`, `service.py`, `repository.py`, `retailq/api/workflow.py`, `tests/test_workflow_recovery.py`, `tests/test_router_pending.py`, `tests/test_router_resume.py`, `tests/test_router_orders.py`。

**Interfaces:** `TicketSteps(registry, repository, turn, *, deadline, emit)`、`async before_execute(state: dict, call: dict) -> ConfirmationGrant | None`。`ResumeTicketRequest`字段user_id/interrupt_id/request_key/confirm:bool=False/cancel:bool=False，confirm/cancel恰一true、extra forbid；旧ResumeOrderRequest继续接受原order_id/cancel请求。pending序列化带kind，订单旧格式默认order_selector，ticket_preview带ticket_type/description/tool_call_id/definition_hash/arguments_hash；接口仍`POST /api/conversations/{cid}/turns/{turn_id}/resume`。

- [x] **Step 1 — 查当前LangGraph interrupt/Command版本后写真实图红例。** `graph.astream`首次pause时handler_count=0、tickets增量0、无终态审计；有效confirm恢复后有工单号和一条成功审计；cancel恢复无工单并一条权限拒绝、ToolMessage含permission_denied。缺描述不显示卡。Schema校验失败直接工具结果、无预览。跨会话/旧interrupt/伪造confirmed/改payload拒绝；退款型聊天拒绝且引导专用入口。
- [x] **Step 2 — 跑红例。** `python -m pytest tests/test_ticket_interrupt.py tests/test_ticket_resume_api.py -q`；原pending只认order_selector FAIL。
- [x] **Step 3 — 实现顶置确认与resume。** tools节点改agent_tools，纯preflight和读取持久请求后才interrupt，任何record_tool_request/handler放后面；不catch GraphInterrupt。resume_claim按interrupt_id存map并兼容旧单槽，确认参数只取checkpoint/payload；恢复前重读本地权限和检查定义指纹，撤权/变化拒绝旧确认并审计。取消进入engine denial、归还模型解释本次取消，不走handler。活动deadline在暂停前保存，恢复只扣执行时间。多次确认同request_key重放原结果，确认/取消竞争只接受第一份claim。
- [x] **Step 4 — 跑绿及顺序恢复反例。** 上述命令加真实双暂停：先订单卡、恢复后工单卡、第二次恢复成功；断言两个interrupt_id不同、两个claim存在、remaining不增长。再测SQL已成功/回复断线后重放，tickets仍1；`tests/test_workflow_recovery.py tests/test_router_pending.py tests/test_router_resume.py tests/test_router_orders.py tests/test_router_refunds.py tests/test_context_tool_audit.py`回归PASS。
- [x] **Step 5 — 记笔记并提交。** `feat: pause chat ticket calls for verified frontend confirmation`。

### Task 9: 工单预览前端（Vibe Coding例外）

**Files:** Create `retailq/web/ticket-preview.js`；Modify `retailq/web/app.js`, `conversations.js`, `styles.css`。不添加前端TDD/code review任务。

**Interfaces:** `validateTicketPreview(value) -> object`；`renderTicketPreview(container, preview, context)`，context为isBusy/confirm/cancel/check；复用T8的pending/resume/SSE，不新增第二条创建工单API。

- [x] **Step 1 — 直接实现卡片。** 显示类型/问题描述，“确认提交”“取消”两按钮；提交时禁用，用户文本用textContent。原订单卡和旧动作按钮按原行为渲染，缓存pending按kind隔离。
- [x] **Step 2 — 接通恢复与核查。** ticket_preview/paused事件保存当前会话、turn和interrupt；请求体只confirm/cancel，不提交描述；断线保留request_key/原选择，先查turn状态，刷新从pending恢复，切换会话不串卡，加载中不可点。
- [x] **Step 3 — 直接页面验证（实现交付，GUI待用户反馈）。** 由助手可用浏览器或用户指南逐项演示缺信息追问→预览→确认带号、取消、双击、刷新/切会话、提交后断线核查，以及旧订单/投诉按钮。记录实际观察/待验，不编造GUI通过；可对JS做语法检查但不套前端TDD/code review。需用户手动操作时提供仓库指南，不默认写出权限范围外的桌面。
- [x] **Step 4 — 当场记录并提交。** `feat: show chat ticket preview and confirmation controls`；本任务跳过测试先行属于用户明确例外，不能扩展到后端。

### Task 10: 六项验收证明、一次后端review与finish交付

**Files:** Create `scripts/ch08_proof.py`, `docs/ch08-tool-system.md`, `docs/ch08-evaluation.md`, `docs/ch08-manual-acceptance.md`, `docs/superpowers/reviews/2026-11-16-ch08-code-review.md`；Modify `README.md`, `dev-notes/ch08.md`, `scripts/evaluate_plugin_tools.py`, `scripts/demo_tool_registration.py`及本计划任务状态。

**Interfaces:** `python -m scripts.evaluate_plugin_tools --cases ... --output ...`支持`--mode controlled|live`；`python -m scripts.ch08_proof --run-dir <path>`独立读取SSE/SQL/audit/PID/sourcehash而非信任report.ok；证据不齐exit1。`demo_tool_registration`在一个应用进程对象上注册示例并通过聊天请求证明主Agent使用，不由脚本直接绕engine调用handler。

- [x] **Step 1 — 写证明器反例并跑红/绿。** 在 `tests/test_ch08_proof.py`：删物流来源、删一条取消审计、把写retry_count改1、换应用PID、伪造ticket_no时proof exit1；完整受控工件exit0。该任务只对证明器代码TDD，不为文档写镜像测试。
- [ ] **Step 2 — 跑实际双进程及聊天验收。** 显式迁移3308验收库且保留原数据；启动同一客服PID+两个独立Server；A1运行中注册工具，A2三项业务MCP，A3扩展Server只重启该Server/补权限、应用PID不变，A4缺描述追问→确认→SQL一条工单/答案真号，A5取消→SQL零增量/audit权限拒绝，A6读超时两次/写超时一次与耗时。模型在对话确实使用，不以协议smoke替代；受控和live结果分栏，所有失败保留。
- [x] **Step 3 — 最终回归。** `python -m pip check`、完整 pytest 收集及分段验证、`python -m scripts.ch08_proof --run-dir <最终目录>` 均有报告。会话中断后按模块续跑，1005 项均有通过记录，五项环境跳过均单独补跑。前端按 T9 实际结果交付。
- [x] **Step 4 — 一次独立后端code review。** 使用requesting-code-review、固定基线b177c03和实现HEAD；规格/计划一并提供，排除T9前端实现；重点审查权限可绕过、重复写/超时、跨会话、审计异常、动态预算及MCP热发现。Critical/Important经作者核实后修复，代码问题先红后绿，Prompt问题拿冻结标签重评；不凭reviewer一句通过代替测试。保存结论且立刻补过程记录。见 [2026-12-01 评审](../reviews/2026-12-01-ch08-code-review.md)。
- [x] **Step 5 — 核对最终字节与本地交付。** 证据已按当前源文件哈希核查，代码和交付文档保存在本地 main。提供迁移、双 Server、客服启动、运行注册、新 MCP 权限补充及超时演示命令。临时验收进程已退出，保留数据卷和原始测试报告。真实模型与 GUI 状态见 Step 2。

## 计划自审与交接

T10 的 Step 2 已通过受控的六项 HTTP、双 MCP 和 MySQL 验收。真实模型六项端到端和浏览器操作待补，状态详见 [验收结果](../../ch08-evaluation.md)。

T10 将 `--mode controlled|live` 放在 `scripts.ch08_acceptance`，同时沿用 `scripts.evaluate_plugin_tools` 运行固定意图样例。端到端脚本启用独立 HTTP、MCP 和 MySQL 流程，意图评估保留原调用方式和报告格式。

作者自审记录：`docs/superpowers/reviews/2026-11-16-ch08-plan-self-review.md`。文档/API核查不是安装或功能验证；计划checkbox均待实施。用户确认本计划后调用executing-plans，沿用Native逐任务实施，不再要求用户重选架构、权限规则或执行方式。
