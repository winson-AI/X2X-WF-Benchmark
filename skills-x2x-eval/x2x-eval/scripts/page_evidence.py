"""Optional, screenshot-bound page identity checks. Never a component or authentication proof."""
import hashlib
import json
import math
from pathlib import Path
import unicodedata


def _text(s):
    if not isinstance(s, str):
        return ''
    return ' '.join(unicodedata.normalize('NFKC', s).casefold().split()).lstrip('•· ')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _observations(png, digest, state, end, size, bound=False):
    # Do not fall back on a hidden accessibility tree if a visual observation disagrees.
    ocr = png.with_suffix('.ocr.json')
    if ocr.exists() and not bound:
        raw = ocr.read_bytes()
        doc = json.loads(raw)
        if (doc['sha256'], doc['state'], doc['end']) != (digest, state, end):
            raise ValueError('OCR identity')
        return 'ocr', doc['lines'], _sha(raw)
    after = bound and state.endswith('#after')
    base = state[:-6] if after else state
    capture = png.with_name(base + '.capture.json').read_bytes()
    receipt = json.loads(capture)
    raw = png.with_suffix('.dom.json').read_bytes()
    dom = json.loads(raw)
    if bound:
        from handoff_rules import receipt_identity
        matches = receipt_identity(receipt, base, end)
    else:
        matches = receipt['state'] == base and receipt['end'] == end

    def stamp(key):
        if bound and key not in receipt:
            return receipt['handoffDigests'][key]
        return receipt[key]['sha256']
    if (not matches or receipt['status'] != 'OBSERVED'
            or stamp('after' if after else 'screenshot') != digest
            or stamp('afterDom' if after else 'dom') != _sha(raw)
            or dom['stateId'] != state or dom['viewport'] != list(size)):
        raise ValueError('DOM identity')
    return 'dom', dom['nodes'], _sha(capture)


def _visible(edges, bounds):
    # Normalized top-left xywh. A flat box, divider or solid placeholder does not
    # have multiple horizontal transitions on several scanlines like a text run.
    if not isinstance(bounds, list) or len(bounds) != 4:
        return False
    x, y, w, h = map(float, bounds)
    if not all(map(math.isfinite, (x, y, w, h))) or min(w, h) <= 0 or not .04 < y+h/2 < .96:
        return False
    if x < 0 or y < 0 or x+w > 1.00001 or y+h > 1.00001:
        return False
    height, width = edges.shape
    patch = edges[max(0, int(y*height)):int(min(1, y+h)*height),
                  max(0, int(x*width)):int(min(1, x+w)*width)]
    return (patch.sum(axis=1) >= 6).sum() >= 3


def check(path, state, end, rule, *, bound=False):
    """Verify expected text at visible locations, retaining counts and hashes, never OCR text."""
    import io
    from PIL import Image
    from honest_delivery import page_content_metrics

    if not isinstance(rule, dict):
        raise ValueError('pageChecks requires a rule object per page')
    anchors = rule.get('anchors')
    excluded = rule.get('exclude', [])
    if not isinstance(anchors, list) or not isinstance(excluded, list):
        raise ValueError('pageChecks requires anchors[] and optional exclude[]')
    required = {_text(a) for a in anchors}
    if len(required) < 2 or any(len(a) < 2 for a in required) or not all(map(_text, excluded)):
        raise ValueError('pageChecks requires two distinct non-trivial anchors and nonempty exclusions')
    png = Path(path)
    data = png.read_bytes()
    digest = _sha(data)
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != 'PNG' or min(image.size) < 64 or len(data) < 2048:
                return dict(sha256=digest, status='UNVERIFIED')
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            signals, edges = page_content_metrics(image)
            size = image.size
    except (OSError, ValueError, SyntaxError):
        return dict(sha256=digest, status='UNVERIFIED')
    result = dict(sha256=digest, signals=signals, required=len(required), matched=0,
                  ruleSha256=_sha(json.dumps(rule, sort_keys=True).encode()))
    if not signals['hasStructure']:
        return dict(result, status='NO_STRUCTURE')
    try:
        channel, entries, evidence_hash = _observations(png, digest, state, end, size, bound)
        if not isinstance(entries, list) or not all(isinstance(n, dict) for n in entries):
            raise ValueError('malformed entries')
        result.update(channel=channel, evidenceSha256=evidence_hash)
        visible = {_text(n.get('text')) for n in entries if _text(n.get('text'))
                   and _visible(edges, n.get('bounds'))}
        forbidden = any(_text(x) in text for x in excluded for text in visible)
        result.update(matched=len(required & visible), excluded=forbidden)
        ok = not forbidden and required <= visible
        return dict(result, status='VERIFIED' if ok else 'WRONG_STATE')
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return dict(result, status='UNVERIFIED')


