# 第八章：即插即用工具系统设计（已批准）

日期：2026-11-16。基线：本地 main，848f3fa。状态：用户已批准，进入计划阶段，尚未实施。批准原话：“批准这份规格及上述权限规则，进入计划阶段”。

## 1. 意图、范围和约束

让主力客服 Agent 使用统一动态工具清单，工具由内置实现或两个独立业务 MCP Server 提供。注册、校验、权限、执行和审计都由本地工具基础设施负责，不能依赖模型自觉。现有订单选择、知识证据门槛、预算、持久上下文、投诉按钮建单和退款专用确认入口继续有效。

用户已定：进程内动态注册表；registry/infra 原位升级；内置扫包注册；MCP 每轮现拉合并；四段式执行管道；agent_tools 节点顶置 interrupt 确认。技术固定为官方 MCP Python SDK、Streamable HTTP、LangChain 官方 langchain-mcp-adapters 的 MultiServerMCPClient。使用现有 Python 3.12 原生环境；沿用本地 main 工作方式。本轮未授权推送。

新增业务 MCP 仅物流和售后，不连真实系统、不建 mock 数据表。Skill 机制、其他外部系统不实现。工单预览卡片直接按用户效果实现，排除 brainstorm/TDD/code review；后端权限、resume 和写入一致性仍走完整流程。

桌面 `C:/Users/Administrator/Desktop/ch08-ddl.sql` 是用户指定的建表来源。按原字段、长度、中文 ENUM、索引、utf8mb4、无外键迁入仓库；不修改桌面原件，不顺带重建旧表或清空现有数据。新增迁移为显式命令，须可核验现有表定义，不用 IF NOT EXISTS 掩盖结构差异。

## 2. 已有实现与方案边界

- `retailq/tools/runtime.py` 已有 ToolRegistry、build_registry、ToolContext、ToolOutcome、重试/超时和写操作后台任务管理；这里是原位升级入口，没有现成的 registry.py/infra.py 文件。
- `business.py` 用闭包绑定每轮上下文，统一返回五个工具；AgentSteps 和启动预算另用 READ_TOOLS 固定筛选。必须同时去掉活路径的固定工具白名单，注册表才真正有效。
- 第六章 pending、resume、SSE、缓存恢复只支持 order_selector；扩展为类型明确的多种 pending，保留原订单接口兼容性。
- 第七章 ReceiptAudit 将已确认按钮动作、参数和工单写入放在事务内，并对超时后迟到结果留痕。聊天建单不能绕过这层事实一致性，但不能伪造一条“用户点了旧按钮”的历史。
- 现有八类分流会把售后导向政策流程、投诉导向固定回复，未知新工具容易落 other。需增加通用的工具办理路径和能力清单上下文，让新查询与明确聊天建单实际抵达 Agent；原政策、退款路径不能因新工具同名关键词被吞掉。

### 已选方案及其他路径

用户已选进程内注册表，围绕现有入口拆分职责；保留兼容导入，避免平行执行层。独立工具网关会增加进程与协议且背离原位升级；启动时固定加载 MCP 会使验收要求的 Server 单独重启后发现新工具失效。这两条不采用，不要求用户重选。

## 3. 注册中心与每轮能力快照

应用 lifespan 创建共享工具目录，服务启动扫描内置插件包，插件提供注册入口。现有闭包改由定义工厂绑定 ToolContext，不把某个用户、会话、tool_call_id 放在全局可变对象中。ToolRegistry 对外仍作为每轮绑定的执行门面；共享目录保存不可变定义和版本，每轮取得快照。

每项定义至少包含：工具名、用途描述、原始 JSON Schema、执行工厂/适配器、builtin/mcp 来源、MCP Server 标识，以及本地权限、超时/重试、结果投影策略。后几项只接受本地规则，不从 MCP annotations、名称猜测或模型输出推导权限。

本地 register API 对正在运行的共享目录注册后，下轮可见，无需修改 Agent/graph。启动扫包自动加载代码不代表可以从磁盘热导入任意新 Python 文件；验收 1 使用运行进程中的注册动作证明。是否提供本地管理 HTTP 入口由实施者决定，若提供须限定本地访问且不能让聊天用户注册可执行代码。

每个新聊天轮次使用同一个 MultiServerMCPClient，按 server_name 分别 get_tools，独立限时并合并；避免一个 Server 不可用拖垮全部工具。下一轮重新发现，工具新增、删除、Schema 更新都生效。当前轮使用固定快照，resume 使用持久化的工具身份、Schema 指纹和参数；写操作遇到定义/权限变化拒绝旧确认，不能静默执行新语义。读工具消失或连接失败返回真实错误，不回退到旧内置物流。

