# 第 9 章可观测性与数据飞轮演示

本机演示使用 3308 的 `retailq_test`、19531 的 Milvus 及第 4 章合成语料。发布会在这个隔离知识库追加一条演示 FAQ。按[完整启动指南](local-startup.md)接入既有数据库卷并保留项目 `.env`，新目录存放本轮回执。下列 PowerShell 命令在仓库根目录执行。

## 自部署 Langfuse

### 复用本机验收实例

第 9 章验收实例使用 `artifacts/verification/ch09/T7/langfuse-local.env`。在原 PowerShell 窗口执行下面的命令。健康检查若返回 `OK`，直接继续“迁移、校准与启动”一节。

```powershell
Set-Location -LiteralPath 'D:\AI-Agent\RetailQ' -ErrorAction Stop
$LfEnv = (Resolve-Path -LiteralPath 'artifacts/verification/ch09/T7/langfuse-local.env' -ErrorAction Stop).Path
Invoke-RestMethod -Uri 'http://127.0.0.1:3009/api/public/health' -TimeoutSec 5 -ErrorAction Stop
```

### 首次部署或启动已停止的实例

从仓库根目录运行。已有实例继续使用部署时的配置文件和密钥。如配置在其他位置，请把下列 `$LfEnv` 的路径替换为原文件。只有首次部署才生成密钥。下面的命令兼容 Windows PowerShell 5.1 和 PowerShell 7。

```powershell
Set-Location -LiteralPath 'D:\AI-Agent\RetailQ' -ErrorAction Stop
$LfEnv = Join-Path (Get-Location).Path 'artifacts/verification/ch09/T7/langfuse-local.env'
if (!(Test-Path -LiteralPath $LfEnv -PathType Leaf)) {
  $LfEnv = Join-Path (Get-Location).Path 'artifacts/verification/ch09/langfuse.env'
}
if (!(Test-Path -LiteralPath $LfEnv)) {
  function New-LfSecret {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
      $rng.GetBytes($bytes)
      return [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
    } finally {
      $rng.Dispose()
    }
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
$Docker = (Get-Command docker -ErrorAction SilentlyContinue).Source
if (!$Docker) { $Docker = "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin\docker.exe" }
& $Docker compose --env-file $LfEnv -f compose.langfuse.yaml config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Langfuse Compose config failed.' }
& $Docker compose --env-file $LfEnv -f compose.langfuse.yaml up -d --wait
if ($LASTEXITCODE -ne 0) { throw 'Langfuse Compose startup failed.' }
Invoke-RestMethod -Uri 'http://127.0.0.1:3009/api/public/health' -TimeoutSec 5 -ErrorAction Stop
```

