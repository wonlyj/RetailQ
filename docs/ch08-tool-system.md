# 第八章工具系统启动与演示

RetailQ 每轮把进程内登记的工具和两个 MCP 服务发现的工具合成清单。统一执行引擎校验原始 JSON Schema、核对本地权限、执行并投影结果。查询只在暂时性故障时重试。建工单需要已核对的确认，写入超时时可以核查迟到的回执。审计记录独立写入 `tool_audit_logs`。

用 PowerShell 在仓库根目录运行。数据库迁移、客服服务和浏览器启动，以及确认、取消、断线恢复的步骤见 [网页人工测试指南](ch08-manual-acceptance.md)。

```powershell
Set-Location D:\AI-Agent\RetailQ
$ProjectPython = '.\.venv\Scripts\python.exe'
& $ProjectPython -m pip install -r requirements-dev.lock
& $ProjectPython -m pip check
```

在仓库根目录打开两个 PowerShell 窗口，分别启动物流和售后服务。

```powershell
.\.venv\Scripts\python.exe -m retailq.mcp_servers.logistics --port 8101
.\.venv\Scripts\python.exe -m retailq.mcp_servers.after_sales --port 8102
```

另开窗口核查协议、在运行进程中注册一个新内置工具，以及采集并核查本机验收证据。

```powershell
Set-Location D:\AI-Agent\RetailQ
$ProjectPython = '.\.venv\Scripts\python.exe'
$env:PYTHONIOENCODING = 'utf-8'
& $ProjectPython -m scripts.smoke_mcp
& $ProjectPython -m scripts.demo_tool_registration --mode controlled
& $ProjectPython -m scripts.ch08_acceptance --mode controlled --run-dir artifacts/verification/ch08/controlled-new
& $ProjectPython -m scripts.ch08_proof --run-dir artifacts/verification/ch08/controlled-new
```

验收脚本使用本机 3308 `retailq_test`。先按人工指南启动原隔离 MySQL，并执行第五至第八章迁移。脚本新增演示会话和演示工单，自行起停两个临时端口上的 MCP 进程。每次使用新的证据目录。

MCP 列表由 `config/mcp-tools.json` 配置。新增工具需要在 `config/tool-permissions.json` 补一条以来源、Server 和工具名为键的授权。下一轮读取配置，客服服务无需重启。工具描述和远端 `readOnlyHint` 不授予权限。物流扩展示例以 `--demo-extension` 启用，具体步骤见人工指南。

`query_logistics` 已由物流 MCP 服务接管。售后 MCP 服务提供 `query_warranty` 和 `query_return_progress`。新增内置工具可放在 `retailq/tools/plugins/` 中随服务启动登记，也可在运行时调用进程内目录的 `register` 方法。启动扫描和运行时登记采用同一套工具定义。

会话尝试和工单写入分别留在 `tool_audit_logs` 和 `tickets`。同一个确认恢复请求重放既有工单号，取消后没有工单，审计状态为 `权限拒绝`。写操作超时状态为 `超时`，重试次数为 0，迟到成功可凭持久回执核查。

详见 [验收结果](ch08-evaluation.md) 和 [开发记录](../dev-notes/ch08.md)。
