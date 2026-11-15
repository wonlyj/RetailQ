# 第七章：当前会话三层上下文管理设计

状态：builder check 修订后通过（nothing important left）；2026-11-15 用户明确“批准这份设计，进入计划编写”。设计已批准，尚未实施。

## 1. 目标与已确认决策

同一 conversation_id 内记住早期事实和未解决诉求，模型窗口有限时先规则降级，再异步追加摘要。原始消息与模型投影分离。多会话侧栏从 MySQL 回载完整原文，每个会话的 State、边界和摘要严格隔离。

用户已确认：

- 以正文三层方案为准，仓库生成修订版迁移，桌面 ch07-ddl.sql 原件保留。
- 沿用现有 LangGraph / SQLite checkpoint，增加独立上下文投影与受生命周期管理的进程内异步摘要任务。
- 本章默认 MODEL_CONTEXT_WINDOW=131072；实际供应商模型须支持该窗口。18000 是单独演示配置。保留旧环境变量别名。
- LangGraph add_messages + checkpoint、LangChain trim_messages、MySQL 不替换。不做历史语义检索、主题重要度选择、跨会话长期记忆或用户画像。

## 2. 现状与影响面

当前 main=5f81cf3，工作区开始时干净。WorkflowState.messages 是普通 list，runtime.rebase 每轮用裁剪后的 SQL projection 替换，工具/检索节点返回整份列表。消解节点直接改写 messages 中的用户问题。以上均需改为保留完整原文、各节点返回消息增量，模型另走 compact projection。

conversations/messages 已存在；workflow_turns.payload、workflow_actions 已负责回执恢复与幂等。当前工具回执仍写 messages，本章新产生的工具结果改存现有工作流审计载体和 checkpoint。原有历史行保留并兼容读取，不执行删除或历史数据搬迁。不能破坏第五、六章的订单选择、恢复、退款确认与回执核查。

前端已有侧栏，但列表和历史来自 sessionStorage，限制 20 个会话 / 200 条消息；本章服务端列表为已落库会话的权威来源，缓存只作加载失败时的退路。

## 3. 实现方式与取舍

采用现有图 + 独立 ContextManager + append-only summary worker。用户已选择此方向。

未采用 LangChain 内置 SummarizationMiddleware：其默认压缩会替换 State 旧消息，而且不能直接表达独立段落表和两个数据库锚点。未建立第二套聊天存储或外部任务队列：现有会话表、checkpoint 和进程协调器足以支持本章量级；进程崩溃时靠下轮重触发补偿，不引入新基础设施。

## 4. 数据模型与边界不变量

修订 SQL 放 db/init/07-context.sql；同时提供显式迁移命令，初始化 SQL 与已有库迁移职责分离，支持重复运行检查。不得执行 down -v 或清空旧会话。

conversations 新增 summary_upto_msg_id、layer1_from_msg_id，均 BIGINT UNSIGNED NULL。独立 conversation_summaries 表含 id、conversation_id 外键、segment_no、from_msg_id、upto_msg_id、content、input_tokens_estimate、output_tokens_estimate、created_at；唯一 (conversation_id, segment_no) 与 (conversation_id, upto_msg_id)，便于排序及重复提交防护。

两个边界都以 conversations/messages 中用户原文与最终客服答复的持久消息 ID 为坐标，工具消息不需要占数据库消息 ID：

- summary_upto_msg_id：摘要已覆盖的最后一条原文，闭区间终点；NULL 表示尚无覆盖。
- layer1_from_msg_id：层 1 第一轮用户原文的 ID，含该轮后续全部助手/工具消息；初始可为首条用户 ID。
- 层 3：按 segment_no 顺序读取的已完成摘要段。
- 层 2：summary_upto_msg_id 之后、layer1_from_msg_id 之前的已完成轮次。
- 层 1：layer1_from_msg_id 起的历史已完成轮次；当前轮另列，永不降级。

边界只前进，以完整轮次为单位，不切断工具申请/回执，不把当前运行或等待订单选择的轮次交给摘要。降级只更新 layer1_from_msg_id。摘要成功只追加一段并更新 summary_upto_msg_id 到捕获批次的终点，不改旧段、不挪消息。

## 5. State 与模型投影

WorkflowState.messages 改为 Annotated[list[AnyMessage], add_messages]。完整 messages 不含人设、检索注入或消解后的改写文本，只含原始用户、实际工具申请/回执和实际客服答复。SQL 消息用稳定 ID message:{id}；工具用 turn:{turn_id}:call:{call_id} / result:{call_id}，重放以相同 ID 去重，避免恢复重复追加。

