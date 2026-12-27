#!/usr/bin/env python3
"""按每端配置解析 JSON 行或分片回执，生成状态级 summary.json。"""
import argparse
import json
import sys


def parse_events(text, spec=None, anomalies=None):
    """识别单行事件和分片事件，按 runId 与序号隔离；冲突、缺片与坏行计入异常。"""
    spec = spec or {}
    marker = spec.get('eventMarker', '[REPLAY_EVT]')
    fragment = spec.get('fragmentMarker', '[REPLAY_PART]')
    groups, events = {}, []
    errors = []
    for line in text.splitlines():
        if spec.get('ignoreMarker') and spec['ignoreMarker'] in line:
            continue
        is_part = bool(fragment and fragment in line)
        if is_part:
            raw = line.split(fragment, 1)[1]
        elif marker and marker in line:
            raw = line.split(marker, 1)[1]
        elif line.lstrip().startswith('{'):
            raw = line
        else:
            continue
        try:
            item = json.loads(raw.strip())
            if not isinstance(item, dict):
                raise ValueError
            if spec.get('runId') and item.get('runId') != spec['runId']:
                continue
            if not is_part:
                if item.get('phase'):
                    events.append(item)
                continue
            seq, part, count = item['seq'], item['part'], item['count']
            if not all(type(n) is int for n in (seq, part, count)) or not 0 <= part < count:
                raise ValueError
            key = (item.get('runId'), seq)
            if key not in groups:
                groups[key] = (count, item.get('esc', 0), {}, len(events))
                events.append(None)
            n, esc, parts, idx = groups[key]
            chunk = item['chunk']
            if (count != n or item.get('esc', 0) != esc or not isinstance(chunk, str)
                    or parts.get(part, chunk) != chunk):
                parts[-1] = None
            else:
                parts[part] = chunk
        except (ValueError, KeyError, TypeError):
            errors.append({'kind': 'unparseable'})
    for (run_id, seq), (count, esc, parts, idx) in groups.items():
        try:
            if -1 in parts or len(parts) != count or esc not in (0, 1):
                raise ValueError
            raw = ''.join(parts[i] for i in range(count))
            event = json.loads(json.loads('"' + raw + '"') if esc else raw)
            if (not isinstance(event, dict) or not event.get('phase')
                    or event.get('runId', run_id) != run_id):
                raise ValueError
            events[idx] = event
        except (ValueError, TypeError, KeyError):
            kind = 'conflict' if -1 in parts else 'incomplete' if len(parts) != count else 'unparseable'
            errors.append({'kind': kind, 'runId': run_id, 'seq': seq, 'expected': count,
                           'received': len(parts) - int(-1 in parts)})
    if anomalies is not None:
        anomalies.extend(errors)
    return [e for e in events if e is not None], len(errors)


def rows_from_events(events, default_state, notes):
    """事件 → 每 state 一行 summary（boot 分段归属；无 boot 时落 default_state 并披露）。"""
    by_state, order, current = {}, [], default_state
    for evt in events:
        if not isinstance(evt, dict):
            continue
        phase = str(evt.get('phase') or '')
        summary = evt.get('summary') if isinstance(evt.get('summary'), dict) else {}
        state_id = evt.get('stateId') or summary.get('stateId')
        rid = evt.get('requestId') or summary.get('requestId')
        if not phase.endswith(('.boot', '.hit', '.miss')):
            continue
        current = state_id or current
        if current not in by_state:
            by_state[current] = {'boot': None, 'hits': [], 'misses': []}
            order.append(current)
        row = by_state[current]
        if phase.endswith('.boot'):
            row['boot'] = row['boot'] or evt
        elif phase.endswith('.hit') and isinstance(rid, str) and rid.strip():
            row['hits'].append(rid)
        elif phase.endswith('.miss'):
            row['misses'].append(rid or summary.get('reason') or phase)
    rows = []
    for state_id in order:
        row = by_state[state_id]
        if row['boot'] is None:
            notes.append(f'{state_id}: 回执无 boot 事件（keyPath 缺测，请核对采集窗口）')
        # A repeated request ID from two transport channels is one observed hit.
        hits = list(dict.fromkeys(row['hits']))
        rows.append({'state': state_id, 'steps': 0, 'tabs': [], 'boot': row['boot'],
                     'hits': len(hits), 'hitIds': hits, 'misses': row['misses']})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--source-log', default=None, help='源端回放态 logcat 文件')
    ap.add_argument('--target-log', default=None, help='目标端回放态 logcat 文件')
    ap.add_argument('--out-stdout', action='store_true', help='不写 summary.json，仅打印统计')
    args = ap.parse_args()
    if not (args.source_log or args.target_log):
        ap.error('--source-log 与 --target-log 至少提供其一')

    import eval_lib as L  # 日志解析不依赖图像库
    cfg = L.load_config(args.config)
    dirs = L.out_dirs(cfg)
    states = L.states_of(cfg, args.config)
    default_state = states[0] if states else '(unknown)'
    report = {}

    for side, path in [('source', args.source_log), ('target', args.target_log)]:
        if not path:
            continue
        with open(path, encoding='utf-8', errors='replace') as f:
            events, anomalies = parse_events(f.read(), cfg['ends'][side].get('receipts'))
        notes = [f'回执异常 {anomalies} 组'] if anomalies else []
        rows = rows_from_events(events, default_state, notes)
        for r in rows:
            r['missIds'] = r['misses']
        dest = f'{dirs[side]}/summary.json'
        if not args.out_stdout:
            with open(dest, 'w', encoding='utf-8') as f:
                json.dump(rows, f, ensure_ascii=False, indent=1)
        report[side] = {'events': len(events), 'fragmentAnomalies': anomalies,
                        'states': {r['state']: {'hits': r['hits'], 'misses': len(r['missIds'])} for r in rows},
                        'notes': notes, 'written': None if args.out_stdout else dest}

    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
