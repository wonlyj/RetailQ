"""Summarize actual tokens by intent from the self-hosted Langfuse public API."""
import argparse
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path

import httpx

from retailq.config import Settings
from retailq.observability.tracing import TraceDestination
from retailq.observability.usage import LangfuseUsageReader


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--since', type=datetime.fromisoformat, required=True)
    parser.add_argument('--until', type=datetime.fromisoformat, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    destination = TraceDestination.from_settings(Settings())
    if destination is None:
        parser.error('configure the self-hosted Langfuse destination and keys')
    with httpx.Client(base_url=destination.base_url, auth=(destination.public_key, destination.secret_key),
                      timeout=10, trust_env=False) as client:
        rows = LangfuseUsageReader(client).summarize(since=args.since, until=args.until)
    report = json.dumps({'since': args.since.isoformat(), 'until': args.until.isoformat(),
                         'intents': [asdict(row) for row in rows]}, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as handle:
            handle.write(report + '\n')
    print(report)


if __name__ == '__main__':
    main()