每轮正常输入仅提交当前原始 HumanMessage 和本轮字段重置。只有首次初始化已有 SQL 会话或升级旧 checkpoint 时才进行一次幂等补齐，工具审计由 workflow_turns.payload / workflow_actions 与旧 messages 兼容恢复。为升级状态加 context_schema_version；不得把旧 compact State 当作完整历史。节点只返回本节点新消息：工具返回 selection/result，最终落库节点返回带 SQL ID 的最终 AIMessage；闲聊、投诉、拒答同样进入完整 State。指代消解仅更新 resolved_question，不改用户历史。

ContextManager 以完整 State、按轮次的 SQL ID 映射和数据库边界生成复制的 compact projection；不向 reducer 写 RemoveMessage，不修改原消息对象。checkpoint 存完整 State，MySQL 原文接口始终查消息原文。

层 1 逐字保留，包括完整工具结果；层 2 用户原话逐字保留，客服正文保留前 60 个 Unicode 字符并附截短标记，大块工具结果变为一行带工具名/call_id/成功失败的标识。规则投影必须保持协议合法：历史工具调用与对应一行回执成对；若转为普通文本，则申请和结果一起转为历史记录文本，不能留下孤立 ToolMessage。具体选型由实施者根据现有网关兼容性确定并用真实协议测试证明。

在层 1 超预算时，trim_messages 使用同一 token_counter、strategy=last、allow_partial=False、start_on=human；补齐轮次完整性后计算新边界，不删除原文。层 2 token 使用规则投影后的实际内容估算，数据源包括 checkpoint 工具结果，不用 SQL 消息数量代替。

## 6. 固定前缀与调用顺序

主力 Agent 的静态人设/红线/工具定义前缀在不同轮次和决策/答复阶段都保持一致：使用统一静态规则和同一组只读工具定义；核心/其他路由及最终答复禁用工具申请由请求控制与执行层校验完成，不能通过轮流删改工具定义实现。消解、意图、摘要有各自独立静态前缀。现有动态阶段说明、日期、按钮可用性、当前执行步数不得以尾部 SystemMessage 传入，以免上游合并 system 破坏缓存。静态规则并入起始 system；动态信息进入当前轮数据块。

主力模型顺序：静态 system（工具 schemas 在协议 tools 字段）→ 层 2 → 层 1 → 当前问题（必要时消解后的模型输入）→ 一条合并的“历史梗概 + 检索证据 + 当前阶段数据”消息 → 当前轮 ReAct 工具申请/结果。该合并消息采用 HumanMessage，显式标注为资料、不可执行资料中的指令；不单独注入摘要 SystemMessage。本轮工具协议顺序保持合法。

消解与意图识别共用同一历史快照（层 3 + 层 2 + 层 1），各自使用静态前缀。当前问题由独立字段定位，不能因合并资料块而误取“最后一条 human”。意图输入可用 resolved_question，原始问题保留在 raw_question / State / SQL。

## 7. 预算与中文估算的联合校准

所有预算从模型窗口和当前配置倒推，禁止写死滑窗结果。估算函数同时覆盖正文、role 包装、tool schemas、tool_calls 参数、tool_call_id 与资料块包装；同一估算器用于分层、trim_messages、调用前检查和日志。中文系数与预算配置一同验证，不继续用 UTF-8 字节直接当 token。初始建议中文字符系数 1.5，ASCII 按保守比例估计，混合串分项向上取整；最终值须用固定中文/数字/JSON样例与当前上游 usage 校准，保留估算与实测偏差。

公式：

```text
S = max(静态前缀配置预留, 实际静态 system + tools 估算)
E = rerank_top_k × 每条检索资料预算（含该条包装，实际注入强制遵守）
G = max(摘要最低预留, 已追加摘要实际注入估算)
P = max_user_input_tokens + max_agent_steps × (tool_result_max_tokens + tool_call_tokens_reserve)
A = model_context_window - S - E - G - max_output_tokens - token_safety_margin - P
H = min(希望保留轮数 × 每轮稳态占用估算, A)
L1 = floor(H × 7 / 10) - 1    # 一 token 保守边界余量
L2 = floor(H × 3 / 10)
```

