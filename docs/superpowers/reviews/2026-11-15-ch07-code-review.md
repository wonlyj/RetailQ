# 第七章独立代码评审

固定范围：5f81cf3..305b1bc。2026-11-15，单次fresh-context gpt-6-astra只读评审，无子评审。Native作者逐项核对 owning source 后按实际用户影响全部维持Important，Critical=0。

## 发现与处置门槛

1. Important：未配对历史tool_calls进入模型协议；v7缺失旧消息追加在较晚答复之后。history.py:69/87、runtime.py:134。保留审计/完整State，在投影标记未确认；恢复顺序应与持久记录一致。
2. Important：context_action_event被L2通用60字符规则截掉status/ticket_no。projection.py:31。旧摘要未更新时会错报工单状态。
3. Important：无WorkflowTurn的旧用户孤行在HistoryLoader视为终态，在complete_ranges却无终点。repository.py:36。永远卡住L1降级。
4. Important：07-context.sql缺Git字节属性；core.autocrlf=true检出后CRLF导致迁移SHA拒绝。需按既有04/05/06保护DDL原始字节。
5. Important：历史API仅恢复WorkflowTurn引用，清除第四章rag_finalization/rag_evidence引用及tool_call_id，旧[n]不能核查。
6. Important：selectSession加载期间缓存按钮/选单仍能点击；旧选单先写selection/request_key，随后send静默因加载退出。需在任何本地写入前阻断未核查控件。
7. Important：结构proof接受缺少model_ctx、仅一份audit、全部原文相同的假报告；需冻结问题/SSE/SQL/有序checkpoint关联、实际调用日志、共享snapshot、逐轮边界、旧段保留。
8. Important：验收app.log复制整个时间段其他会话原文。必须先按本运行身份/轮次/摘要批次筛选再写工件。

Minor（暂缓）：暂停恢复路径补独立resume日志事件，区分初次恢复/重放并关联interrupt/snapshot。现有恢复后模型日志与持久checkpoint仍可核查；不影响正确恢复，按Native不进入本次修复。

## Declined to judge与作者裁定

- 第六章RAG单分数门控重新设计：继续既有获批方案，校准材料按真实来源解释；代价是既知误拒/误放局限保留。
- GUI人工验收：用户明确接手，作者已提供桌面指南；代价是实际视觉/点击体验须等待用户反馈，不计GUI PASS。
- 双配置语义与全套终态结果：评审时仍运行，作者继续核对，不因评审未判而放行。修复后证据与结果将追加。

## 验证

一次作者修复阶段进行中，每项必须RED→GREEN，随后全套绿。无第二次独立re-review。

## 作者一次修复的验证记录

8项Important均已修复，未进行第二次独立review：

- 工具协议/恢复顺序：test_context_review_regressions的新旧中断、真实HTTP kwargs和v7缺口顺序，红→绿；完整审计不变。
- L2动作事实：同文件的action_event过渡期反例红→绿。
- 旧孤行：真实MySQL降级+摘要覆盖红→绿。
- Windows：core.autocrlf=true checkout-index实际检出SHA红→绿。
- 旧引用：test_conversation_api的legacy来源绑定与无模型读取、NativeJS两种缓存恢复红→绿。
- 历史控件：实际发货app.js延迟响应期间点击ticket和order-card，零POST且不写selection/request_key，红→绿。
- 强证明：冻结问题、SSE答案、逐轮SQL原文/有序checkpoint、实际Agent调用计数、resolve/intent共享snapshot、原文滑窗规则、真实wire计数、段落持续存在/连续覆盖，新增破坏型反例红→绿。
- 工件隔离：交错身份/会话日志导出红→绿；旧T10工件已只保留可归属本运行的日志，存原导出hash。

相关回归80 passed；本地受控HTTP32轮及加强后的proof通过（artifacts/verification/ch07/T10/controlled-c/report.json）。真实模型两配置和修复后完整回归终态待追加。Minor仍暂缓。

## 2026-11-16 验证续记（作者，非第二次独立评审）

评审修复49715fe的完整回归915 passed、4 skipped/752.72秒；后续resolver阶段标题c218542完整回归再次915 passed、4 skipped/749.55秒。四项skip均为需显式3309故障库的旧并发测试，未伪作通过。引用占位[n1]真实失败输入以数字引用Prompt候选两次重放通过，相关预算/装配/证据/验收30项通过；最终数字引用提交e2de14e的全套另存numeric-final-full.xml。

数字引用提交真实演示32轮结构证明通过，2段追加和最早1001回忆正确；作者语义审读30/32，C23工具范围/C31动作状态回顾被既有RAG保守拒答，明确保留FAIL。默认对照仍运行。上述语义失败的范围处置等待用户裁定，未因评审修复完成就认定整章验收全过。GUI仍待用户反馈，Minor仍暂缓。

最终收齐：e2de14e全套915 passed、4 skipped/743.35秒（numeric-final-full.xml）；真实默认相同32轮done、加强proof通过，零降级零摘要、最早1001回忆正确。两配置作者语义均30/32，C23/C31原失败未改写、review退出1。8项Important关闭；本章整体语义验收与GUI未关闭，等待上述范围裁定/用户实测，不把作者验证续记冒称第二次review。

用户最终裁定：“保持范围，明确列两项语义未过（推荐）”。据此按原范围交付，不扩展第六章分流，C23/C31保留FAIL，整体review退出1仍如实存在；GUI仍待用户反馈。此裁定关闭交付范围问题，不改写语义成绩，不触发第二次review。
