"""Bind each handed-over file to the exact bytes the gate and scorers consume."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

import geometry_contract as geo
import handoff_rules as rules
from capture_evidence import load_evidence, check_receipt_space, digest, probe_video

ENDS = ('source', 'target')
SUFFIX = {'screenshot': '.png', 'after': '#after.png', 'dom': '.dom.json',
          'afterDom': '#after.dom.json', 'video': '.mp4', 'captureReceipt': '.capture.json',
          'videoAnchors': '.video-anchors.json'}


def side_space(item, end):
    block = item.get('captureSpace')
    if block is None:
        return None
    if not isinstance(block, dict):
        raise ValueError('captureSpace must be an object')
    if "rawViewport" not in block and set(block) & set(ENDS):
        if set(block) != set(ENDS):
            raise ValueError('captureSpace needs both ends')
        return block[end]
    return block


def _json(path):
    value = load_evidence(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError(f'{path.name}: expected a JSON object')
    return value


def inspect_side(item, end, run_id, paths, hashes):
    """Keep declared identities separate from derived content-space metadata."""
    state = item['state']
    receipt = _json(paths['captureReceipt']) if 'captureReceipt' in paths else {}
    rules.check_receipt(receipt, item, end, run_id, hashes)
    space = side_space(item, end)
    check_receipt_space(space, receipt, hashes)
    size = geo.verify_png(paths['screenshot'], space)
    geo.check_receipt_viewport(receipt, space, size)
    if isinstance(receipt.get('viewport'), (dict, list)):
        receipt['viewport'] = size
    if 'rawArtifacts' in receipt:
        _verified_archive(paths['captureReceipt'].parent, state)
    if 'after' in paths and geo.verify_png(paths['after'], space) != size:
        raise ValueError('after viewport mismatch')
    if 'afterDom' in paths and 'after' not in paths:
        raise ValueError('afterDom requires after screenshot')
    for channel in ('dom', 'afterDom'):
        if channel not in paths:
            continue
        from dom_adapter import load_dom
        try:
            dom = load_dom(paths[channel])
        except (SystemExit, KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f'{channel}: expected adapter DOM') from exc
        key = state + ('#after' if channel == 'afterDom' else '')
        expected_space = geo.validate_space(space)['coordinateSpace'] if space else 'raw-screen'
        already_content = space and space['mode'] == 'app-content' and dom.get('coordinateSpace') == 'app-content'
        if dom.get('stateId') != key or (not already_content and dom.get('coordinateSpace', expected_space) != expected_space):
            raise ValueError(f'{channel}: state or coordinate space mismatch')
        expected_size = space['contentBounds'][2:] if already_content else size
        if geo.viewport(dom.get('viewport')) != expected_size:
            raise ValueError(f'{channel}: viewport mismatch')
    if 'video' in paths:
        actual, duration = probe_video(paths['video'])
        video_space = receipt.get('videoCaptureSpace')
        if video_space is not None:
            video_space = geo.validate_space(video_space)
            if (not space or any(video_space[k] != geo.validate_space(space)[k] for k in (
                    'rawViewport', 'contentBounds', 'mode', 'statusBarPx'))):
                raise ValueError('video content area mismatch')
            expected = video_space['artifactViewport']
        elif space and actual == space['rawViewport']:
            video_space = geo.capture_space(actual, space['contentBounds'], pre_cropped=False,
                                             mode=space['mode'], status_bar_px=space.get('statusBarPx', 0))
            expected = actual
        else:
            video_space, expected = space, size
        if actual != expected:
            raise ValueError('video viewport mismatch')
        if video_space:
            receipt['videoCaptureSpace'] = geo.validate_space(video_space)
        timeline = item.get('actionTimeline') or {}
        if (timeline.get('durationBasis') != 'estimated' and
                abs(timeline.get('seconds', duration) - duration) > 0.5):
            raise ValueError('declared video duration mismatch')
        if timeline.get('clockOrigin', 'video-start') == 'video-start':
            for step in timeline.get('steps', []):
                if (step.get('atMs', 0) >= duration * 1000 or step.get('endMs', 0) > duration * 1000):
                    raise ValueError('video duration does not cover timeline')
        windows = (receipt.get('evidence') or {}).get('videoTimeline')
        if windows is not None:
            from capture_hook import validate_timeline
            steps = timeline.get('steps', [])
            if timeline.get('clockOrigin', 'video-start') != 'video-start':
                steps = [{k: s[k] for k in ('action', 'stepId') if k in s} for s in steps]
            if not isinstance(windows, list) or not windows or any(
                    not isinstance(w, dict) or not rules.identity(w.get('action'))
                    or w.get('clockOrigin', 'video-start') != 'video-start' for w in windows):
                raise ValueError('invalid videoTimeline')
            request = dict(channels=['video'], seconds=duration,
                           stateSpec=dict(interactions=steps or windows))
            validate_timeline(request, receipt['evidence'], builtin=True)
            if 'presentations' in receipt['evidence']:
                from capture_evidence import verify_presentations
                verify_presentations(paths['video'], duration, receipt['evidence']['presentations'], video_space)
    return receipt


def resolve(item, ends, run_id, base):
    artifacts = item.get('artifacts')
    digests = item.get('digests', {})
    if 'artifacts' not in item and 'digests' not in item:
        return {}
    if not isinstance(artifacts, dict) or set(artifacts) != set(ENDS):
        raise ValueError('artifacts need both ends')
    if not isinstance(digests, dict) or ('digests' in item and set(digests) != set(ENDS)):
        raise ValueError('incomplete digest matrix')
    result = {}
    for end in ENDS:
        files, declared = artifacts[end], digests.get(end, {})
        if not isinstance(files, dict) or 'screenshot' not in files:
            raise ValueError(f'{end}: screenshot required')
        if not isinstance(declared, dict) or (digests and set(declared) != set(files)):
            raise ValueError(f'{end}: incomplete artifact digests')
        root = (ends.get(end) or {}).get('root', f'ends/{end}')
        if not rules.identity(root):
            raise ValueError('invalid artifact root')
        directory = (base / root).resolve() if base is not None else None
        paths, hashes = {}, {}
        for channel, value in files.items():
            if not rules.identity(channel):
                raise ValueError('invalid artifact channel')
            if digests and not rules.file_digest(declared[channel]):
                raise ValueError(f'{end}.{channel}: invalid sha256')
            path = rules.artifact_path(directory, value)
            if path is None:
                continue
            sha = digest(path)
            if digests and declared[channel] != sha:
                raise ValueError(f'{end}.{channel}: sha256 mismatch')
            paths[channel], hashes[channel] = path, sha
        if base is not None:
            receipt = inspect_side(item, end, run_id, paths, hashes)
            result[end] = (paths, hashes, receipt)
    rules.independent_files({end: inputs[0] for end, inputs in result.items()})
    return result


def _verified_archive(folder, state):
    from sync_app_content import verify_state
    check = verify_state(folder, state)
    if not check['ok']:
        raise ValueError(f"{state}: invalid raw archive: {check['errors']}")


def _stage_archive(original, folder, state, receipt):
    # verify_state checks every derived file and the canonical archive names.
    # Construct paths from known roots here, never follow a receipt as a path.
    for name, entry in receipt['rawArtifacts'].items():
        sha = entry['sha256']
        rel = Path('.raw') / state / (sha + Path(name).suffix)
        if not re.fullmatch('[a-f0-9]{64}', sha) or str(rel) != entry['file']:
            raise ValueError('invalid raw archive entry')
        src = original / rel
        if src.is_symlink() or src.resolve() != src or digest(src) != sha:
            raise ValueError('changed raw archive')
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copyfile(src, target)
    for name, sha in receipt.get('interactionDigests', {}).items():
        if original.name != folder.name or not re.fullmatch(
                re.escape(folder.name) + r'(?:-(?:before_[ab]|after_(?:[ab]|e\d+))\.png|\.mp4)', name):
            raise ValueError('invalid interaction artifact')
        rel = Path('interaction') / state / name
        src, dest = original.parent / rel, folder.parent / rel
        if src.is_symlink() or src.resolve() != src or digest(src) != sha:
            raise ValueError('changed interaction capture')
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)


def _write_side(folder, state, resolved, space):
    paths, hashes, receipt = resolved
    for channel, src in paths.items():
        if channel not in SUFFIX:
            continue  # Additional producer files are checked but never inferred as scored inputs.
        dest = folder / (state + SUFFIX[channel])
        if dest.exists():
            raise ValueError('handoff artifact name collision')
        shutil.copyfile(src, dest)
        if digest(dest) != hashes[channel]:
            raise ValueError(f'{state}: changed during handoff')
        for rows in (receipt, receipt.get('channels')):
            if isinstance(rows, dict) and isinstance(rows.get(channel), dict):
                record = rows[channel]
                if record.get('sha256', hashes[channel]) != hashes[channel]:
                    raise ValueError(f'{channel} receipt digest mismatch')
                record.update(file=dest.name, sha256=hashes[channel])
    if space:
        receipt['captureSpace'] = geo.validate_space(space)
    path = folder / (state + SUFFIX['captureReceipt'])
    if path.exists():
        backup = folder / '.raw' / state / 'capture.json'
        backup.parent.mkdir(parents=True, exist_ok=True)
        path.rename(backup)
    receipt['handoffDigests'] = hashes
    path.write_text(json.dumps(receipt, ensure_ascii=False), encoding='utf-8')
    if 'rawArtifacts' in receipt:
        _stage_archive(paths['captureReceipt'].parent, folder, state, receipt)
        _verified_archive(folder, state)
    if space and space['mode'] == 'app-content' and not space['preCropped']:
        from sync_app_content import sync_state
        return sync_state(folder, state, space['contentBounds'],
                          status_bar_px=space.get('statusBarPx', 0))['captureSpace']
    return receipt.get('captureSpace')


def prepare(doc, root, files):
    """Stage a complete snapshot before publishing. Never edit a producer's inputs."""
    root = Path(root).resolve()
    root.parent.mkdir(parents=True, exist_ok=True)
    spaces, records = {}, {}
    with tempfile.TemporaryDirectory(prefix='.handoff-', dir=root.parent) as tmp:
        work = Path(tmp) / 'ends'
        for end in ENDS:
            (work / end).mkdir(parents=True)
        for item in doc['states']:
            state = item['state']
            for end, inputs in files[state].items():
                spaces[state, end] = _write_side(work / end, state, inputs, side_space(item, end))
        for end in (*ENDS, 'interaction'):
            records[end] = {str(p.relative_to(work / end)): digest(p)
                            for p in (work / end).rglob('*') if p.is_file()}
        if root.exists() and any(root.iterdir()):
            # A user's input tree can also be the requested output root.
            root = Path(tempfile.mkdtemp(prefix='.assessment-', dir=root)) / 'ends'
        work.rename(root)
    return root, spaces, dict(root=str(root), files=records)


