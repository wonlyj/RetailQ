# RetailQ 完整启动指南

适用于这台 Windows 机器上的 `D:\AI-Agent\RetailQ`。命令兼容 Windows PowerShell 5.1 和 PowerShell 7。日常启动按第 1–6 节执行。第 3 节检查知识索引和两章策略，首次安装或检查失败时先按文末补齐，再启动客服。

## 启动后访问

| 入口 | 地址 |
| --- | --- |
| 客服聊天 | [127.0.0.1:18809](http://127.0.0.1:18809/) |
| 知识库工作台 | [127.0.0.1:18809/knowledge](http://127.0.0.1:18809/knowledge) |
| 知识缺口待审 | [127.0.0.1:18809/flywheel](http://127.0.0.1:18809/flywheel) |
| 评估趋势 | [127.0.0.1:18809/flywheel#evaluations](http://127.0.0.1:18809/flywheel#evaluations) |
| Langfuse | [127.0.0.1:3009](http://127.0.0.1:3009/) |

本机启动使用应用 MySQL `127.0.0.1:3308/retailq_test`、Milvus `127.0.0.1:19531` 和原第 9 章知识目录。客服、审核与飞轮 worker 共用这套数据。日常依赖在 Docker Desktop 的 `retailq` 项目下。普通测试库（3307）和故障测试库（3309）均使用各自的数据卷，按需启动。Langfuse 使用独立的 `retailq-langfuse` 项目。订单、售后和物流为演示数据，应用监听本机地址。

## 1. 在 PowerShell 主窗口加载配置

先打开 Docker Desktop 并等待 Linux 容器引擎就绪。以下各段继续在同一个主窗口执行。客服和 worker 由此窗口启动，会继承它的环境变量。

```powershell
$Root = 'D:\AI-Agent\RetailQ'
Set-Location -LiteralPath $Root -ErrorAction Stop
$Py = Join-Path $Root '.venv/Scripts/python.exe'
$Docker = (Get-Command docker -ErrorAction SilentlyContinue).Source
if (!$Docker) { $Docker = "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin\docker.exe" }
$LfEnv = Join-Path $Root 'artifacts/verification/ch09/T7/langfuse-local.env'
if (!(Test-Path -LiteralPath $LfEnv -PathType Leaf)) {
    $LfEnv = Join-Path $Root 'artifacts/verification/ch09/langfuse.env'
}

foreach ($Path in @($Py, $Docker, '.env', $LfEnv, 'compose.yaml')) {
    if (!(Test-Path -LiteralPath $Path -PathType Leaf)) { throw "Missing startup file: $Path" }
}

$env:PYTHONUTF8 = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:MYSQL_HOST = '127.0.0.1'
$env:MYSQL_PORT = '3308'
$env:MYSQL_DATABASE = 'retailq_test'
$env:MILVUS_URI = 'http://127.0.0.1:19531'
$env:MILVUS_COLLECTION_PREFIX = 'eval_ch04'
$env:KNOWLEDGE_DATA_DIR = 'artifacts/ch04-eval-knowledge'
$env:KNOWLEDGE_TOKENIZER_PATH = 'artifacts/knowledge/assets/tokenizer.json'
$env:KNOWLEDGE_ENABLED = 'true'
$env:RERANK_REUSE_EMBEDDING_KEY = 'true'
$env:MODEL_CONTEXT_WINDOW = '131072'
$env:MAX_OUTPUT_TOKENS = '1024'
$env:TOKEN_SAFETY_MARGIN = '512'
$env:WORKFLOW_CHECKPOINT_PATH = 'artifacts/verification/ch09/demo-graph.sqlite'
$env:MCP_CONFIG_PATH = 'config/mcp-tools.json'
$env:TOOL_PERMISSIONS_PATH = 'config/tool-permissions.json'
$env:FLYWHEEL_ENABLED = 'true'
$env:FLYWHEEL_CONFIDENCE_PATH = 'artifacts/evals/ch09/evidence-frozen-ch04-window131072/policy.json'
$env:FLYWHEEL_EVAL_ENABLED = 'true'
$env:FLYWHEEL_EVAL_INTERVAL_SECONDS = '86400'
$env:FLYWHEEL_EVAL_OUTPUT = 'artifacts/evals/ch09/scheduled'

Get-Content -LiteralPath $LfEnv -ErrorAction Stop | ForEach-Object {
    if ($_ -match '^(LANGFUSE_(BASE_URL|PUBLIC_KEY|SECRET_KEY))=(.+)$') {
        [Environment]::SetEnvironmentVariable($Matches[1], $Matches[3], 'Process')
    }
}
& $Py --version
& $Py -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Python dependency check failed.' }
```

保留仓库现有 `.env` 中的模型和 MySQL 配置。这台机器的精排服务与嵌入服务使用同一 SiliconFlow 凭据。若改用独立精排凭据，请在对应环境使用 `RERANK_API_KEY`，同时将 `RERANK_REUSE_EMBEDDING_KEY` 改为 `false`。已有 Langfuse 使用原配置文件，网页登录邮箱和密码分别对应其中的 `LF_ADMIN_EMAIL` 和 `LF_ADMIN_PASSWORD`。

## 2. 启动 MySQL、Milvus 和 Langfuse

```powershell
& $Docker compose config --quiet
if ($LASTEXITCODE -ne 0) { throw 'RetailQ Compose config failed.' }
& $Docker compose up -d --wait
if ($LASTEXITCODE -ne 0) { throw 'RetailQ dependencies startup failed.' }

& $Docker compose -p retailq-langfuse --env-file $LfEnv -f compose.langfuse.yaml config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Langfuse Compose config failed.' }
& $Docker compose -p retailq-langfuse --env-file $LfEnv -f compose.langfuse.yaml up -d --no-recreate --wait
if ($LASTEXITCODE -ne 0) { throw 'Langfuse startup failed.' }

Invoke-RestMethod -Uri 'http://127.0.0.1:3009/api/public/health' -TimeoutSec 5 -ErrorAction Stop
```

迁移用于首次建库后核查和旧版本升级。已有同版本服务正常运行时可以跳过。升级时先在原启动窗口停止客服和飞轮 worker，再运行下面的命令。

```powershell
foreach ($Module in @('migrate_workflow','migrate_router','migrate_context','migrate_tools','migrate_flywheel')) {
    & $Py -m "scripts.$Module" --scope acceptance
    if ($LASTEXITCODE -ne 0) { throw "Schema check failed: $Module" }
}
```

## 3. 核对知识索引和业务策略

退款退货和售后会在查询订单后加载第 6 章政策检索策略。以下命令验证第 6 章单查询、多查询及第 9 章知识检索策略。三项通过后再执行第 4 节。策略路径从当前 PowerShell 环境或仓库根目录的 `.env` 读取。

```powershell
@'
from pathlib import Path

from retailq.config import Settings
from retailq.errors import ServiceError
from retailq.flywheel.confidence import (
    EvidenceConfidencePolicy, confidence_runtime_identity, resolve_policy_snapshot,
)
from retailq.knowledge.corpus import CorpusStore
from retailq.knowledge.workflow_policy import MODES

settings = Settings()
corpus = CorpusStore(Path(settings.knowledge_data_dir), None)
active = corpus.active()
checks_failed = False
try:
    EvidenceConfidencePolicy.load(
        Path(settings.flywheel_confidence_path),
        runtime_identity=confidence_runtime_identity(settings, active),
    )
    print("Chapter 9 knowledge policy OK:", active.collection)
except ServiceError as error:
    print(f"Chapter 9: {settings.flywheel_confidence_path}: {error.public_message}")
    checks_failed = True
for mode in MODES:
    path = getattr(settings, f"workflow_{mode}_confidence_path")
    try:
        snapshot = resolve_policy_snapshot(settings, corpus, active, mode)
        print(f"Chapter 6 {mode} OK: {snapshot.collection}")
    except ServiceError as error:
        print(f"Chapter 6 {mode}: {path}: {error.public_message}")
        checks_failed = True
raise SystemExit(1 if checks_failed else 0)
'@ | & $Py -
if ($LASTEXITCODE -ne 0) { throw 'Complete the corpus and policy setup in this guide before starting RetailQ.' }
```

若缺少 tokenizer、活动语料或策略，按文末“首次安装和知识库初始化”补齐。上面的预算与已校准的第 9 章策略匹配。更换语料、模型或预算后按新身份重新校准。

如果第 6 章检查报错，按文末“补齐第 6 章退款与售后策略”完成校准并保存两个路径，再重跑本节。若客服已启动，在原窗口按 `Ctrl+C`，再用第 4 节重启，使进程加载新路径。

## 4. 启动两个 MCP 进程和客服 API

各服务使用独立的可交互窗口。已监听的端口跳过重复启动，随后用第 6 节的协议和健康检查确认端口对应的服务。

```powershell
$ShellExe = (Get-Process -Id $PID).Path
function Test-RetailQPort([int]$Port) {
    $Client = New-Object System.Net.Sockets.TcpClient
    try {
        $Client.Connect('127.0.0.1', $Port)
        return $true
    } catch {
        return $false
    } finally {
        $Client.Dispose()
    }
}

if (!(Test-RetailQPort 8101)) {
    Start-Process -FilePath $ShellExe -WorkingDirectory $Root -ArgumentList @(
        '-NoLogo','-NoExit','-Command',"& '.\.venv\Scripts\python.exe' -m retailq.mcp_servers.logistics --host 127.0.0.1 --port 8101"
    )
}
if (!(Test-RetailQPort 8102)) {
    Start-Process -FilePath $ShellExe -WorkingDirectory $Root -ArgumentList @(
        '-NoLogo','-NoExit','-Command',"& '.\.venv\Scripts\python.exe' -m retailq.mcp_servers.after_sales --host 127.0.0.1 --port 8102"
    )
}
foreach ($Port in @(8101,8102)) {
    $Ready = $false
    for ($Attempt = 0; $Attempt -lt 20; $Attempt++) {
        if (Test-RetailQPort $Port) { $Ready = $true; break }
        Start-Sleep -Seconds 1
    }
    if (!$Ready) { throw "MCP service did not start: $Port" }
}

if (!(Test-RetailQPort 18809)) {
    Start-Process -FilePath $ShellExe -WorkingDirectory $Root -ArgumentList @(
        '-NoLogo','-NoExit','-Command',"& '.\.venv\Scripts\python.exe' -m uvicorn retailq.app:app --host 127.0.0.1 --port 18809 --workers 1"
    )
}
```

观察对应进程窗口的启动日志。如果端口属于其他程序，先核对监听者。改了项目环境变量时，需要在原服务窗口停止对应进程并重启，新窗口才会加载新配置。

## 5. 启动飞轮 worker

在第 1 节的主窗口执行一次。已在运行的 worker 可直接使用。

```powershell
Start-Process -FilePath $ShellExe -WorkingDirectory $Root -ArgumentList @(
    '-NoLogo','-NoExit','-Command',"& '.\.venv\Scripts\python.exe' -m scripts.flywheel worker"
)
```

worker 会读取问题池，标准化原话，语义去重并写入待审。到期或还没有定时记录时会自动发起评估，默认间隔 24 小时。归并和评估都消耗模型额度。仅运行归并时，在启动 worker 前把 `$env:FLYWHEEL_EVAL_ENABLED` 设为 `'false'`。手动评估仍可运行。

## 6. 检查并演示

等客服窗口打印 `Application startup complete`，在主窗口执行。两个 `/health` 检查服务是否在线，退款和售后的策略由第 3 节检查。

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:18809/health' -TimeoutSec 5 -ErrorAction Stop
Invoke-RestMethod -Uri 'http://127.0.0.1:3009/api/public/health' -TimeoutSec 5 -ErrorAction Stop
& $Py -m scripts.smoke_mcp
if ($LASTEXITCODE -ne 0) { throw 'MCP protocol check failed.' }
$runs = Invoke-RestMethod -Uri 'http://127.0.0.1:18809/api/flywheel/evaluations?limit=2' -TimeoutSec 10 -ErrorAction Stop
$runs.runs | Select-Object id,triggered_by,dataset_size,created_at
Start-Process 'http://127.0.0.1:18809/'
```

- 在聊天页问“订单 1001 的物流到了哪里”，核对物流工具结果。问“MH-LP50 的猫砂容量是多少”，查看知识引用。
- 新建对话，输入“我要退货”，选择演示订单 1001。核对订单查询后有完整答复，并查看引用的退货条款。
- 点踩一条完整答复，在待审页刷新，打开原话与当轮证据。隔离库已有验收 FAQ，演示从缺口到发布时请选择一个新的合成缺口。
- 在 Langfuse 项目 `RetailQ ch09` 中打开请求链路，再从主窗口查看近一小时的实际 token。评估趋势在飞轮后台查看。

```powershell
$Now = [DateTimeOffset]::UtcNow
& $Py -m scripts.langfuse_usage --since ($Now.AddHours(-1).ToString('o')) --until ($Now.ToString('o'))
# Optional manual evaluation. Use a new output folder.
$Evaluation = 'artifacts/evals/ch09/manual-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
& $Py -m scripts.flywheel evaluate --output $Evaluation
```

需要复核已有第 9 章实测证据时，可直接运行本地证明器。此命令读取已存回执。

```powershell
& $Py -m scripts.ch09_proof artifacts/verification/ch09/T11/live-01
```

## 停止

先在飞轮 worker、客服和两个 MCP 的各自终端按 `Ctrl+C`。需要连容器一起暂停时，在主窗口执行以下命令。Milvus 及其依赖若还供其他测试使用，可保持运行。

```powershell
& $Docker compose -p retailq-langfuse --env-file $LfEnv -f compose.langfuse.yaml stop
& $Docker compose stop mysql-app milvus milvus-minio milvus-etcd
```

## 按需启动测试库

普通 pytest 使用 `127.0.0.1:3307/retailq_test`，fixture 会重置库内测试数据。故障用例使用 `127.0.0.1:3309/retailq_test`，需要启用 `CH04_FAULT_DB=1`。应用和审核继续连接 3308。以下命令可按需单独执行。

```powershell
& $Docker compose up -d --wait mysql-test milvus
& $Docker compose up -d --wait mysql-fault
# 测完按需执行
& $Docker compose --profile test --profile fault stop mysql-test mysql-fault
```

## 这台机器的原有数据卷

本机 `.env` 通过以下两行启用旧卷映射。全新安装使用仓库的 `.env.example` 和默认 Compose 卷。

```dotenv
COMPOSE_PATH_SEPARATOR=;
COMPOSE_FILE=compose.yaml;compose.migrated-volumes.yaml
```

旧卷映射要求六个原数据卷都已存在。若要在另一台旧环境手工切换，先停止仍挂载这些卷的旧容器，再按名称核对卷并添加这两行。卷映射保留了原 MySQL 数据和 Milvus 集合，单独使用基础配置会连接一组新卷。

## 首次安装和知识库初始化

只在需要补齐环境时执行。已有虚拟环境、配置文件和数据库卷可复用。

### 安装依赖和创建本地配置

```powershell
Set-Location -LiteralPath 'D:\AI-Agent\RetailQ' -ErrorAction Stop
if (!(Test-Path -LiteralPath '.venv/Scripts/python.exe' -PathType Leaf)) {
    py -3.12 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 environment creation failed.' }
}
$Py = '.\.venv\Scripts\python.exe'
& $Py -m pip install -r requirements.lock
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
if (!(Test-Path -LiteralPath '.env')) { Copy-Item -LiteralPath '.env.example' -Destination '.env' }
```

在 `.env` 设置 `OPENAI_BASE_URL`、`OPENAI_API_KEY`、`OPENAI_MODEL`、`MYSQL_PASSWORD`、`MYSQL_ROOT_PASSWORD`、`EMBEDDING_API_KEY` 和精排凭据。现有 MySQL 卷沿用初始化时的账号密码。初始化 Langfuse 时只为全新实例生成凭据。生成后回到第 1、2 节。

```powershell
$LfEnv = 'artifacts/verification/ch09/langfuse.env'
$ExistingLfEnv = 'artifacts/verification/ch09/T7/langfuse-local.env'
if (!(Test-Path -LiteralPath $LfEnv) -and !(Test-Path -LiteralPath $ExistingLfEnv)) {
    function New-LfSecret {
        $Bytes = New-Object byte[] 32
        $Rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $Rng.GetBytes($Bytes); return [BitConverter]::ToString($Bytes).Replace('-', '').ToLowerInvariant() }
        finally { $Rng.Dispose() }
    }
    New-Item -ItemType Directory -Path (Split-Path $LfEnv) -Force -ErrorAction Stop | Out-Null
    @(
        'LANGFUSE_BASE_URL=http://127.0.0.1:3009'
        ('LANGFUSE_PUBLIC_KEY=pk-lf-' + (New-LfSecret))
        ('LANGFUSE_SECRET_KEY=sk-lf-' + (New-LfSecret))
        ('LF_POSTGRES_PASSWORD=' + (New-LfSecret))
        ('LF_CLICKHOUSE_PASSWORD=' + (New-LfSecret))
        ('LF_REDIS_PASSWORD=' + (New-LfSecret))
        ('LF_MINIO_PASSWORD=' + (New-LfSecret))
        ('LF_NEXTAUTH_SECRET=' + (New-LfSecret))
        ('LF_SALT=' + (New-LfSecret))
        ('LF_ENCRYPTION_KEY=' + (New-LfSecret))
        'LF_ADMIN_EMAIL=admin@retailq.local'
        ('LF_ADMIN_PASSWORD=' + (New-LfSecret))
    ) | Set-Content -LiteralPath $LfEnv -Encoding Ascii -ErrorAction Stop
}
```

### 构建缺失的索引并校准第 9 章策略

在已加载第 1 节配置且 MySQL、Milvus 就绪的窗口执行。已有活动索引时跳过建库块。新 MySQL 具名卷启动时由 Compose 执行 `db/init` 中的建表和种子 SQL。校准会调用配置的模型和检索服务。

```powershell
& $Py -m scripts.knowledge prepare-tokenizer
if ($LASTEXITCODE -ne 0) { throw 'Tokenizer setup failed.' }

$Corpus = & $Py -m scripts.knowledge prepare-corpus --manifest examples/knowledge/manifest.json
if ($LASTEXITCODE -ne 0) { throw 'Corpus preparation failed.' }
$BuildId = ($Corpus | ConvertFrom-Json).build_id
if (!$BuildId) { throw 'Corpus build ID is missing.' }
& $Py -m scripts.knowledge build-index --build-id $BuildId
if ($LASTEXITCODE -ne 0) { throw 'Index build failed.' }
& $Py -m scripts.knowledge publish-index --build-id $BuildId
if ($LASTEXITCODE -ne 0) { throw 'Index publication failed.' }
```

缺少匹配的第 9 章策略时，用当前语料重新采集校准题并写入新目录。随后回到第 3 节核对。如果已经修改过配置，重开窗口时也要加载新策略的路径。

```powershell
$CalDir = 'artifacts/evals/ch09/startup-cal-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
& $Py -m scripts.calibrate_flywheel collect --live --split calibration --output $CalDir
if ($LASTEXITCODE -ne 0) { throw 'Evidence calibration collection failed.' }
& $Py -m scripts.calibrate_flywheel fit --checkpoint "$CalDir/checkpoint.json" --output "$CalDir/policy.json"
if ($LASTEXITCODE -ne 0) { throw 'Evidence policy fit failed.' }
$env:FLYWHEEL_CONFIDENCE_PATH = "$CalDir/policy.json"
```

### 补齐第 6 章退款与售后策略

第 3 节通过时跳过本节。若两份策略已在本机其他目录，先将 `WORKFLOW_POLICY_SINGLE_CONFIDENCE_PATH` 和 `WORKFLOW_POLICY_MULTI_CONFIDENCE_PATH` 指向对应文件，再用第 3 节验证。没有匹配策略时，在索引就绪的 3308/19531 环境中采集校准集、标注首位候选、拟合两种模式，并运行独立测试。采集和测试会调用已配置的模型及检索服务。

```powershell
$PolicyRun = 'artifacts/evals/ch06/startup-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
$SavedFlywheelEnabled = $env:FLYWHEEL_ENABLED
$env:FLYWHEEL_ENABLED = 'false'
try {
    & $Py -m scripts.calibrate_router collect --output "$PolicyRun-cal"
    if ($LASTEXITCODE -ne 0) { throw 'Policy calibration collection failed.' }
} finally {
    $env:FLYWHEEL_ENABLED = $SavedFlywheelEnabled
}
```

在 `"$PolicyRun-cal/report.json"` 的每行对照首位候选与该政策问题，人工填 `relevant` 和理由。按下面命令生成逐项模板，填完后拟合和独立测试。模板保留报告摘要、候选 ID 和模式，实际标注前的 `null` 不满足拟合要求。

```powershell
@'
import json
import sys
from pathlib import Path
from scripts.calibrate_router import report_digest

directory = Path(sys.argv[1])
report = json.loads((directory / "report.json").read_bytes())
labels = [{**{k: row[k] for k in ("id", "mode", "candidate_id")}, "relevant": None, "reason": ""}
          for row in report["rows"]]
(directory / "annotations.json").write_text(
    json.dumps({"report_sha": report_digest(report), "labels": labels}, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
'@ | & $Py - "$PolicyRun-cal"
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare annotation template.' }
```

人工完成标注后执行下一段。独立测试完成后检查报告中的放行与拒答结果。回到第 3 节验证两份实际加载的策略。

```powershell
& $Py -m scripts.calibrate_router fit --report "$PolicyRun-cal/report.json" --annotations "$PolicyRun-cal/annotations.json" --output "$PolicyRun-policies"
if ($LASTEXITCODE -ne 0) { throw 'Policy fit failed.' }

$SavedFlywheelEnabled = $env:FLYWHEEL_ENABLED
$env:FLYWHEEL_ENABLED = 'false'
try {
    & $Py -m scripts.calibrate_router test --policies "$PolicyRun-policies" --output "$PolicyRun-test"
    if ($LASTEXITCODE -ne 0) { throw 'Independent policy checks failed.' }
} finally {
    $env:FLYWHEEL_ENABLED = $SavedFlywheelEnabled
}
$env:WORKFLOW_POLICY_SINGLE_CONFIDENCE_PATH = "$PolicyRun-policies/policy_single.json"
$env:WORKFLOW_POLICY_MULTI_CONFIDENCE_PATH = "$PolicyRun-policies/policy_multi.json"
```

将两个 `WORKFLOW_POLICY_…_CONFIDENCE_PATH` 的值保存到仓库根目录 `.env` 的同名键，每项保留一行。PowerShell 的 `$env:` 赋值会传给当前窗口启动的子进程。后续打开新窗口时，客服会从 `.env` 加载保存的路径。

更多项目细节可见 [第 8 章 MCP 验收](./ch08-manual-acceptance.md)、[第 9 章演示及回执](./ch09-manual-acceptance.md)。