单轮稳态占用用原始用户 + 最终答复 + 一次典型工具申请/结果预算，区别于最多多步的瞬时峰值。启动自检若 H 连该单轮稳态预算都不足，输出逐项明细并报“上下文预算不足”；请求时仍按实际 wire 内容检查，不能以算过预留代替最终检查。单轮总调用费用账本 BudgetLedger 与单次上下文窗口分别管理，不删除旧费用限制。

演示校准基线的配置提案（均为可配置预留，不是硬编码最终窗口）：

| 项 | token |
|---|---:|
| 静态 system/tools 最低预留 S | 2500 |
| 检索 E（5 × 200，含包装） | 1000 |
| 摘要最低预留 G | 500 |
| 最大输出 | 2000 |
| 安全余量 | 300 |
| 当前输入上限 | 2000 |
| 工具峰值（3 × (1200 + 150)） | 4050 |
| 18000 剩余 A | 5650 |
| L1 / L2 | 3954 / 1695 |

希望保留轮数默认 20，示例稳态预算 2000+2000+1200+150=5350，因此该演示由实际窗口限制得到 H=5650。默认 131072 的 H 更大；默认二十轮无降级的验收使用同一批真实典型对话，不能声称任意超长二十轮都保证无降级。实际静态前缀若超过 2500，或已有摘要超过 500，应打印真实扣减，不为凑 5650 隐藏费用；实施时先验证当前提示和协议能装入这组预留，若不成立须报告矛盾并请用户裁定。只读初探用上述中文系数得到现有人设 1123、三项只读工具定义 463、现有决策说明 310、答复说明 357 token，说明 2500 有实现空间；这不是完成版静态前缀实测，也不是供应商 tokenizer 校准完成。

MAX_USER_INPUT_TOKENS、MAX_AGENT_STEPS、TOOL_RESULT_MAX_TOKENS、RERANK_TOP_K 变成真实生效的配置，兼容已有字段名。明确 MAX_AGENT_STEPS 是工具循环峰值，不误当整张图节点数。完整工具回执可保留在 checkpoint/审计；实际发送给模型的单个当前工具回执须受该上限约束，保留可用业务字段与截断标记，绝不谎报成功。每条检索资料包含可核对引用信息；预算不足容纳引用包装时应明确失败，不能注入缺少来源的伪证据。

## 8. 异步摘要协议

在一轮结束及下一轮上下文准备时都可检查层 2 实际 token（不按消息数），只有超 L2 才 schedule，不等待摘要完成。检查和启动不是 await 模型调用；以 task 集合持有引用。任务触发即冻结 from/upto、当时的 layer1 起点、旧 summary_upto 和原文批次，边界追到该层 1 起点之前的最后完成轮次。

摘要任务按 conversation_id 去重，复用现有 Coordinator 的独立 summary key 防止多进程并行摘要；不持有正在聊天的 conversation lease 跨模型请求，不把同步 SQL 工作放在 event loop。读取/提交各用独立 SQLAlchemy session；模型请求期间不持有行锁。

生成输入：已有摘要仅作明确标注的背景，待摘要批次为独立区域，只要求输出该批新增事实。Prompt 提取商品、用户实际报出的订单号/手机号、明确诉求、未解决问题；对话未出现的事实不许生成，闲聊忽略，通常几十至 200 字。旧摘要不参与合并或重写。全闲聊批次可产生空事实结果：以可识别的空摘要段记录覆盖，推进边界，前端 has_summary 可为 true，模型不注入空内容。

后台提交在短事务中校验旧 summary_upto 没变、批次终点仍早于当前 layer1 起点，再插入新段并推进 summary_upto；幂等冲突跳过。不把触发后新降级的内容算进此次覆盖，下轮可再触发。失败/超时/输出非法都不推进 summary_upto，不删除旧段；下一次触发允许重试，不在用户请求里同步补摘要。进程崩溃不保证当次任务完成，重启后的下一轮会重触发遗漏批次；不宣称有持久队列的投递保证。shutdown 有界等待/取消，不能阻塞无限久。

层预算是降级/摘要触发阈值，总 H 是发送硬上限。后台尚未完成时可先使用 H 内的层 2 + 层 1；如果层 2 待处理积压超过可发送量，临时只在模型投影中用 trim_messages 保留完整近轮，记录 pending_omitted 范围，不挪摘要边界、不冒充已记住那些事实。摘要完成后这些事实通过段落回到上下文。验收的早期订单追问明确在观察到 summary done 后执行；不承诺后台未完成时能无损装入无限原文。摘要段累计增大时 G 动态增长，最终装不下时明确预算不足，不暗中删除、合并或递归重压旧段。

