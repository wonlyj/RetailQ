# 第七章实施计划作者自审

日期：2026-11-15。依据 writing-plans 的 Self-Review 清单，由计划作者自行完成；不是独立实现代码评审，也不代表用户已批准实施。

对象：docs/superpowers/plans/2026-11-15-ch07-context-management.md。
依据：用户已批准的 docs/superpowers/specs/2026-11-15-ch07-context-management-design.md。

## 覆盖与任务接口

1. 设计十三节已映射到 T1–T10，映射列于计划末尾；三层/双锚点/独立表、异步追加、不改完整历史、固定前缀、预算、原文日志和会话侧栏均有所属任务及验证。
2. 公共数据类型与产出任务集中列于 contracts 表，后续方法保持同名。先定义纯数据契约再实现消费者，避免 T2 仓储依赖尚未实现的 T7 网关。
3. 每个实现任务包括具名红例、执行命令、最小实现、绿验及即时笔记/本地提交。Prompt/数据质量单独用冻结标注的真实评估，不能以字符串检查代替。
4. 五项 Review Focus 都有任务内反例：晚到动作、后台延迟/退出、旧checkpoint、长中文/JSON、前端乱序/加载失败。
5. 最终验收分别判定默认无压缩、演示级联、早期订单召回、非阻塞、原文回载与UI；HTTP200、前缀hash或假上游通过不能替代语义/GUI/供应商缓存结果。

## 自审发现并已修订

- 初稿把“摘要整批放不下时收窄批次”和“不得擅自拆批”写在同一句，存在矛盾。现改为：fail/budget_insufficient，不推进覆盖，并按用户技术约束报告矛盾，不擅自删背景或拆批。
- 旧 checkpoint 随机消息 ID 必须一次性替换，初稿未指定公开机制且容易误读为日常 RemoveMessage。Context7 查询官方 Overwrite，并核对本地 LangGraph 1.2.20 公开构造签名；T4 限定安全终态升级一次、保留账本/interrupt字段，日常裁剪不触碰完整State。
- T4改为完整State后、T6装配尚未接入的中间提交可能把full历史送上游。现明确临时 model_messages 字段只承接旧compact输入，T6整体移除，所有调用最终走 ContextProjection→InvocationContext。
- 工单成功结果与错误回执不能混用 WorkflowAction.result 的现有公开格式。现明确 action_tool_results 保存完整envelope、WorkflowAction.result保持成功data，ticket创建与durable receipt同事务，杜绝崩溃窗口重新写票。
- 新环境别名会与已有.env旧名冲突，不能只测试单一名字。T1明确同源新名优先、跨源保持配置源优先级、旧构造字段仍有效；原8192不会被悄悄忽略，运行时明确报警。

## 结论

作者自审通过：未发现尚未分配任务的已批准需求或未处理的接口矛盾。计划可交用户审阅，尚未开始实施。真实上游参数支持、静态前缀最终预算与token校准必须在对应任务验证；若不成立按用户要求停下裁定，不改定死的选型。
