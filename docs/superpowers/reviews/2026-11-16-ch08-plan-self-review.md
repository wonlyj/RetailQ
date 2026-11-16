# 第八章实施计划作者自审

日期：2026-11-16。对象：`docs/superpowers/plans/2026-11-16-ch08-plugin-tools.md`。

按 writing-plans 的五项自审执行；本次为作者自审，没有派发子代理计划评审。结论：作者自审通过，待用户确认计划；没有实施或功能通过结论。

## 1. 规格覆盖

| 已批准规格 | 计划落点 |
|---|---|
| 固定架构、官方SDK/Client/传输、版本限制 | Global Constraints；T1/T4/T5 |
| 工具名/描述/JSON Schema统一目录、启动扫包、运行中注册 | T1；T5共享ToolSystem；T6对话证明 |
| 原始Schema校验、错误回灌模型 | T1/T3；T6校验后自修复 |
| 本地热权限、未知默认拒绝、远端声明不可信 | T3/T5；T10新增工具前后证据 |
| 四段执行、暂时故障重试、写零重试、结果/中文 | T3；T10 A6实际故障注入 |
| 原DDL、五种状态、无外键、审计失败不阻塞 | T2/T3；T10 SQL核查 |
| 双业务MCP、真实独立进程、mock不建表、内置物流退出 | T4/T5；T10 A2/A3 PID/来源证明 |
| 动态Agent能力、任意新工具路由、Schema预算 | T6；并发请求级预算测试 |
| 明确建单/缺描述追问/确认与取消 | T6用户原文证据；T7回执；T8真实图 |
| 前端卡片、两按钮、刷新/断线恢复及前端例外 | T9直接Vibe Coding，后端协议仍T8 TDD |
| 旧投诉/退款按钮兼容、幂等、历史事实 | T3提前兼容旧按钮；T7/T8回归 |
| 六项验收、纯Prompt评估、review、交付及逐阶段笔记 | T10；每任务末尾即时记录 |

## 2. 步骤可执行性

各后端任务明确文件、接口、红例行为、红/绿命令和提交点；新增依赖安装、配置及说明归入依赖它们的任务。纯Prompt任务保留修改前基线和修改后标签评估，未用单测冒充模型行为。T9单列前端例外，未套TDD或前端code review。T10证明器本身有反例，实际工件缺失不能通过。

自审发现并已修正：计划初稿引用仓库不存在的test_chat.py、test_context_audit.py、test_order_selector.py；经rg核对改为真实test_tool_chat.py/test_workflow_chat.py、test_context_tool_audit.py/test_context_action_events.py、test_router_pending.py/test_router_resume.py/test_router_orders.py，并补齐对应精确回归命令。

## 3. 类型与任务依赖

ToolKey→ToolPolicy→ToolDefinition→ToolSnapshot→build_registry→ToolEngine贯穿统一门面；未再设置无settings来源的snapshot.bind。ToolContext保留旧五个位置参数，新字段追加；ToolOutcome维持旧payload/receipt_state。ConfirmationGrant只在服务端生成并核验持久确认，不能把模型参数当凭据。补明确引擎复制逐调用context再绑定内部grant，tickets插件由此调用持久回执，避免接口定义有grant但handler拿不到、或原地修改context串权限。评估脚本代码另有受控输入红绿，不把纯Prompt的例外扩大到脚本逻辑。

自审发现并已修正：若T3引擎先拒绝无grant写、到T7才适配旧按钮，中间任务会破坏旧流程。改为T3当场实现button来源真实核验并更新TicketActionService；T7只扩展chat来源。MCP生产物流切换在T5完成，T1不提前让旧服务断链。多interrupt claim在T8实现，T7先提供原子存储接口。

## 4. Review Focus映射

五项故障输入均指定所属任务和断言：提交/checkpoint断点T7/T8，双暂停T8，并发Schema预算T5/T6，MCP变化/重名/失联T5，否定/引用/撤销/伪确认T6/T7/T8。代码review仅在T10作一次独立全章后端检查，排除T9前端实现。

## 5. 篇幅与范围

计划10任务，比规格约两倍字节，主要为文件、接口、边界断言及命令；没有整段产品函数体，不引入另一套网关、Skill机制或新的外部业务系统。未将具体正式包版本假写为已安装；T1/T4发布元数据核对后锁定，并要求pip check与协议验证。

## 当前限制

这里只完成计划作者自审；没有安装依赖、迁移数据库、执行新代码测试或完成六项验收。下一步由用户确认计划，然后沿用Native执行。所有计划里的PASS/exit0均为未来验收门槛，不能引用为当前成绩。