def binding_digest(rows):
    packed = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(packed.encode('utf-8')).hexdigest()


def measurement_digest(cfg):
    gate = {k: v for k, v in cfg['comparabilityGate'].items() if k != 'handoffSnapshot'}
    snapshot = cfg['comparabilityGate']['handoffSnapshot']
    settings = {k: v for k, v in cfg.items() if k not in ('comparabilityGate', 'report')}
    return binding_digest(dict(gate=gate, settings=settings, files=snapshot.get('files')))


def verify_config(cfg):
    """Protect the imported observations while allowing separate evaluation settings."""
    gate = cfg.get('comparabilityGate') or {}
    snapshot = gate.get('handoffSnapshot') or {}
    run = cfg.get('run') or {}
    if (cfg.get('handoffProtocol') != 'x2x.handoff/v1' or not run.get('outputRoot')
            or not snapshot.get('runId') or snapshot['runId'] != run.get('id')
            or snapshot.get('matrixSha256') != binding_digest(cfg.get('stateMatrix'))):
        raise ValueError('handoff run or state matrix changed')
    if 'metricPlan' in cfg or 'metricPlanSha256' in snapshot or 'measurementSha256' in snapshot:
        if (not isinstance(cfg.get('metricPlan'), dict)
                or snapshot.get('metricPlanSha256') != binding_digest(cfg['metricPlan'])
                or cfg.get('thresholds') != cfg['metricPlan'].get('thresholds')
                or snapshot.get('measurementSha256') != measurement_digest(cfg)):
            raise ValueError('handoff metric plan or measurement settings changed')
    redirect = (cfg.get('liveCapture') or {}).get('endsDir')
    if (cfg.get('offlineVideo') or (cfg.get('capture') or {}).get('enabled')
            or (redirect and Path(redirect).resolve() != Path(run['outputRoot']).resolve())):
        raise ValueError('handoff capture override')
    verify_snapshot(gate, run['outputRoot'])
    if 'metricPlan' in cfg:
        plan = cfg['metricPlan']
        matrix = {item['state']: item for item in cfg['stateMatrix']}
        if plan.get('runId') != run['id'] or set(matrix) != set(plan.get('evidence', {})):
            raise ValueError('handoff metric plan scope changed')
        # A normalized image can have different bytes. Bind the original channel
        # digests kept in its staged receipt as well as the derived snapshot files.
        for state, binding in plan['evidence'].items():
            for end in ENDS:
                receipt = _json(Path(snapshot['root']) / end / (state + SUFFIX['captureReceipt']))
                if (matrix[state]['fixtureId'] != binding['fixtureId']
                        or receipt.get('handoffDigests') != binding['digests'][end]):
                    raise ValueError(f'{state}: metric evidence mismatch on {end}')
                if 'executionBindings' in matrix[state]:
                    rules.check_bound_receipt(receipt, state, end, matrix[state]['executionBindings'][end])


