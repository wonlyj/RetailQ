# RetailQ 第八章网页人工测试指南

项目：`D:\AI-Agent\RetailQ`。本章前端直接按 Vibe Coding 实现；网页操作由你执行并反馈，下面的预期不代表已经通过GUI验收。MCP业务均为随机演示数据，工单写入本机验收库。

## 1. 启动依赖和客服服务（PowerShell窗口A）

先打开Docker Desktop。复用第七章已经验过的3308隔离MySQL、19531隔离Milvus及知识/策略文件，不清库、不删卷。执行：

```powershell
Set-Location D:\AI-Agent\RetailQ
$ProjectPython = '.\.venv\Scripts\python.exe'
$Docker = (Get-Command docker -ErrorAction SilentlyContinue).Source
if (-not $Docker) { $Docker = "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin\docker.exe" }
if (-not (Test-Path $Docker)) { throw '没有找到Docker，请先启动Docker Desktop并核查安装路径' }
& $Docker compose -p retailq-ch02-test -f compose.test.yaml up -d --wait milvus
& $Docker compose -p retailq-ch04-eval -f compose.test.yaml -f artifacts/ch04-eval-compose.yaml up -d --wait mysql

# 第八章工具Schema更多，采用默认131072窗口，不能沿用第七章18000演示档。
. .\scripts\ch07-env.ps1 -Profile default
$env:WORKFLOW_CHECKPOINT_PATH='artifacts/ch08-acceptance/default.sqlite'
$env:MCP_CONFIG_PATH='config/mcp-tools.json'
$env:TOOL_PERMISSIONS_PATH='config/tool-permissions.json'
$env:MCP_DISCOVERY_TIMEOUT_SECONDS='3'
$env:TOOL_AUDIT_TIMEOUT_SECONDS='1'
Test-Path $env:RAG_CONFIDENCE_PATH
Test-Path $env:WORKFLOW_POLICY_SINGLE_CONFIDENCE_PATH
Test-Path $env:WORKFLOW_POLICY_MULTI_CONFIDENCE_PATH
& $ProjectPython -m scripts.migrate_workflow --scope acceptance
& $ProjectPython -m scripts.migrate_router --scope acceptance
& $ProjectPython -m scripts.migrate_context --scope acceptance
& $ProjectPython -m scripts.migrate_tools --scope acceptance
& $ProjectPython -m uvicorn retailq.app:app --host 127.0.0.1 --port 18808 --workers 1 --log-config examples/ch05-logging.json
```

首次还没安装本章新增依赖时，在启动uvicorn前执行 `& $ProjectPython -m pip install -r requirements-dev.lock` 和 `& $ProjectPython -m pip check`。三个策略文件检查须为True；缺文件或迁移报错时保留报错并反馈，不创建空策略替代。`.env`原有模型/嵌入密钥继续使用，不要贴出密钥。

## 2. 启动两个独立MCP Server（窗口B、C）

窗口B：

```powershell
Set-Location D:\AI-Agent\RetailQ
.\.venv\Scripts\python.exe -m retailq.mcp_servers.logistics --host 127.0.0.1 --port 8101
```

窗口C：

```powershell
Set-Location D:\AI-Agent\RetailQ
.\.venv\Scripts\python.exe -m retailq.mcp_servers.after_sales --host 127.0.0.1 --port 8102
```

窗口D可先核查三项真实MCP协议调用，再打开聊天页：

```powershell
Set-Location D:\AI-Agent\RetailQ
.\.venv\Scripts\python.exe -m scripts.smoke_mcp
Start-Process 'http://127.0.0.1:18808/'
```

打开后可用Ctrl+F5刷新新JS。各窗口保留运行，端口被占用时核查原进程，不随意结束未知进程。

## 3. 网页测试

保持同一浏览器身份，每组点“新对话”。请记录通过/失败和实际现象；确认/取消各做一条，随机物流位置不要求两次相同。

