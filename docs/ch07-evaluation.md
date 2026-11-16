# 第七章验证记录

状态（2026-11-16）：用户裁定“保持范围，明确列两项语义未过”，按此范围收尾交付。后端与前端实现、一次独立全章review及8项Important修复已完成；两配置各32轮结构通过、语义各30/32，C23/C31仍为FAIL，未修改评分或放宽验收器。实际网页验收由用户执行，尚未确认，不能标为语义及GUI全项通过。

固定数据：`evals/ch07_summary_cases.jsonl` 24条事实摘要样例；`evals/ch07_conversation_cases.jsonl` 32轮同一长会话，default/demo必须使用同一SHA。均为开发用合成数据。

- T1真实token校准16个固定样例估算保守，报告 `artifacts/verification/ch07/T1/calibration-a/report.json`。
- T6真实物流协议探针3次主力请求，实际system/tools前缀一致，初始H5650，证据 `artifacts/verification/ch07/T6/live-protocol-a-proof.json`。
- T7真实摘要24/24经作者逐条语义核查通过，报告 `artifacts/verification/ch07/T7/summary-a/report.json`。未标注时待审退出2，标注后review退出0。保留原响应、usage和回执hash。
- T7事件门闩证明用户done不等待摘要；真实子进程证明同host独立摘要互斥和重启重试。后台运行机制最终22 passed。
- T8只读接口25会话/240原文、大小写所有权、无模型/预算不足可读、损坏元数据原文可见，具名回归6 passed。
- T9实际原生控制器Node VM防串、完整回载、故障退路及既有动作回归21 passed。此结果不代表浏览器GUI通过。
- T10本地受控HTTP跑32轮，加强后的结构proof通过：`artifacts/verification/ch07/T10/controlled-c/report.json`；受控答案不作真实业务语义验收。独立proof核对冻结问题、SSE/SQL/有序checkpoint、逐轮共享历史、实际HTTP调用及token重算、原文滑窗和摘要段持续性，不以HTTP成功代替这些关联。

全套第一次单进程和批次a受到系统提交内存不足中止，无完成报告的不计通过。用户授权关闭NVIDIA Overlay后原大块内存释放。第七批超时350秒后扩大观察上限，实际104 passed/366.10秒，并非产品卡死。作者评审修复提交49715fe完整回归为 **915 passed、4 skipped，752.72秒**，证据 `artifacts/verification/ch07/post-review-full.xml`；四项均为需显式3309故障库的旧并发测试，未计通过。之后resolver资料块阶段标题纯Prompt变更，31项受影响回归通过、两条真实失败输入2/2恢复合法JSON且含义不变；最新树完整回归另存 `final-tree-full.xml`，当前仍在运行。

真实demo-a在第2轮控制协议失败；原始重放证实DeepSeek将非JSON最终回答遮为空格，即使finish_reason=stop。Context7官方说明确认此行为。三个静态Prompt变体未修复；工具对后非system交接提示在同一失败输入恢复严格actions JSON，用户明确批准此设计小修订。增加99 token预留后完整静态+运行时最坏预留2487≤2500，初始5650/3954/1695保持。纯Prompt候选未直接写入生产。

demo-b上游调用失败、demo-c因旧RAG策略绑定8192预算而安全拒绝。所有失败报告保留，不以HTTP200/SSE建立成功冒充业务通过。现为两配置分别用既有固定相关性校准数据准备策略，保留原置信度闸，不调整为更宽松阈值或额外LLM裁判。

后续demo-d第16轮、default-a第21轮的意图控制空白，以及final-demo-a第26轮、final-default-a第17轮的指代消解无效JSON均保留失败报告。阶段资料块标题明确只输出当前控制任务；官方DeepSeek意图JSON关闭thinking后八类真实样例8/8，resolver仅加标题、保持原thinking。均未放宽解析、换模型或挪动system前缀。final-demo-b/default-b为沙箱外呼失败；final-demo-c第3轮嵌入服务不可用，未算通过，完整新运行final-demo-d及final-default-c进行中。

校准的默认查询采集脚本保存在 `artifacts/evals/ch06/ch07-default-frozen-queries-c/collector.py`，报告记录查询来源、SHA、续采来源和重试错误。默认策略使用同模型/Prompt/cap已捕获的冻结扩写查询，在实际默认配置重跑24次检索；这不是独立的默认扩写质量测量。相关性策略每配置15题×4策略共60个真实候选，逐种top结果核查；第六章单分数闸的既有误拒/误放局限保持，不宣称本章改造。

独立review报告：`docs/superpowers/reviews/2026-11-15-ch07-code-review.md`，固定范围5f81cf3..305b1bc；0 Critical、8 Important均红→绿修复；1 Minor暂缓（独立resume/replay事件关联），已有恢复后模型上下文与checkpoint可核查。没有第二次独立review。