Langfuse 4.90.0 的界面绑定到 `127.0.0.1:3009`。用 `$LfEnv` 对应文件中的 `LF_ADMIN_EMAIL` 和 `LF_ADMIN_PASSWORD` 登录，进入 `RetailQ ch09`。[Langfuse 登录页](http://127.0.0.1:3009)

## 迁移、校准与启动

已有第 8 章隔离环境时复用原容器，启动 MySQL、Milvus 和两个 MCP Server。全新环境按第 8 章指南准备隔离数据库、演示语料、已有政策策略和原项目模型配置。两个 MCP Server 分别运行 `python -m retailq.mcp_servers.logistics` 和 `python -m retailq.mcp_servers.after_sales`。 [第 8 章人工验收](ch08-manual-acceptance.md)

若 [RetailQ 健康检查](http://127.0.0.1:18809/health) 已返回 `ok`，可直接打开 [飞轮后台](http://127.0.0.1:18809/flywheel)。需要在当前窗口执行评估或用量命令时，运行下面的配置命令即可，保留已运行的 `uvicorn` 进程。

```powershell
$Py = '.\.venv\Scripts\python.exe'
& $Py -m pip install -r requirements-dev.lock
& $Py -m pip check
$env:PYTHONUTF8 = '1'
$env:MYSQL_HOST = '127.0.0.1'
$env:MYSQL_PORT = '3308'
$env:MYSQL_DATABASE = 'retailq_test'
$env:MILVUS_URI = 'http://127.0.0.1:19531'
$env:MILVUS_COLLECTION_PREFIX = 'eval_ch04'
$env:KNOWLEDGE_DATA_DIR = 'artifacts/ch04-eval-knowledge'
$env:KNOWLEDGE_ENABLED = 'true'
$env:RERANK_REUSE_EMBEDDING_KEY = 'true'
$env:MODEL_CONTEXT_WINDOW = '131072'
$env:FLYWHEEL_ENABLED = 'true'
$env:WORKFLOW_CHECKPOINT_PATH = 'artifacts/verification/ch09/demo-graph.sqlite'
Get-Content -LiteralPath $LfEnv | ForEach-Object {
  if ($_ -match '^(LANGFUSE_(BASE_URL|PUBLIC_KEY|SECRET_KEY))=(.+)$') {
    [Environment]::SetEnvironmentVariable($Matches[1], $Matches[3], 'Process')
  }
}
& $Docker compose up -d --wait
if ($LASTEXITCODE -ne 0) { throw 'RetailQ dependencies startup failed.' }
& $Py -m scripts.migrate_flywheel --scope acceptance

$env:FLYWHEEL_CONFIDENCE_PATH = 'artifacts/evals/ch09/evidence-frozen-ch04-window131072/policy.json'
if (!(Test-Path -LiteralPath $env:FLYWHEEL_CONFIDENCE_PATH)) {
  $Cal = 'artifacts/evals/ch09/demo-calibration'
  & $Py -m scripts.calibrate_flywheel collect --split calibration --output "$Cal/calibration.json"
  & $Py -m scripts.calibrate_flywheel fit --checkpoint "$Cal/calibration.json" --output "$Cal/policy.json"
  $env:FLYWHEEL_CONFIDENCE_PATH = "$Cal/policy.json"
}
& $Py -m uvicorn retailq.app:app --host 127.0.0.1 --port 18809
```

`collect` 默认校验并复用第 4 章的冻结检索结果。基础语料或检索模型变化时，加 `--live` 重新采集 `calibration` 与独立 `test`。`fit` 只读校准划分。独立回看使用 `compare --checkpoint <test.json> --policy <policy.json> --previous-policy <第4章策略> --output <comparison.json>`。本次线上窗口用 `artifacts/evals/ch09/evidence-frozen-ch04-window131072/policy.json`。

在单独窗口加载同一项目环境和同一份策略，再长跑 worker。默认定时评估间隔为一天。先用手动与定时单轮命令确认趋势时，可按下一节启动一次性 worker。评估失败可用相同输出路径继续，数据身份变化时为新配置另开完整轮次。

```powershell
$env:FLYWHEEL_EVAL_INTERVAL_SECONDS = '86400'
$env:FLYWHEEL_EVAL_OUTPUT = 'artifacts/evals/ch09/scheduled'
& $Py -m scripts.flywheel worker
```

## 验收一圈

1. 在 [聊天页](http://127.0.0.1:18809/) 新建对话，问 `MH-LP50 底座防滑垫的直径有多少毫米？`。初始演示语料应触发兜底。再发一条 `你好！`，然后给较早答复点 👎，观察该条显示“反馈已保存”。
2. 在 [待审队列](http://127.0.0.1:18809/flywheel) 刷新。等 worker 归并后点开标题，核对两条来源、原话、当时的召回片段及分数。使用下方自动采集的 `seed` 时，后台会读到同样的两条来源。
3. 本机演示核准答案填 `演示规则：MH-LP50 底座防滑垫的直径为37毫米。`，分类填 `演示商品 / 规格`。点“通过并发布”，直到页面显示已发布和知识块编号。新对话重问，核对答复中的 `37毫米` 及可打开的引用。重复验收使用另一个未入库的合成缺口。
4. 对照 Langfuse 的请求树。知识轮展开 `retrieve`、`knowledge-retrieval` 和精排输出，业务轮问 `帮我查订单 1001 的物流到了哪里？`，展开工具执行和调用结果。用新对话问 `这个能退吗`，取消订单选择，初次和恢复应在同一个 trace ID 下。模型观察项显示 prompt、耗时及提供方返回的 token。
5. 在 [评估趋势](http://127.0.0.1:18809/flywheel#evaluations) 看每轮的 Recall@1/3/5/10、MRR@10 和 Faithfulness。点击指标卡切换折线，比较近两轮及分母。趋势分别标识语料变化和评估口径变化。

```powershell
# A manual round and a due scheduled round, using the same environment.
& $Py -m scripts.flywheel evaluate --output artifacts/evals/ch09/demo-manual
$env:FLYWHEEL_EVAL_OUTPUT = 'artifacts/evals/ch09/demo-scheduled'
& $Py -m scripts.flywheel worker --once

# Use a window covering your actual chat requests.
$End = [DateTimeOffset]::UtcNow
& $Py -m scripts.langfuse_usage --since $End.AddHours(-1).ToString('o') --until $End.ToString('o')
```

时间窗口按首个聊天请求起始时间选中 trace，再按最终意图合计实际模型返回的输入、输出和总 token。归并和评估的开销可在 Langfuse 以各自 trace 类型查看。`missing_usage` 统计缺方向用量的调用。

## 采集与复核回执

`seed` 会在隔离服务发出演示对话，并在后续一轮结束后对较早答复点踩。根据生成的 `seed.json` 找到两条 pool ID。已有历史待审量大时，用 `process --after-id <本轮较小的池ID减1> --limit 2` 单独处理这两条。确认没有别的线程在同一隔离库写入后，按上一节在网页核准。`capture` 将归并、二次回答、SQL、有效 Milvus 指纹和 Langfuse 观察项一起存档。评估完成后将两份 `report.json` 的实际路径传给 `attach`。

```powershell
$Out = 'artifacts/verification/ch09/accepted-demo'
& $Py -m scripts.ch09_acceptance $Out --trace-env $LfEnv seed --question 'MH-LP50 底座防滑垫的直径有多少毫米？'
& $Py -m scripts.ch09_acceptance $Out --trace-env $LfEnv capture --fact '37'
$Manual = 'artifacts/evals/ch09/demo-manual/report.json'
$Scheduled = (Get-ChildItem 'artifacts/evals/ch09/demo-scheduled' -Recurse -Filter report.json |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
& $Py -m scripts.ch09_acceptance $Out attach --manual $Manual --scheduled $Scheduled
& $Py -m scripts.ch09_proof $Out
```

## 本机实测回执

本次用网页核准审核项 3，发布知识块 54，重问得到 37 毫米并打开该块引用。另一次网页点踩保留了现有容量问题的原轮证据，审核人点了驳回。Langfuse 的本机观察项 API 读回 5 个实际 trace，覆盖知识兜底、工具、闲聊、同一轮暂停与恢复、审核后重问。发布后重问的两个检索模型也分别返回了真实用量。

| 运行 | 题数 | Recall@1 | Recall@10 | MRR@10 | Faithfulness |
| --- | ---: | ---: | ---: | ---: | ---: |
| 手动 1 | 80 | 89.06% | 100% | 97.66% | 100% |
| 定时 2 | 80 | 89.06% | 100% | 97.66% | 99.42% |

每轮检索分母为 64，Faithfulness 分母为 43。相同冻结语料上 Recall@3 和 Recall@5 两轮均为 100%。浏览器趋势显示 Faithfulness 下降 0.58 个百分点。已完成的回执目录为 `artifacts/verification/ch09/T11/live-01`，可用 `python -m scripts.ch09_proof artifacts/verification/ch09/T11/live-01` 复核。独立 80 题置信度对照报告在 `artifacts/evals/ch09/evidence-frozen-ch04-03/test-comparison.json`，新闸的误拒和漏放分别为 22、3，原闸为 16、1。

全量回归使用 `CH04_FAULT_DB=1`，1043 项通过，1 项因当前 Windows 环境无法创建符号链接而跳过。最后的脱敏和回执对账补丁另跑 8 项通过。日志在 `artifacts/verification/ch09/T11/full-c.log` 和 `artifacts/verification/ch09/T11/recheck-final.xml`。Langfuse 登录入口可达，本次追踪树通过已认证公共 API 复核，登录后的界面点击可按上文演示。
