param([ValidateSet('default','demo')][string]$Profile='demo')
# Dot-source from a PowerShell window. Existing .env secrets remain unchanged.
Set-Location (Split-Path $PSScriptRoot)
$env:PYTHONIOENCODING='utf-8'
$env:OPENBLAS_NUM_THREADS='1'
$env:OMP_NUM_THREADS='1'
$env:MYSQL_PORT='3308'
$env:MYSQL_DATABASE='retailq_test'
$env:MILVUS_URI='http://127.0.0.1:19531'
$env:MILVUS_COLLECTION_PREFIX='eval_ch04'
$env:KNOWLEDGE_DATA_DIR='artifacts/ch04-eval-knowledge'
$env:KNOWLEDGE_TOKENIZER_PATH='artifacts/knowledge/assets/tokenizer.json'
$env:KNOWLEDGE_ENABLED='true'
$env:KNOWLEDGE_SCHEDULE_ENABLED='false'
$env:RERANK_REUSE_EMBEDDING_KEY='true'
$env:RAG_CONFIDENCE_PATH="artifacts/evals/ch04/ch07-$Profile-relevance/policy.json"
$env:MODEL_CONTEXT_WINDOW=if($Profile -eq 'demo'){'18000'}else{'131072'}
$env:MAX_OUTPUT_TOKENS='2000'
$env:TOKEN_SAFETY_MARGIN='300'
$env:MAX_USER_INPUT_TOKENS='2000'
$env:MAX_AGENT_STEPS='3'
$env:TOOL_RESULT_MAX_TOKENS='1200'
$env:RERANK_TOP_K='5'
$env:WORKFLOW_POLICY_SINGLE_CONFIDENCE_PATH="artifacts/evals/ch06/ch07-$Profile-policies/policy_single.json"
$env:WORKFLOW_POLICY_MULTI_CONFIDENCE_PATH="artifacts/evals/ch06/ch07-$Profile-policies/policy_multi.json"
$env:WORKFLOW_CHECKPOINT_PATH="artifacts/ch07-acceptance/$Profile.sqlite"