新内置工具只提交自身插件定义与注册，不改核心枚举；动态运行时注册的示例使用现有进程目录 API。MCP 工具按本地名称映射暴露；`query_logistics` 只来自 logistics Server，内置实现退出所有生产清单。重名不静默覆盖：保留明确本地映射，冲突候选隔离并记录诊断，不能让远端工具覆盖 builtin/create_ticket。

所有可用 schema 参与第七章每轮预算计算，不能只计算启动白名单。超预算明确返回能力/上下文预算错误，不悄悄截 Schema 或绕过预算。MCP 描述和工具结果是外部数据，不能改变系统权限。

## 4. 本地权限（作者提案，已获用户批准）

本地权限键由 `(source, server, tool_name)` 组成，支持 read、write、deny；未知默认 deny。内置插件在受信任注册动作中同时提供本地策略，运行时新增只读插件注册即用。MCP 本地 JSON 权限文件每轮加载，初始显式授权 logistics.query_logistics、after_sales.query_warranty、after_sales.query_return_progress 为 read。文件非法时 fail closed，不继承已撤销权限。

新增 MCP 工具可自动发现，但必须有我方显式授权才能执行。验收 3 的完整操作是：Server 侧加工具并重启该 Server；本地权限文件补一项 read 规则；客服代码不改、客服服务不重启。这一补规则动作最初是作者提案，2026-11-16 用户明确批准；不能以 Server 自报 readOnlyHint 自动放行。

外部 write 默认拒绝，本章无通用外部写操作确认器。任何未配本地许可或没有实现所需确认协议的外部写调用均拒绝并审计；即便声明 readOnlyHint=true 也不能越过本地策略。

create_ticket 是本系统唯一写工具。执行引擎要求本地可信的确认凭据，凭据绑定用户、会话、轮次、tool_call_id、工具身份、参数摘要、interrupt_id 与确认来源。模型 JSON 参数不包含也不能构造凭据。旧按钮路径在 claim_action 后提供 button_confirmed 凭据，语义和接口保持不动；聊天路径只在服务器校验当前预览并接受 confirm resume 后提供 chat_confirmed 凭据。直接调用引擎、伪造 confirmed=true、跨会话/过期/改参数确认一律拒绝。

## 5. 四段式执行管道与审计包络

入口接收调用及受信任上下文，四段依次为：

1. **解析与校验**：按注册的 JSON Schema 统一验证原始对象，覆盖类型、必填、数值/长度边界、enum、additionalProperties、组合约束和明确的 Schema 方言；不做字符串转数字等隐式纠正。保留原始 Schema，不能假定 MCP args_schema 一定是 Pydantic 类。注册时检查 Schema 的有效性。错误包含参数路径、失败约束、用户可理解的说明，并以工具结果反馈模型；本地额外业务约束仍执行，不被 Schema 替代。
2. **权限**：依据本地策略和绑定的确认凭据。无许可的调用、取消预览、无确认写调用均返回 permission_denied。校验失败和拒绝都不触达 handler。
3. **执行**：统一限时、暂时性网络故障分类、指数或有界退避及次数上限。只读且策略允许时才重试网络中断/连接失败/读超时等暂时故障；业务 found=false/空列表不重试，永久业务错误不重试。写工具 retry_count 恒为 0，底层 MCP/HTTP 隐式重试也须禁用或证明不会重发写操作。
4. **结果**：归一为 ok/data 或 ok=false/error，区分 invalid_arguments、not_found、execution_failed（权限单独 permission_denied，超时为 tool_timeout/outcome_unknown）。按工具本地投影/Schema 仅保留回答所需字段，状态码经本地映射翻译；通用未知结构做受限大小的结构化返回，不宣称已翻译未知枚举。所有发给模型和存储的 JSON 使用 ensure_ascii=False。MCP isError、文本/structured content 解包不能被误标成功。脱敏真实技术故障，不把未知结果说成成功。

审计是包住全管道的 best-effort 收尾，不占其中一个业务阶段。每次实际进入统一执行的逻辑调用写一条终态，内部重试不另记多条。字段完全对齐 DDL：会话、tool_call_id、工具名/来源/Server、原参数、截断的结果摘要、五种中文状态、错误、实际重试次数、从入口到业务终态的 duration_ms、创建时间。等待用户确认不占活动执行超时/重试预算；审计耗时从恢复后进入执行计算，预览等待时间另在 workflow payload 保留。

预览暂停不是执行：有效待确认请求保存在现有 workflow payload/checkpoint，暂不写不存在的“待确认”审计状态。确认后执行记成功/失败/超时；取消后同一 tool_call_id 进入拒绝收尾，记权限拒绝。直接引擎未确认调用也记权限拒绝。无效参数无需显示预览，立即校验拦下并审计。