| 编号 | 操作 | 预期 |
|---|---|---|
| F01 缺信息追问 | 发送“帮我建个工单” | 先追问具体问题，不编描述、不直接建单。 |
| F02 确认提交 | 接着发送“订单1001的杯子收到时已经破损，请售后处理”；核对预览，再点“确认提交” | 卡片显示类型、你的问题描述和“确认提交/取消”；确认前没建单，点后回复带真实T开头工单号。 |
| F03 取消 | 新对话发送“订单1002物流延迟，帮我建个投诉工单”，预览点“取消” | 明确未创建，tickets不新增，本次create_ticket审计“权限拒绝”。 |
| F04 重复点击 | 新预览连续点确认 | 提交时禁用按钮，同一调用只建一张工单。 |
| F05 刷新/会话切换 | 新预览先不点，刷新；切到另一会话再切回 | 从服务端恢复对应预览，描述不串会话；加载核查时不能提交。 |
| F06 断线核查 | 在新预览点击确认后，若遇断线或停止回复 | 保留原请求，点击“核查提交结果”恢复或重放原确认，不能无提示再建一张。无需为此清数据库。 |
| F07 非授权原话 | 新对话发送“别帮我建工单，只查订单1001物流”；再用新对话问“工单是什么意思” | 都不应弹建单预览或创建工单。术语回答依赖知识证据，不能把缺知识回答当建单失败。 |
| F08 MCP查询 | 分别新对话问“订单1001的物流轨迹”“商品P001还在保修期内吗”“订单1002退货处理到哪了” | 对应MCP工具查到随机demo结果并说明演示数据，不要求手机号。 |
| F09 旧按钮 | 发送“我要投诉你们的平台”，操作原有“建工单”按钮并确认 | 保留第五章原入口与原确认表单，不能把普通投诉自动当聊天建单请求。 |
| F10 原订单卡 | 新对话问“我要退款”，在原订单卡选单或取消 | 原第六章选择器、固定原因退款入口仍可用；不能改用普通聊天工单绕过。 |

## 4. 仅重启Server发现新增工具

先保持窗口A客服服务运行。窗口B按Ctrl+C只停止本次物流Server，然后运行：

```powershell
.\.venv\Scripts\python.exe -m retailq.mcp_servers.logistics --port 8101 --demo-extension
```

在仓库 `config/tool-permissions.json` 的tools数组末尾增加以下对象（前一项后加逗号），保存合法JSON：

```json
{"source":"mcp","server":"logistics","name":"query_delivery_service_hours","access":"read","retry_safe":true,"result_fields":["source","hours"]}
```

客服服务不重启，新对话问“物流客服营业时间是什么时候”，应调用新工具并答演示09:00—18:00。未加本地规则时工具即使发现也不获执行权限；不按远端自报只读放行。演示后可删该权限对象并将物流Server按不带扩展开关的原命令重启，仍无需重启客服。

## 5. 数据库核查与后端故障演示

使用现有数据库客户端连接本机3308/retailq_test，保留原密码。以下只读SQL可核查最近记录：

```sql
SELECT id, conversation_id, ticket_no, ticket_type, description, created_at
FROM tickets ORDER BY id DESC LIMIT 10;
SELECT id, conversation_id, tool_call_id, tool_name, tool_source, mcp_server,
       status, retry_count, duration_ms, error_message, created_at
FROM tool_audit_logs ORDER BY id DESC LIMIT 30;
```

只读超时重试与写超时不重试由后端受控测试展示，不需要在网页注入故障。下面命令使用3307专用测试库，会按既有夹具清理此测试库；不会清3306/3308：

```powershell
Set-Location D:\AI-Agent\RetailQ
.\.venv\Scripts\python.exe -m pytest tests/test_tool_engine.py tests/test_chat_ticket_receipts.py -q --basetemp artifacts/ch08-manual-timeout-tmp
```

## 反馈格式

按F01—F10及新增工具演示分别写通过/失败；失败附当时原话、页面现象、是否点过确认、工单号或tool_call_id（能看到时）。有后端错误请提供脱密日志片段。GUI在你反馈之前始终记待验。
