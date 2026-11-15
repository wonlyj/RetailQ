# 第七章验证记录

状态：实现T1–T9已提交，T10验收和最终独立review进行中。实际网页验收由用户执行，尚未确认。

固定数据：`evals/ch07_summary_cases.jsonl` 24条事实摘要样例；`evals/ch07_conversation_cases.jsonl` 32轮同一长会话，default/demo必须使用同一SHA。均为开发用合成数据。

- T1真实token校准16个固定样例估算保守，报告 `artifacts/verification/ch07/T1/calibration-a/report.json`。
- T6真实物流协议探针3次主力请求，实际system/tools前缀一致，初始H5650，证据 `artifacts/verification/ch07/T6/live-protocol-a-proof.json`。
- T7真实摘要24/24经作者逐条语义核查通过，报告 `artifacts/verification/ch07/T7/summary-a/report.json`。未标注时待审退出2，标注后review退出0。保留原响应、usage和回执hash。
- T7事件门闩证明用户done不等待摘要；真实子进程证明同host独立摘要互斥和重启重试。后台运行机制最终22 passed。
- T8只读接口25会话/240原文、大小写所有权、无模型/预算不足可读、损坏元数据原文可见，具名回归6 passed。
- T9实际原生控制器Node VM防串、完整回载、故障退路及既有动作回归21 passed。此结果不代表浏览器GUI通过。
- T10本地受控HTTP跑32轮，结构proof通过：`artifacts/verification/ch07/T10/controlled-b/report.json`；受控答案不作真实业务语义验收。

全套第一次单进程和批次a受到系统提交内存不足中止，无完成报告的不计通过。用户授权关闭NVIDIA Overlay后原大块内存释放；独立批次b/c继续。第七批超时350秒后扩大观察上限，实际104 passed/366.10秒，并非产品卡死。完整去重测试清单和最终总数待本轮结果收齐后填入。

真实demo-a在第2轮控制协议失败；原始重放证实DeepSeek将非JSON最终回答遮为空格，即使finish_reason=stop。Context7官方说明确认此行为。三个静态Prompt变体未修复；工具对后非system交接提示在同一失败输入恢复严格actions JSON，用户明确批准此设计小修订。增加99 token预留后完整静态+运行时最坏预留2487≤2500，初始5650/3954/1695保持。纯Prompt候选未直接写入生产。

demo-b上游调用失败、demo-c因旧RAG策略绑定8192预算而安全拒绝。所有失败报告保留，不以HTTP200/SSE建立成功冒充业务通过。现为两配置分别用既有固定相关性校准数据准备策略，保留原置信度闸，不调整为更宽松阈值或额外LLM裁判。

运行、结构证明、语义复核命令见人工指南。真实长会话和最终review结果将在各阶段完成时追加。