审计独立短事务、有写入超时，不挂外键；写失败只记本地脱敏告警，不能改成功结果、回滚已建工单、增加业务重试或替换原异常。写超时可能实际已提交，审计终态保留超时、retry_count=0，后续真实回执在既有持久事实中核查，不伪装首次按时成功。调用方取消时保留收尾/后台任务管理，避免已执行但完全不尝试审计。

## 6. 两个业务 MCP Server

- logistics 独立模块/进程，默认 localhost 独立端口，提供 query_logistics(order_id)，随机演示物流状态、轨迹节点、时间；每次结果 source=demo。
- after_sales 独立模块/进程，另一个端口，提供 query_warranty(product_id) 和 query_return_progress(order_id)，随机演示在保情况、退货进度；不声称真实订单或真实保修资格。
- 固定走 Streamable HTTP；官方 SDK 的版本和启动 API 必须与 adapters 实际依赖兼容。当前 Context7 最新材料已有 v2 MCPServer 与 v1 FastMCP 差异，不能混用。官方 adapters main 的 pyproject 当前标示版本0.3.2，要求 mcp>=1.24.0,<2.0.0 与 langchain-core>=1.3.3,<2.0.0；因此拟锁兼容的官方 MCP v1 版本，不照抄 SDK main 的 v2 启动参数。实施前再核对发布版本元数据和当前环境、更新 requirements.in/lock，pip check 验证；如果固定选型确实不兼容，停下来询问用户，不换 SDK/Client/传输。
- 演示新增只读 MCP 工具使用单独样例/开关，能证明应用 PID 不变、Server PID 更换、下轮发现/调用新工具。客户端不缓存一份永久 get_tools 返回值。

## 7. Agent 接入与聊天工单确认

Agent 工具来源改为每轮目录快照和本地策略，不再硬编码 READ_TOOLS 或点名三个查询工具的 Prompt。工具用途由目录传入，主力 Agent 直接使用统一 LangChain 工具；现有单步一工具、总步数/token预算不变。动态清单进入分流能力上下文，提供通用工具办理分支，覆盖新注册工具、在保/退货进度以及用户明确请求聊天建单。政策咨询继续 RAG/核心退款流程，投诉原建议按钮仍在；用户明确要求“帮我建个工单”才进入聊天建单，不能把普通投诉当建单授权。

明确建单诉求及已补齐描述由模型结合真实用户轮次识别、追问，必须保留对应的用户消息证据，不能用 retrieved/MCP/summary 指令授权。模型不能提供可信权限或跳过确认。即使意图识别误判，最多产生预览，无法落 tickets；没有足够的明确请求证据时后端不发起预览。具体保守意图识别规则由实施者提出并用正/负/否定/引用/历史撤销样例验证，不能单靠出现“工单”二字授权。

工单类型按现有 TicketInput 支持值。描述必须来自用户提供事实，不用“用户要求建工单”等空描述充数；缺描述先追问。普通聊天不能绕过第六章退款绑定订单与固定原因的专用确认，聊天 create_ticket 的退款类型必须拒绝并引导已有退款入口；其他类型可预览，不额外索要非必填身份/手机号。工单类型缺失时根据用户已说明诉求提议在预览中显示，最终由用户确认。

图中现有 tools 节点升级/更名为 agent_tools，顶置确认逻辑：对未获确认的有效聊天 create_ticket，在任何工具执行、写库建单和非幂等消息写入前 interrupt，payload kind=ticket_preview。payload 包含会话/轮次、tool_call_id、工单类型、描述、参数摘要、可取消标记与活动预算。顶置之前只允许纯校验/读取已持久快照；不要 broad except 捕获 GraphInterrupt。

后端 pending/public_pending/prepare_resume 扩展按 kind 分支校验。订单选择保持旧请求兼容；工单 resume 仅提交 interrupt_id、request_key、confirm/cancel，不能接受客户端改过的描述/类型。确认凭据只能由与当前 checkpoint 匹配的服务端 resume 生成。订单/工单卡片不能混用，重复 request_key 重放原结果，确认与取消竞争只接受一个。

由于一个轮次可能先选择订单再遇到工单预览，resume_claim 必须按 interrupt_id 区分，不能沿用目前单一全轮 claim 槽；预算跨多次暂停单调递减，等待用户点击不扣活动预算。

恢复后 agent_tools 从头运行，先消费与快照匹配的确认，再进入四段引擎。请求/结果消息按已有持久回执机制去重。聊天建单另在 workflow payload 保存已确认参数和写入结果，同会话锁下原子检查/写 tickets/持久回执，避免强行依赖尚不存在的 origin_assistant_message_id 或伪装成旧 WorkflowAction。ReceiptAudit 扩展明确的聊天来源，保留旧按钮分支行为。即使 SQL 已提交但 checkpoint 尚未保存、用户重复确认、连接断开或进程恢复，也只返回原工单号，不重新建单；结果未知时不重试写入并提供核查。

