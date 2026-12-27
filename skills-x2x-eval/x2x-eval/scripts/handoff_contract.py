"""Validate and bridge x2x.handoff/v1 manifests between x2x-migration and x2x-eval."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

from capture_evidence import load_evidence
import geometry_contract as geo
import handoff_evidence as evidence_files
import handoff_rules as rules
import metric_plan

PROTOCOL = 'x2x.handoff/v1'
VALID_BUCKETS = ('deterministic', 'remote-controlled', 'dynamic-external')


def _validate_capture_space(state, item, errors):
    modes = {}
    evidence = item.get('evidence', {})
    for end in evidence_files.ENDS:
        cs = evidence_files.side_space(item, end)
        nested = evidence.get(end, {}).get('captureSpace')
        if cs is None and nested is None and 'captureSpace' not in item:
            continue
        if isinstance(cs, dict):
            modes[end] = cs.get('mode')
        try:
            checked = geo.validate_space(cs)
            if nested is not None and geo.validate_space(nested) != checked:
                raise ValueError('conflicting evidence.captureSpace')
        except ValueError as exc:
            errors.append(f'{state}.{end}: {exc}')
    if len(modes) == 2 and modes['source'] != modes['target']:
        errors.append(f'{state}: CAPTURE_SPACE_MISMATCH (source={modes["source"]}, target={modes["target"]})')


def _validate_timeline(state: str, tl, errors: list, warnings: list) -> None:
    if tl is None:
        return
    try:
        tail_ms = rules.check_timeline(tl)
    except ValueError as exc:
        errors.append(f'{state}: {exc}')
        return
    if tl.get('mode', 'fixed-offset') != 'fixed-offset':
        warnings.append(f'{state}: fixed-offset is recommended to avoid VFR drift')
    if tail_ms < 1500:
        warnings.append(f'{state}: actionTimeline tail steady window is {tail_ms}ms (< 1500ms recommended)')


def _replay(item):
    # Replay commands need a known video clock, measured area and concrete inputs
    # on both sides. A business target alone remains an observation.
    from action_geometry import project
    from capture_hook import recording
    tl = item['actionTimeline']
    if (tl.get('mode', 'fixed-offset') != 'fixed-offset' or
            tl.get('clockOrigin', 'video-start') != 'video-start' or not item.get('captureSpace')):
        return []
    commands = []
    for step in tl['steps']:
        if step.get('action') not in ('tap', 'swipe', 'text') or not ('args' in step or 'argsByEnd' in step):
            return []
        args = {end: project(step, end, geo.validate_space(evidence_files.side_space(item, end)))['args']
                for end in evidence_files.ENDS}
        command = dict(action=step['action'], argsByEnd=args, atMs=step['atMs'])
        if 'stepId' in step:
            command['stepId'] = step['stepId']
        commands.append(command)
    recording(dict(state=item['state'], interactions=commands, capture=dict(video=True, seconds=tl['seconds'])), {})
    return commands


def validate_handoff(doc: dict, base_dir: str | Path | None = None) -> dict:
    return _check(doc, base_dir, {})


def _check(doc, base_dir, resolved):
    errors = []
    warnings = []
    if not isinstance(doc, dict):
        return {'ok': False, 'errors': ['handoff manifest must be a JSON object'], 'warnings': [], 'summary': {}}
    if doc.get('protocol') != PROTOCOL:
        errors.append(f'protocol must be {PROTOCOL!r}, got {doc.get("protocol")!r}')
    if not isinstance(doc.get('runId'), str) or not doc['runId'].strip():
        errors.append('missing runId')
    states = doc.get('states')
    if not isinstance(states, list) or not states:
        errors.append('states must be a non-empty list')
        return {'ok': False, 'errors': errors, 'warnings': warnings, 'summary': {}}

    ends_cfg = doc.get('ends', {})
    if not isinstance(ends_cfg, dict) or any(not isinstance(ends_cfg.get(e, {}), dict) for e in evidence_files.ENDS):
        return {'ok': False, 'errors': ['invalid ends'], 'warnings': warnings, 'summary': {}}
    try:
        # Reject invalid JSON values before publishing a snapshot.
        json.dumps(doc, allow_nan=False)
    except (TypeError, ValueError) as exc:
        return {'ok': False, 'errors': [str(exc)], 'warnings': warnings, 'summary': {}}
    base = Path(base_dir).resolve() if base_dir else None
    seen = set()
    buckets = {}
    owners = {}

    for item in states:
        if not isinstance(item, dict) or not item.get('state'):
            errors.append('every state entry must be an object with non-empty state')
            continue
        st = item['state']
        if not isinstance(st, str) or not re.fullmatch(r'[\w-][\w.:-]*(?:#after)?', st):
            errors.append('invalid state identifier')
            continue
        if st in seen:
            errors.append(f'duplicate state: {st}')
            continue
        seen.add(st)

        bucket = item.get('stateBucket', 'deterministic')
        if bucket not in VALID_BUCKETS:
            errors.append(f'{st}: invalid stateBucket={bucket!r}')
        else:
            buckets[bucket] = buckets.get(bucket, 0) + 1
            if bucket != 'deterministic' and not rules.identity(item.get('bucketReason')):
                errors.append(f'{st}: stateBucket={bucket!r} requires non-empty bucketReason')

        if 'expectedAfterSha256' in item and not rules.file_digest(item['expectedAfterSha256']):
            errors.append(f'{st}: invalid expectedAfterSha256')
        for field in ('fixtureId', 'unit', 'kind', 'behaviorClass'):
            if field in item and not rules.identity(item[field]):
                errors.append(f'{st}: invalid {field}')
        prior = len(errors)
        _validate_timeline(st, item.get('actionTimeline'), errors, warnings)
        try:
            if not isinstance(item.get('evidence', {}), dict):
                raise ValueError('invalid evidence')
            rules.check_execution_bindings(item, owners)
            rules.check_page_rules(item)
            _validate_capture_space(st, item, errors)
            if len(errors) == prior:
                if item.get('actionTimeline'):
                    _replay(item)
                resolved[st] = evidence_files.resolve(item, ends_cfg, doc['runId'], base)
        except (ValueError, KeyError, OSError, TypeError, AttributeError) as exc:
            errors.append(f'{st}: {exc}')

    for item in states:
        if (isinstance(item, dict) and isinstance(item.get('artifacts'), dict)
                and str(item.get('state')) + '#after' in seen and any(
                'after' in channels for channels in (item.get('artifacts') or {}).values()
                if isinstance(channels, dict))):
            errors.append('duplicate after artifact')
    if not errors and ('metricPlan' in doc or 'metricPlanSha256' in doc):
        try:
            if ('metricPlan' not in doc or
                    doc.get('metricPlanSha256') != metric_plan.digest(metric_plan.compile_plan(doc))):
                errors.append('metric plan changed')
        except (ValueError, TypeError, KeyError) as exc:
            errors.append(f'invalid metric plan: {exc}')
    return {
        'ok': not errors,
        'errors': errors,
        'warnings': warnings,
        'summary': {'totalStates': len(seen), 'byBucket': buckets},
    }


def to_eval_config(doc: dict, output_root: str | Path, base_dir: str | Path | None = None) -> dict:
    files = {}
    check = _check(doc, base_dir, files)
    if not check['ok']:
        raise ValueError('invalid handoff manifest: ' + '; '.join(check['errors']))

    ends_in = doc.get('ends') or {}
    if base_dir is None and any('artifacts' in item for item in doc['states']):
        raise ValueError('base_dir required to materialize handoff artifacts')
    resolved, spaces, snapshot = evidence_files.prepare(doc, output_root, files)
    out_root = str(resolved)
    roots = {end: str(resolved / end) for end in evidence_files.ENDS}

    state_matrix = []
    gate_states = []
    for item in doc['states']:
        st = item['state']
        unit = item.get('unit') or ('page' if item.get('kind') == 'page' else 'component')
        kind = item.get('kind') or ('page' if unit == 'page' else 'static')
        fid = item.get('fixtureId') or st
        bucket = item.get('stateBucket', 'deterministic')
        tl = item.get('actionTimeline')

        sm_entry = {
            'state': st,
            'fixtureId': fid,
            'unit': unit,
            'kind': kind,
            'stateBucket': bucket,
        }
        if 'executionBindings' in item:
            sm_entry['executionBindings'] = {k: dict(v) for k, v in item['executionBindings'].items()}
        if item.get('bucketReason'):
            sm_entry['bucketReason'] = item['bucketReason']
        if item.get('behaviorClass'):
            sm_entry['behaviorClass'] = item['behaviorClass']
        if isinstance(tl, dict):
            sm_entry['capture'] = {'video': True, 'seconds': tl['seconds']}
            sm_entry['actionTimeline'] = tl
            # A projection of observed actions is not itself an execution receipt.
            commands = _replay(item)
            if commands:
                sm_entry['interactions'] = commands
        state_matrix.append(sm_entry)

        ev_in = item.get('evidence') or {}
        cs_in = item.get('captureSpace')
        evidence = {'source': dict(ev_in.get('source') or {}), 'target': dict(ev_in.get('target') or {})}
        if cs_in:
            for end in evidence_files.ENDS:
                source = evidence_files.side_space(item, end)
                evidence[end]['captureSpace'] = spaces.get((st, end)) or geo.validate_space(source)
            sm_entry['captureSpace'] = {end: evidence[end]['captureSpace'] for end in evidence_files.ENDS}
        gate_entry = {
            'state': st,
            'fixtureId': fid,
            'unit': unit,
            'kind': kind,
            'stateBucket': bucket,
            'evidence': evidence,
        }
        if item.get('bucketReason'):
            gate_entry['bucketReason'] = item['bucketReason']
        if 'expectedAfterSha256' in item:
            gate_entry['expectedAfterSha256'] = item['expectedAfterSha256']
        gate_states.append(gate_entry)
        if any('after' in channels for channels in item.get('artifacts', {}).values()):
            gate_states.append(dict(gate_entry, state=st+'#after', kind='after'))

    snapshot['runId'] = doc['runId']
    snapshot['matrixSha256'] = evidence_files.binding_digest(state_matrix)
    snapshot['statesSha256'] = evidence_files.binding_digest(gate_states)
    config = {
        'handoffProtocol': PROTOCOL,
        'run': {
            'id': doc['runId'],
            'outputRoot': out_root,
            'intent': 'ui',
            'evaluationScope': 'ui',
            'denominatorLabel': '交付清单中的双端状态',
        },
        'ends': {
            'source': {'label': (ends_in.get('source') or {}).get('label', 'Source')},
            'target': {'label': (ends_in.get('target') or {}).get('label', 'Target')},
        },
        'dataContract': {'failClosed': True},
        'capture': {'enabled': False},
        'normalization': {'thr_lpips': 0.1, 'psnrRef': 40.0, 'mseRef': 6500.0},
        'videoScoring': {'version': 'video-v2'},
        'stateMatrix': state_matrix,
        'comparabilityGate': {
            'enabled': True,
            'roots': roots,
            'handoffSnapshot': snapshot,
            'states': gate_states,
        },
    }
    checks = {item['state'] + ('#after' if frame == 'after' else ''): rule
              for item in doc['states'] for frame, rule in item.get('pageChecks', {}).items()}
    if checks:
        config['comparabilityGate']['pageChecks'] = checks
        snapshot['pageChecksSha256'] = evidence_files.binding_digest(checks)
    if 'metricPlan' in doc:
        config['metricPlan'] = metric_plan.compile_plan(doc)
        config['thresholds'] = dict(config['metricPlan']['thresholds'])
        snapshot['metricPlanSha256'] = doc['metricPlanSha256']
        snapshot['measurementSha256'] = evidence_files.measurement_digest(config)
    return config


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Validate and bridge x2x.handoff/v1 manifests for x2x-eval.')
    ap.add_argument('--handoff', required=True, help='Path to handoff JSON manifest')
    ap.add_argument('--base-dir', default=None, help='Base directory for resolving relative artifact paths')
    ap.add_argument('--emit-eval-config', default=None, help='Optional path to write generated eval-config.json')
    ap.add_argument('--output-root', default='ends', help='run.outputRoot for generated eval-config.json')
    args = ap.parse_args(argv)

    handoff_path = Path(args.handoff)
    try:
        doc = load_evidence(handoff_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        print(json.dumps(dict(ok=False, errors=[str(exc)]), ensure_ascii=False))
        return 2
    base_dir = args.base_dir or str(handoff_path.resolve().parent)
    result = validate_handoff(doc, base_dir=base_dir)
    if args.emit_eval_config and result['ok']:
        try:
            cfg = to_eval_config(doc, output_root=args.output_root, base_dir=base_dir)
        except (ValueError, OSError) as exc:
            result.update(ok=False, errors=[str(exc)])
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 2
        result['outputRoot'] = cfg['run']['outputRoot']
        out_path = Path(args.emit_eval_config)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        result['emittedEvalConfig'] = str(out_path)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ok'] else 2


if __name__ == '__main__':
    sys.exit(main())