def verify_snapshot(gate, output_root=None):
    proof = gate.get('handoffSnapshot')
    if proof is None:
        raise ValueError('missing handoff snapshot')
    if gate.get('enabled', True) is not True or gate.get('captureManifests') or gate.get('interactionManifests'):
        raise ValueError('handoff gate override')
    if not isinstance(proof, dict) or proof.get('statesSha256') != binding_digest(gate.get('states')):
        raise ValueError('handoff gate states changed')
    if 'pageChecks' in gate or 'pageChecksSha256' in proof:
        if not gate.get('pageChecks') or proof.get('pageChecksSha256') != binding_digest(gate['pageChecks']):
            raise ValueError('handoff page checks changed')
    root = Path(proof['root'])
    if output_root is not None and Path(output_root).resolve() != root:
        raise ValueError('handoff outputRoot changed')
    for end in (*ENDS, 'interaction'):
        folder = root / end
        if end == 'interaction':
            expected = proof['files'].get(end, {})
            if folder.is_symlink() or any(p.is_symlink() for p in folder.rglob('*')) or expected != {
                    str(p.relative_to(folder)): digest(p) for p in folder.rglob('*') if p.is_file()}:
                raise ValueError('handoff interaction evidence changed')
            continue
        if Path(gate['roots'][end]).resolve() != folder:
            raise ValueError(f'handoff {end} root changed')
        expected = proof['files'][end]
        if not folder.is_dir() or folder.is_symlink():
            raise ValueError('missing or redirected handoff end')
        for name, sha in expected.items():
            path = folder / name
            if not path.is_relative_to(folder) or path.resolve() != path:
                raise ValueError(f'redirected handoff evidence: {end}/{name}')
            if path.is_symlink() or not path.is_file() or digest(path) != sha:
                raise ValueError(f'handoff evidence changed: {end}/{name}')
        # Unbound files can change the inferred denominator or crop through
        # manifest discovery even if all the original images are still intact.
        if any(p.is_symlink() or (p.is_file() and str(p.relative_to(folder)) not in expected)
               for p in folder.rglob('*')):
            raise ValueError(f'unbound handoff evidence: {end}')
        for row in gate['states']:
            if row.get(end) or row.get(end + 'Png'):
                raise ValueError('handoff gate input override')


def current_gate(cfg):
    # Do not reuse a gate from another run next to a copied configuration.
    from comparability_gate import gate
    block = cfg['comparabilityGate']
    return gate(dict(block, dataContract=cfg['dataContract']))
