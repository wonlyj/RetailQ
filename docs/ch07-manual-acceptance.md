# RetailQ 第七章人工测试指南

日期：2026-11-15。项目：`D:\AI-Agent\RetailQ`。实际网页由用户执行并反馈；Node测试和后端验证不代替GUI验收。

本指南沿用本机3308隔离MySQL、19531隔离Milvus及已有第四章语料，不清空3306或3308历史，不删除Docker卷。保留 `.env` 所有密钥；旧文件仍有8192窗口，不能只运行最后一行启动命令，必须先加载本章环境。

## 启动项目（PowerShell窗口A）

先打开Docker Desktop，然后执行：

```powershell
Set-Location D:\AI-Agent\RetailQ
$ProjectPython = '.\.venv\Scripts\python.exe'
$Docker = "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin\docker.exe"
& $Docker compose -p retailq-ch02-test -f compose.test.yaml up -d --wait milvus
& $Docker compose -p retailq-ch04-eval -f compose.test.yaml -f artifacts/ch04-eval-compose.yaml up -d --wait mysql

# demo=18000，观察降级和摘要；default=131072，观察装得下就不压。
. .\scripts\ch07-env.ps1 -Profile demo
Test-Path $env:RAG_CONFIDENCE_PATH
Test-Path $env:WORKFLOW_POLICY_SINGLE_CONFIDENCE_PATH
Test-Path $env:WORKFLOW_POLICY_MULTI_CONFIDENCE_PATH
& $ProjectPython -m scripts.migrate_workflow --scope acceptance
& $ProjectPython -m scripts.migrate_router --scope acceptance
& $ProjectPython -m scripts.migrate_context --scope acceptance
& $ProjectPython -m uvicorn retailq.app:app --host 127.0.0.1 --port 18807 --workers 1 --log-config examples/ch05-logging.json
```

三个策略文件检查应为True。迁移是显式、可重复核查的增量迁移，不搬原消息。若缺策略文件，请反馈具体路径，不创建空文件或拷贝旧配置冒充校准。当前机器路径所需策略的实际准备情况见仓库 `docs/ch07-evaluation.md`。

## 打开前端（PowerShell窗口B）

```powershell
Start-Process 'http://127.0.0.1:18807/'
```

同一浏览器保存本地演示身份。新对话不删除旧会话。订单1001、1002、001001是不同的演示订单；物流结果为随机演示数据，不比较两次查询是否处于同一位置。

## 网页必测

| 项目 | 操作 | 预期与反馈要点 |
| --- | --- | --- |
| 多会话 | 新对话A问“订单1001的物流到哪了”，另开B问“订单1002的订单状态” | 两条都留在侧栏，显示首问预览，新建的排在前面；切回A原文完整且可接着聊。 |
| 刷新恢复 | 刷新页面，再切回A | 从服务端回载原文，不只显示最近200条；号码、换行、emoji不变。 |
| 指代隔离 | A问“刚才那单呢”，B也问同一句 | 各自按本会话处理，不将A的1001串到B。 |
| 新对话 | 在旧会话点击“新建对话” | 进入空草稿，旧会话仍可点回，不清空数据库历史。 |
| 回复中切换 | 发送问题后立即尝试切换/新建 | 生成期间禁止切换；停止后可正常操作。 |
| 慢响应 | 网络限速后先点A再点B | 最终保持B，不被A晚到的原文覆盖。 |
| 列表故障 | 在浏览器开发者工具临时阻断 `/api/conversations?*`，刷新或发消息 | 无打断聊天的列表错误toast；新聊天仍能发送。解除阻断后重载恢复列表。不要阻断整个API。 |
| 原文加载故障 | 阻断 `*/messages?*` 再切旧会话 | 保留已显示内容，页面内提示和重试；不悄悄新建会话。解除阻断后点击重试。 |
| 订单选择恢复 | 新对话问“这个能退吗”，出现选择器后刷新 | 从后端核查并恢复卡片；点击1002继续原轮，不重复新增用户问题。 |
| 旧动作核查 | 咨询投诉后出现按钮，切走再切回；有条件可确认一张演示工单 | 未确认不执行；刷新后核查状态，不信旧缓存；成功只显示工单待处理，不称退款到账。 |
| 晚到动作 | 旧回复按钮在会话已摘要后才确认，再发新问题询问处理情况 | 新轮看见新的真实回执，不被旧摘要中的“尚未申请”覆盖。确认只创建演示工单。 |
| 窄屏 | 将窗口缩到手机宽度 | 侧栏遮罩、菜单键、Esc、键盘焦点可用；正文不横向溢出。 |

## 长会话与日志

用演示配置在A连续聊二十轮以上，混合物流、商品、售后、闲聊，保留最开始1001的物流诉求。短问短答不一定到摘要阈值，可用仓库固定32轮数据自动复现。等日志出现 `summary done 第1段` 后问“最开始那个订单后来怎么说”，应指1001物流，不串到1002，不虚构退款/解决结果。出现摘要的会话侧栏显示“已摘要”。

```powershell
Set-Location D:\AI-Agent\RetailQ
rg 'model_ctx|history_ctx|summary trigger|summary done|summary fail|层1 降级' log/app.log
```

演示初始预算应为滑窗5650、层13954、层21695；摘要增长后可能降低。默认配置需在窗口A Ctrl+C停止自有服务，再加载 `. .\scripts\ch07-env.ps1 -Profile default` 并重新启动同一命令，新建对话重测；至少20轮不应降级或摘要。不要终止未知进程。

自动验收在服务运行时另开窗口执行，不会把命令行身份的会话自动放到当前浏览器身份下：

```powershell
Set-Location D:\AI-Agent\RetailQ
$RunDir = 'artifacts/verification/ch07/manual-' + (Get-Date -Format yyyyMMdd-HHmmss)
.\.venv\Scripts\python.exe -m scripts.evaluate_context run --profile demo --base-url http://127.0.0.1:18807 --output $RunDir
.\.venv\Scripts\python.exe -m scripts.context_proof --report "$RunDir/report.json"
.\.venv\Scripts\python.exe -m scripts.evaluate_context review --report "$RunDir/report.json"
```

`run/review` 未逐条审核语义时退出2是待审；真实失败退出1；结构证明通过且全部语义明确通过才退出0。默认服务要相应使用 `--profile default`。测试保存原SSE、实际上下文日志、原文hash、摘要边界和checkpoint证据，不只看HTTP200。

## 反馈模板

```text
第七章人工验收：
使用配置：demo/default
多会话/刷新/接聊：通过/失败（具体步骤）
最开始1001的物流回忆：原回答或错误表现
已摘要标记：有/无（日志段号）
列表故障与历史重试：通过/失败
订单选择/旧按钮/晚到动作：通过/失败/未测
窄屏：通过/失败
失败时间、会话首问、错误文字：
```
