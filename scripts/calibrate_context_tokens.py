"""Compare character estimates with usage from fixed synthetic samples."""
import argparse
import asyncio
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from langchain_core.messages import HumanMessage, SystemMessage

from retailq.config import Settings
from retailq.conversation_context.tokens import TokenEstimator, calculate_budget
from retailq.gateway import OpenAIModelGateway


async def calibrate_samples(gateway, samples: list[dict], settings: Settings) -> dict:
    estimator = TokenEstimator(settings)
    rows = []
    for sample in samples:
        messages = [SystemMessage(content='以下内容全是合成校准数据，只回复OK。'), HumanMessage(content=sample['text'])]
        row = {'id':sample['id'], 'estimated_input_tokens':estimator.messages(messages), 'provider_input_tokens':None}
        try:
            response = await gateway.model.ainvoke(messages, max_tokens=8)
            usage = response.usage_metadata or {}
            value = usage.get('input_tokens')
            if type(value) is int and value >= 0:
                row['provider_input_tokens'] = value
                row['underestimated'] = row['estimated_input_tokens'] < value
            row['finish_reason'] = response.response_metadata.get('finish_reason')
        except Exception as exc:
            row['error_type'] = type(exc).__name__  # Never expose exception secrets.
        rows.append(row)
    budget = calculate_budget(settings, static_prefix_tokens=0)
    return {'verified': bool(rows) and all(r['provider_input_tokens'] is not None and not r.get('underestimated') for r in rows),
            'rows':rows, 'budget':asdict(budget), 'estimator':{'chinese_ratio':settings.context_chinese_token_ratio,
            'ascii_chars_per_token':settings.context_ascii_chars_per_token}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    args = parser.parse_args(argv)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    samples_path = Path(__file__).resolve().parents[1] / 'evals/ch07_token_samples.jsonl'
    samples_raw = samples_path.read_bytes()
    samples = [json.loads(line) for line in samples_raw.decode('utf-8').splitlines() if line.strip()]
    settings = Settings()
    if not settings.is_ready:
        parser.error('Configure the existing chat upstream before calibration.')
    async def run():
        gateway = OpenAIModelGateway(settings)
        try:
            return await calibrate_samples(gateway, samples, settings)
        finally:
            await gateway.aclose()
    report = asyncio.run(run())
    report.update(source_sha=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
                  samples_sha256=sha256(samples_raw).hexdigest(), model=settings.openai_model)
    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'verified':report['verified'],'samples':len(samples),'report':str(output/'report.json')}))
    return 0 if report['verified'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