def verify_inputs(cfg, rows, roots):
    """Stop a later metrics/report run from silently using a stale or absent page check."""
    gate = cfg.get('comparabilityGate') or {}
    checks = gate.get('pageChecks') or {}
    bound = bool((gate.get('handoffSnapshot') or {}).get('pageChecksSha256'))
    for row in rows.values():
        if row.get('disclosures', {}).get('pageStatus') and row.get('state') not in checks:
            raise ValueError('pageChecks changed, rerun comparability_gate')
    for state, rule in checks.items():
        row = rows.get(state) or {}
        if row.get('verdict') == 'N/A':
            continue
        if (row.get('state') != state or row.get('verdict') != 'COMPARABLE'
                or row.get('kind') != ('after' if bound and state.endswith('#after') else 'page')
                or row.get('unit') != 'page' or row.get('reasons')
                or row.get('disclosures', {}).get('pageStatus') not in ('VERIFIED', 'LOW_INFO_VERIFIED')):
            raise ValueError(f'{state}: missing page comparability receipt')
        for end in ('source', 'target'):
            png = Path(roots[end]) / (state + '.png')
            saved = row[end].get('pageCheck')
            if not saved or saved.get('status') != 'VERIFIED' or not png.is_file() or not png.stat().st_size:
                raise ValueError(f'{state}/{end}: missing page evidence')
            if saved.get('sha256') != _sha(png.read_bytes()) or saved != check(png, state, end, rule, bound=bound):
                raise ValueError(f'{state}/{end}: page evidence changed, rerun comparability_gate')


def diagnostics(rows):
    pages = [r for r in rows if r.get('kind') == 'page' and r.get('unit') == 'page']
    return dict(total=len(pages), comparable=sum(r.get('verdict') == 'COMPARABLE' for r in pages),
                lowInfoVerified=[r['state'] for r in pages
                                 if r.get('disclosures', {}).get('pageStatus') == 'LOW_INFO_VERIFIED'])


def suggest_anchors(source_png, target_png, state, min_len=4):
    """列出双端均通过 _visible(edges, bounds) 门槛的共同可见文本候选，辅助挑选 pageChecks 锚点。"""
    import io
    from PIL import Image
    from honest_delivery import page_content_metrics

    channels = {}
    visible_maps = {}
    for end, path in (('source', source_png), ('target', target_png)):
        png = Path(path)
        data = png.read_bytes()
        digest = _sha(data)
        with Image.open(io.BytesIO(data)) as image:
            _, edges = page_content_metrics(image)
            size = image.size
        channel, entries, _ = _observations(png, digest, state, end, size)
        channels[end] = channel
        vis = {}
        for node in entries:
            if not isinstance(node, dict):
                continue
            raw = node.get('text')
            norm = _text(raw)
            if len(norm) >= min_len and _visible(edges, node.get('bounds')):
                vis.setdefault(norm, raw.strip() if isinstance(raw, str) else norm)
        visible_maps[end] = vis
    common_keys = sorted(set(visible_maps['source']) & set(visible_maps['target']),
                         key=lambda s: (-len(s), s))
    common_raw = [visible_maps['source'][k] for k in common_keys]
    return {
        'state': state,
        'channels': channels,
        'minLen': min_len,
        'commonVisible': common_raw,
        'suggestedAnchors': common_raw[:2],
        'sourceOnlyCount': len(set(visible_maps['source']) - set(visible_maps['target'])),
        'targetOnlyCount': len(set(visible_maps['target']) - set(visible_maps['source'])),
    }


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='page_evidence helper CLI')
    ap.add_argument('--suggest-anchors', nargs=3, metavar=('SOURCE_PNG', 'TARGET_PNG', 'STATE'),
                    help='列出双端均通过可见性边沿门槛的共同文本候选')
    ap.add_argument('--min-len', type=int, default=4, help='候选锚点最小字符长度（默认 4）')
    args = ap.parse_args()
    if args.suggest_anchors:
        src, tgt, st = args.suggest_anchors
        print(json.dumps(suggest_anchors(src, tgt, st, min_len=args.min_len),
                         ensure_ascii=False, indent=2))
    else:
        ap.print_help()