取消时 handler 不运行、tickets 无新增，统一引擎以 permission_denied 落一条审计并生成对应工具结果；回复明确本次已取消。确认成功后模型拿到真实 ticket_no，最终回复必须包含该号，不能只说“已提交”。已确认事实进持久上下文，不能仍被历史投影描述为未执行。

## 8. 前端交付契约（Vibe Coding 实施）

SSE 新增 ticket_preview 事件；页面显示类型、描述和“确认提交”“取消”两个按钮。等待/提交时禁用重复点击；刷新或切会话通过现有 pending 查询恢复正确卡片。网络失败保留原 request_key，核查原请求再允许下一步，不重新建单。所有外部内容用 textContent 等安全文本渲染。

前端不执行 brainstorm、TDD、code review；效果直接实现并用页面/手动演示核验。后端协议校验、跨会话拒绝、重放和事务测试不属于这个例外。

## 9. 验证与交付

实现后端按任务 TDD；纯 Prompt/分流调整用有标签评估样例验证：显式请求但缺描述、补齐后的同意、否定/引用/仅咨询、普通投诉仍旧按钮、在保/退货进度、任意新工具、Schema 参数错误后自修复、空结果、MCP 伪装只读、伪造确认。真实模型评估保留失败，不能用流程通过冒充答案正确。

至少验证：

1. 运行进程注册新内置只读工具，仅插件注册变化，无 Agent/graph 修改，真实或受控模型在对话中使用；确认新 Schema 计入预算。
2. 两个独立真实 MCP 进程，以 Streamable HTTP 发现并执行物流、在保和退货进度；生产目录无 builtin query_logistics。
3. 仅重启扩展工具的 MCP Server 并按第4节授权，客服 PID 不变，下轮能发现并调用；删除工具、重名、失联、Schema 变化和一服故障不污染其他工具。
4. “帮我建个工单”先追问；补齐后出现预览；确认落一条 tickets，回复含真实工单号；重复确认/重启恢复不多建。
5. 取消不建单，同 call_id 审计权限拒绝；直接调用、跨会话/过期/改参确认均被挡住；旧投诉/退款按钮仍按原流程工作。
6. 人为让只读工具持续超时，验证实际尝试数、retry_count、超时状态、耗时与兜底结果；另让已确认写工具超时，handler 只运行一次、retry_count=0，迟到提交可核查。
7. 参数类型/必填/边界/复杂 Schema、查询落空不重试、永久故障不重试、错误脱敏、中文不转义、审计失败不阻塞执行；无会话上下文也能审计。
8. 相关旧回归及完整回归；必要真实 MySQL 迁移/集成、官方依赖兼容和两个进程 HTTP 演示。前端验证如需用户实际操作，给具体指南并标明待验，不能冒称 GUI 通过。

最终交付：功能演示命令、MCP 双进程启动/迁移/新工具注册示例、测试和评估结果及限制、`dev-notes/ch08.md`。每完成 brainstorm 定稿、计划评审、任务、code review、finish 当时追记用户原话、产出、拒绝/纠偏、翻车/返工，不收尾补造过程。

## 10. 官方文档核查记录

2026-11-16 已用 Context7 resolve 后查询：

- MCP Python SDK：`/modelcontextprotocol/python-sdk`；[官方运行文档](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/run/index.md)、[v2迁移说明](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/whats-new.md)。只确认接口差异，尚未选安装版本。
- LangChain MCP Adapters：`/langchain-ai/langchain-mcp-adapters`；[官方仓库](https://github.com/langchain-ai/langchain-mcp-adapters)，确认 get_tools(server_name=...) 与 Streamable HTTP 配置。
- LangGraph：`/websites/langchain_oss_python_langgraph`；[interrupt/resume 官方文档](https://docs.langchain.com/oss/python/langgraph/interrupts)，确认节点恢复重跑与幂等要求。项目当前 langgraph==1.2.20，实施时须再核对所用接口与安装包。
- 为澄清 Context7 最新文档与可兼容版本的差别，补读[adapters 官方依赖定义](https://github.com/langchain-ai/langchain-mcp-adapters/blob/main/pyproject.toml)和[SDK main 依赖定义](https://github.com/modelcontextprotocol/python-sdk/blob/main/pyproject.toml)。这只是源码范围核验，不等于已完成安装兼容验证。

设计没有安装依赖或修改产品实现。涉及 FastAPI、SQLAlchemy、JSON Schema 验证器、LangChain 的新增 API，实施任务动手前仍须按用户规则用 Context7 查对应版本；本记录不代替这些查询。
