"""Check chapter-eight artifacts across HTTP, database and process boundaries."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    'A1': ('query_store_hours', None, '成功', 0),
    'A2-logistics': ('query_logistics', 'logistics', '成功', 0),
    'A2-warranty': ('query_warranty', 'after_sales', '成功', 0),
    'A2-return': ('query_return_progress', 'after_sales', '成功', 0),
    'A3': ('query_delivery_service_hours', 'logistics', '成功', 0),
    'A4': ('create_ticket', None, '成功', 0),
    'A5': ('create_ticket', None, '权限拒绝', 0),
    'A6-read': ('chapter_timeout_read', None, '超时', 1),
    'A6-write': ('create_ticket', None, '超时', 0),
}


def read_events(path):
    events = []
    for frame in path.read_text(encoding='utf-8').split('\n\n'):
        kind = next((line[7:] for line in frame.splitlines() if line.startswith('event: ')), None)
        if kind:
            data = '\n'.join(line[6:] for line in frame.splitlines() if line.startswith('data: '))
            events.append((kind, json.loads(data)))
    return events


def verify_run(run_dir):
    root = Path(run_dir).resolve()
    errors = []

    def read(name):
        return json.loads((root / name).read_text(encoding='utf-8'))

    def require(found, detail):
        if not found:
            errors.append(detail)

    try:
        manifest = read('manifest.json')
        require(manifest['mode'] in ('controlled', 'live') and bool(manifest['source_hashes']), 'invalid manifest')
        for name, digest in manifest['source_hashes'].items():
            source = (ROOT / name).resolve()
            require(source.is_relative_to(ROOT) and sha256(source.read_bytes()).hexdigest() == digest, f'source drift: {name}')
        pids = read('processes.json')
        distinct = {pids[k] for k in ('app_before', 'logistics_before', 'logistics_after', 'after_sales')}
        require(len(distinct) == 4 and all(type(p) is int and p > 0 for p in distinct)
                and pids['app_before'] == pids['app_after'], 'process continuity or isolation missing')
        counters = read('counters.json')
        require(counters['read_attempts'] == 2 and counters['write_attempts'] == 1, 'incorrect execution attempts')
        clarify = read_events(root / 'A4-clarify.sse')
        require(any(k == 'done' for k, _ in clarify) and not any(k in ('ticket_preview', 'tool_status', 'error') for k, _ in clarify)
                and any(k == 'token' and d.get('text') for k, d in clarify), 'clarifying turn incomplete')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        errors.append(f'run evidence unreadable: {exc}')

    for case, (name, server, status, retry) in CASES.items():
        try:
            record = read(case + '.json')
            cid = record['conversation_id']
            paths = [(root / p).resolve() for p in record['event_files']]
            if any(not p.is_relative_to(root) for p in paths):
                raise ValueError('event file escapes run directory')
            events = [event for path in paths for event in read_events(path)]
            require(any(k == 'meta' and d['conversation_id'] == cid for k, d in events), f'{case}: conversation mismatch')
            require(any(k == 'done' for k, _ in events) and not any(k == 'error' for k, _ in events), f'{case}: reply incomplete')
            audited = [a for a in record['audits'] if a['tool_name'] == name]
            if len(audited) != 1:
                raise ValueError('expected one terminal audit row')
            audit = audited[0]
            call_id = audit['tool_call_id']
            require(audit['conversation_id'] == cid and audit['tool_source'] == ('mcp' if server else 'builtin')
                    and audit['mcp_server'] == server and audit['status'] == status and audit['retry_count'] == retry
                    and type(audit['duration_ms']) is int and audit['duration_ms'] >= (1 if status == '超时' else 0),
                    f'{case}: incorrect terminal audit')
            terminal = 'completed' if status == '成功' else 'failed'
            require(any(k == 'tool_status' and d['tool_call_id'] == call_id and d['name'] == name
                        and d['status'] == terminal for k, d in events), f'{case}: missing matching tool receipt')
            tickets = record['tickets']
            require(len(tickets) == int(case in ('A4','A6-write')) and all(t['conversation_id'] == cid for t in tickets),
                    f'{case}: unexpected ticket changes')
            if case in ('A4','A5','A6-write'):
                card = next(d for k, d in events if k == 'ticket_preview')
                resume = read(case + '.resume.json')
                require(card['conversation_id'] == cid and card['tool_call_id'] == call_id
                        and bool(card['description']) and card['interrupt_id'] == resume['interrupt_id']
                        and bool(resume.get('cancel')) == (case == 'A5')
                        and bool(resume.get('confirm')) == (case != 'A5'), f'{case}: preview decision mismatch')
            if case == 'A4':
                answer = ''.join(d['text'] for k, d in events if k == 'token')
                require(len(tickets) == 1 and tickets[0]['ticket_no'] in answer, 'A4: answer missing persisted ticket number')
        except (OSError, ValueError, KeyError, TypeError, StopIteration) as exc:
            errors.append(f'{case}: {exc}')
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    errors = verify_run(parser.parse_args(argv).run_dir)
    print(json.dumps({'passed': not errors, 'errors': errors}, ensure_ascii=False))
    return int(bool(errors))


if __name__ == '__main__':
    raise SystemExit(main())
