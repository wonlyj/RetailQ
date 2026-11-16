# 第七章验证记录

状态（2026-11-16）：T1–T9已提交；一次独立全章review和8项Important的作者TDD修复已完成，T10最终真实双配置验收进行中。实际网页验收由用户执行，尚未确认。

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