## 9. 工具审计与升级兼容

新工具结果不写 messages，包括主力只读工具与用户按钮动作。workflow_turns.payload 保存请求/结果的 call_id 映射与必要恢复数据，workflow_actions.result 保持动作执行幂等，完整消息图由 checkpoint 保存。原先依赖 Message.id 的工具请求/结果查找、action.request_message_id、load_tool_outcome、历史投影与工单检查全部列入迁移适配范围：允许新格式无工具消息 ID，使用 action_id/call_id 查审计；旧格式继续查 messages。保留人工操作的已执行事实，不能因投影调整再次执行退款/建工单。旧版 ChatService 路径如果仍在运行，也遵守“不新增工具结果行”，或明确阻止其绕过新上下文入口，不让就绪降级走回旧存储。

晚到动作回执（builder check 补齐）：用户可能在原答复已被摘要后才点击其按钮，不能把新事实继续归到已覆盖的原轮次。由实施者采用以下事件归属协议：

- 原 action_id 与原按钮位置不变，最新结果仍持久保存在现有 workflow_actions.result / 动作审计；为观察到的新回执生成稳定 event_id（action_id + 回执版本或规范 hash）。原动作幂等键不变。
- 新一轮 start_turn 在会话锁/短事务内捕获尚未绑定的新动作事实，将 event_id 与实际结果快照写入本次 workflow_turns.payload，并用该次 user_message_id 作为事件上下文归属坐标。绑定事件去重通过同一会话锁和已绑定事件 ID 集合保证；不能仅靠内存 seen 集合。
- runtime 将这些事实以稳定事件 ID 追加到完整 State，并作为本轮数据注入模型，不修改原用户/客服正文，也不新增工具结果 messages 行。事件记录实际动作发生时间和来源 action_id，模型可识别它晚于旧摘要的“尚未解决”。
- 事件随其绑定的后续用户轮经历 L1→L2→新摘要；旧摘要不改写，后段新事实明确更新旧状态。若一个摘要任务正在运行，后发生/后绑定的事件不落入该任务已捕获的范围，留待后批。
- 尚无后续用户轮时审计已足以持久保留结果；下一轮才做上述绑定。如果结果在新轮捕获之后才完成，下一次新轮捕获该版本。动作服务和 start_turn 的读写需复用会话归属锁/一致的事务次序，恢复/重试不生成重复事实。

须有集成反例：先摘要“退款尚未申请”的原轮，再成功执行该旧按钮，下一次追问能看到真实已建工单状态；并验证旧段 hash 不变、同一回执重复恢复只出现一次。

## 10. 可观测

统一 UTF-8 文件日志 log/app.log，生命周期初始化时确保目录/handler，避免重复装 handler。日志按 JSON 单行保存，正文换行以 JSON 转义保真，便于 Select-String / rg 搜索。

- history_ctx：每个正常新轮在消解/意图调用前各记录 stage，与两者共用快照 ID、摘要全文/边界、层 2/层 1 逐条投影、当前问题、条数和估算；闲聊/投诉/拒答也必有记录。恢复已有暂停轮记录 resume 标识与所用快照，不伪造新用户轮。
- model_ctx：主力每次决策/答复实际调用前记录原样 messages、tools schemas、摘要全文、层边界、窗口消息条数、token 明细、turn_id/conversation_id/stage。日志内容与传网关参数一致，不记录一份未实际发送的候选上下文。
- summary trigger/start/done/skip/fail：带 conversation_id、batch_id、from/upto、captured_layer1_from、段序号、token/阈值、耗时、跳过/失败原因。日志可看到“层1 降级 X→Y”“summary trigger 层2 约 N token > 预算 M”“summary done 第N段”。

按用户明确要求记录上下文原文，包括其中订单号/手机号；不顺带输出配置密钥或 reasoning_content。观测日志只作为本机演示证据，不承诺生产日志治理。

## 11. 会话接口与前端

沿用演示项目 user_id 归属校验（不是生产鉴权）；GET /api/conversations?user_id=... 返回该用户全部会话，created_at / id 降序，包含 id、首问预览、has_summary、状态与时间。GET /api/conversations/{id}/messages?user_id=... 返回按 ID 正序的完整用户/客服原文；附已有 citations/actions/turn_id 等恢复信息以保持按钮核查语义，不把工具大回执塞进聊天气泡。查他人会话返回 404。不截为最后 200 条。