运行、结构证明、语义复核命令见人工指南。最终真实长会话结果完成后追加；前缀稳定只说明结构稳定，不代表供应商缓存命中。24条摘要和32轮长会话均为本地合成评估，不代表线上泛化或真实业务系统验收。

## 2026-11-16 阶段证据

- c218542完整树再跑：`artifacts/verification/ch07/final-tree-full.xml`，915 passed、4 skipped，749.55秒；`pip check`通过。
- `T10/final-demo-e/report.json`：32轮全部done、独立proof通过；初始5650/3954/1695，64条history_ctx、50条model_ctx，降级16次、两段追加且旧段不变，C32恢复1001物流。4次summary_output_invalid已记录且未错误推进锚点，后续轮重新触发后成功；非阻塞机制另有T7门闩证明。
- 作者逐条语义标注30/32通过；C23未回答工具范围、C31未回答处理状态回顾，都被既有RAG保守拒答。`review`退出1，保留FAIL。已向用户提交验收范围裁定，未自行免除失败项。
- `T10/final-default-d/report.json`第7轮严格拦截[n1]占位引用。失败实际wire仅替换数字引用Prompt，两次真实重放均输出合法[1]/[3]且保持未知条件与无执行；`citation-prompt-eval.json`及`citation-prompt-review.json`保留原文和作者核查。生产Prompt修订e2de14e，相关30项回归通过，实际启动静态与最坏阶段合计2397≤2500，初始预算保持5650。引用校验没有放宽。
- e2de14e最终完整回归保存为`numeric-final-full.xml`，当前仍运行；重新启动的两配置用新目录验收。final-demo-f/g的即时上游错误保留，独立同输入两次HTTP200探测正常，尚未确认原始故障原因。诊断入口只记录异常类型和状态，不改业务行为；若用于最终运行，会另附入口SHA。

最新数字引用Prompt的演示报告为`T10/final-demo-h/report.json`（e2de14e）：32轮done，独立proof通过，作者语义30/32通过，仍保留C23/C31为FAIL，整体review退出1。64条history_ctx、50条model_ctx、15次降级、2段追加，3次摘要输出校验失败已留痕并在后续轮重触发，最终C32找回1001及其物流未核实事项。实际主力输入估算峰值9068，未超18000窗口；这不是供应商真实token峰值。报告附脱密诊断入口路径与SHA，仅记录异常类型/状态，不改调用结果。

## 最终自动验证结果（2026-11-16）

| 项目 | 证据（均在artifacts/verification/ch07下） | 真实结果 |
| --- | --- | --- |
| 最终代码e2de14e完整回归 | numeric-final-full.xml | 915 passed、4 skipped，743.35秒；未启用3309故障库的4项明确跳过。 |
| 演示18000窗口 | T10/final-demo-h/report.json | 32轮done；proof退出0；初始5650/3954/1695，15次降级、2段摘要、最早1001回忆正确。语义30/32，review退出1。 |
| 默认131072窗口 | T10/final-default-e/report.json | 相同冻结32轮done；proof退出0；零降级、零摘要，完整原文回载。最早1001回忆正确。语义30/32，review退出1。 |
| 真实摘要样例 | T7/summary-a/report.json | 24/24作者核查通过；不代替线上泛化。 |
| 依赖/字节核对 | 本轮pip check、文件SHA与git diff --check | 无依赖冲突；桌面指南与仓库副本SHA相同，原桌面DDL SHA未变。 |

未过项保持原冻结题意和失败标注：C23询问工具范围、C31回顾未确认动作状态，都被既有RAG分流保守拒答，没有正面完成问题。结构正确不能代替语义完成，报告不因“本章不改第六章闸”而自动改PASS。用户已明确选择保持本章范围、将两项语义未过列为既有限制交付，因此关闭范围裁定，继续T10和finish收尾；这不表示两项语义已通过。GUI未验、独立resume/replay日志Minor暂缓。全部执行裁定另存docs/ch07-native-rulings.md，原始账本与探针将在清理本计划技能目录前归档到artifacts/verification/ch07/native-execution。

## Finish（2026-11-16）

按用户最终裁定完成本章范围内交付，保留本地main、不推送。T10最终协议回归7 passed，两个proof本轮再执行均通过，最终实现字节与915 passed/4 skipped全套的测试树一致；收尾只改文档。Native临时目录182个文件已逐文件SHA256比对归档至`artifacts/verification/ch07/native-execution`，清单为同级`native-execution-manifest.json`，随后仅删除本计划技能临时目录。16条裁定和1项暂缓Minor均保留，其他计划目录、具名卷、原始历史、checkpoint与全部成功/失败报告保留。本任务18807/18808验收进程已退出并核对，人工指南端口可重新启动。

本次开发finish不等于全项验收通过：两项语义未过仍为FAIL，GUI待用户反馈，4项故障库测试明确skip。