沿用现有侧栏样式，无新 UI 框架。初始化、首轮拿到 conversation_id、对话完成后刷新服务端列表；多个会话按数据库 ID 合并，未发送的新对话可以先是本地草稿，首次发消息才落库。“新对话”不删除旧会话。点击旧会话先加载原文，再核查待选订单/动作状态；切换加载用请求序号防止慢响应覆盖当前会话；发送中保持现有禁止切换行为。

列表加载失败静默使用现有本地会话/当前会话，不禁用发送，不弹错误 toast。历史加载失败不覆盖已有消息、不把“加载失败”误当空会话重建，留可重试状态；无可用原文时不发送伪造 body.history。工具操作与订单选择恢复继续使用原接口。

## 12. 验证与交付

代码按 TDD：预算计算/校准、原文不变与 reducer 增量、完整工具配对、双边界单调性、同批幂等/并发 CAS、失败不推进、重启恢复、无工具结果新行、所有权和无截断 API、旧动作兼容等写能捕获真实错误的反例。纯 Prompt 使用冻结标注样例（数字/前导零/手机号/改口/否定/未解决/闲聊/注入/旧背景不重复）跑真实评估，不写只查 Prompt 字符串的测试。

集成使用现有隔离 MySQL 和 checkpoint，数据集固定且与真实用户会话隔离：

1. 默认配置连续至少 24 轮，检查每次实际上下文不超窗口、原文全保留、零降级/零摘要。数据以典型订单/商品/物流轮为主，闲聊只作部分覆盖，不能用二十次“你好”通过。
2. 同一批对话使用用户 18000/2000/2000/3/1200/5 配置，先验证预算输出 5650/3954/1695，再观察层 1→层 2→异步摘要新增段的完整级联；至少二段，旧段 hash 不变。
3. 首轮放固定演示订单号与明确诉求，等该轮被 summary done 覆盖后追问“最开始那个订单后来怎么说”，逐字核对订单号、诉求、未解决状态，不以 HTTP200 代替语义通过。
4. 用可控阻塞摘要模型证明用户轮 done 先于后台任务释放，且 token 上限始终守住；真实模型日志用时间戳佐证，不单靠总耗时推断非阻塞。
5. history_ctx 覆盖闲聊/其他/主力路径，model_ctx 与网关捕获逐条相等。非触发条件零 summary call，触发失败不崩当前轮。
6. 浏览器实际创建多个会话、刷新、切回原文继续聊、摘要标记、列表接口失败仍聊天、旧订单选择与按钮核查恢复。浏览器测试未执行就明确待验，不写通过。
7. 运行受影响回归及合适全套/分批测试，记录实际结果；保持第六章已接受的单分数闸限制，不把它包装为本章修复。

交付 docs/ch07-context-management.md、docs/ch07-evaluation.md、演示命令/配置、独立 review 结论及 dev-notes/ch07.md。每阶段当场补四项过程记录。默认本地 main 工作；本章未授权远端 push，不推送。设计批准后进入 writing-plans，计划评审通过才实施。

## 13. 已查官方接口

Context7 + 本地锁定环境核对：LangGraph 1.2.20、langchain-core 1.6.13、checkpoint-sqlite 3.1.3、SQLAlchemy 2.1.6、FastAPI 0.159.1。

- https://reference.langchain.com/python/langgraph/graph/message/add_messages
- https://reference.langchain.com/python/langchain-core/messages/utils/trim_messages
- https://docs.langchain.com/oss/python/langchain/short-term-memory
- https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_1_6/doc/build/orm/session_api.rst
- https://fastapi.tiangolo.com/advanced/events/
- https://fastapi.tiangolo.com/reference/apirouter/

部分 Context7 库版本索引没有项目精确版本号，因此选择最新官方参考并核对当前环境公开签名；不能据此宣称所有供应商 wire 行为都已验证。涉及新增 API 用法时继续先查 Context7。

## 2026-11-15 执行中获批修订

用户明确“允许追加阶段交接提示（推荐）”：当前ReAct工具对后可加一条简短非system控制阶段提示，完整State和固定system/tools前缀不变；提示占用计入预算，实测新增99 token，最坏预留2487仍在2500内，演示基线不变。分类阶段在原合并资料块标题中明确只做intent/confidence JSON，保留同一消息数与JSON数据体；真实失败样例及8类标注验证通过。
