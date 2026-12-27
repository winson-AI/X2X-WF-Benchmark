"""Derive one App Content evidence set from untouched raw captures.

The raw viewport and contentBounds are always in device pixels. Screenshots
are cropped once, normalized DOM nodes are projected through the same box,
and original videos keep a separate per-frame mapping in the receipt.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from PIL import Image

import geometry_contract as geometry
from capture_evidence import load_evidence, check_receipt_space, digest as _sha256, probe_video


def _json(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode()


def _load(path):
    return load_evidence(path.read_text(encoding='utf-8'))


def _publish(updates):
    """Stage all bytes before replacing any file. Restore old files on errors."""
    staged, backups = {}, {}
    try:
        for path, data in updates.items():
            if path.is_symlink():
                raise ValueError(f'refusing symlink: {path}')
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
                staged[path] = Path(f.name)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        for path, tmp in staged.items():
            if path.exists():
                backup = tmp.with_suffix('.original')
                os.replace(path, backup)
                backups[path] = backup
            else:
                backups[path] = None
            os.replace(tmp, path)
    except BaseException:
        for path, old in reversed(backups.items()):
            if old:
                os.replace(old, path)
            else:
                path.unlink(missing_ok=True)
        raise
    else:
        for old in backups.values():
            if old:
                old.unlink()
    finally:
        for tmp in staged.values():
            tmp.unlink(missing_ok=True)


def _shift_box(box, bounds):
    names = ['x' if 'x' in box else 'left', 'y' if 'y' in box else 'top',
             'width' if 'width' in box else 'w', 'height' if 'height' in box else 'h']
    x, y, w, h = geometry.clip_to_content([box.get(k) for k in names], bounds)
    # Native APIs sometimes include both the origin/size and redundant edges.
    for keys, value in ((('x', 'left'), x), (('y', 'top'), y), (('w', 'width'), w),
                        (('h', 'height'), h), (('right',), x+w), (('bottom',), y+h)):
        for name in keys:
            if name in box:
                box[name] = value


def _dom_format(doc, override):
    # Frozen adapter DOM has always used normalized XYWH. Historical untyped
    # native trees use pixels/LTRB. Never guess the format from value ranges.
    frozen = doc.get('version') == 1 or doc.get('format') in ('uiautomator', 'runtime-tree')
    ratio = doc.get('unit') == 'ratio' or doc.get('coordinateSpace') == 'normalized' or frozen
    native = doc.get('rectFormat', 'xywh' if 'unit' in doc else 'ltrb')
    default = 'normalized-xywh' if ratio else 'px-' + native
    fmt = override or default
    if fmt not in ('normalized-xywh', 'px-xywh', 'px-ltrb'):
        raise ValueError('unsupported DOM format')
    if ((ratio and fmt != 'normalized-xywh') or
            doc.get('rectFormat', fmt.split('-')[1]) != fmt.split('-')[1] or
            doc.get('unit', 'ratio' if fmt == 'normalized-xywh' else 'px') !=
            ('ratio' if fmt == 'normalized-xywh' else 'px')):
        raise ValueError('contradictory DOM units or rectFormat')
    return fmt


def _shift_dom(doc, cs, override):
    from dom_adapter import validate_dom
    if not isinstance(doc, dict):
        raise ValueError('invalid DOM document')
    frozen = 'version' in doc
    if frozen:
        validate_dom(doc)
    fmt = _dom_format(doc, override)
    bounds, raw = cs['contentBounds'], cs['rawViewport']
    w, h = cs['contentViewport']
    vp = doc.get('viewport')
    if isinstance(vp, dict):
        vp = [vp.get('width'), vp.get('height')]
    if vp is not None:
        vp = geometry.viewport(vp)
    if doc.get('coordinateSpace') == 'app-content':
        # Some tree adapters observe the application window directly.
        if vp != [w, h] or fmt != 'normalized-xywh':
            raise ValueError('already-local DOM requires content viewport and normalized XYWH')
        for node in doc.get('nodes', []):
            x, y, r, b = geometry.ltrb(geometry.xywh(node['bounds']))
            if min(x, y) < 0 or max(r, b) > 1.00001:
                raise ValueError('DOM ratio bounds outside viewport')
        doc.update(viewport=vp, rectFormat='xywh', unit='ratio')
        return doc
    if vp is not None and vp != raw:
        raise ValueError('raw DOM viewport differs from screenshot')
    if doc.get('coordinateSpace', 'raw-screen') not in ('raw-screen', 'normalized', 'device-px'):
        raise ValueError('DOM must be mapped to raw screen before sync')
    normalized = fmt == 'normalized-xywh'
    layout = fmt.split('-')[1]

    def shift(node):
        if not isinstance(node, dict):
            raise ValueError('invalid DOM node')
        if 'bounds' in node:
            if (node.get('coordinateSpace', doc.get('coordinateSpace')) != doc.get('coordinateSpace')
                    or node.get('boundsUnit', node.get('unit', 'ratio' if normalized else 'px')) !=
                       ('ratio' if normalized else 'px')):
                raise ValueError('conflicting DOM node units or space')
            box = geometry.xywh(node['bounds'], node.get('rectFormat', layout), allow_empty=True)
            if 'rectFormat' in node:
                node['rectFormat'] = 'xywh'
            if 'coordinateSpace' in node:
                node['coordinateSpace'] = 'app-content'
            if normalized:
                x, y, rw, rh = box
                if min(x, y) < 0 or x + rw > 1.00001 or y + rh > 1.00001:
                    raise ValueError('DOM ratio bounds outside viewport')
                box = geometry.map_rect(box, [1, 1], [0, 0, *raw])
            moved = geometry.clip_to_content(box, bounds)
            if normalized:
                if not moved[2] or not moved[3]:
                    return False
                moved = [v / d for v, d in zip(moved, [w, h, w, h])]
            node['bounds'] = moved
        for name in ('rect', 'frame', 'box'):
            if isinstance(node.get(name), dict):
                _shift_box(node[name], bounds)
        if 'children' in node:
            node['children'] = [n for n in node['children'] if shift(n)]
        return True

    if isinstance(doc.get('root'), dict):
        if not shift(doc['root']):
            raise ValueError('DOM root outside content')
    if 'nodes' in doc:
        nodes = [n for n in doc['nodes'] if shift(n)]
        if not nodes and doc['nodes']:
            raise ValueError('all DOM nodes outside content')
        doc['nodes'] = nodes
        if 'nodeCount' in doc:
            doc['nodeCount'] = len(nodes)
        if 'roles' in doc:
            doc['roles'] = dict(Counter(n['role'] for n in nodes))
    doc.update(viewport=[w, h], unit='ratio' if normalized else 'px',
               coordinateSpace='app-content', rectFormat='xywh')
    if frozen:
        caps = doc['capabilities']
        if caps.get('text') and not any(n.get('text') for n in nodes):
            caps['text'] = False
        if caps.get('clickable') and not any(n.get('clickable') for n in nodes):
            caps['clickable'] = 'none-flagged'
        validate_dom(doc)
    return doc


def _crop(path, cs):
    with Image.open(path) as im:
        if im.format != 'PNG' or list(im.size) != cs['rawViewport']:
            raise ValueError(f'{path.name} must be a full-size raw PNG')
        out = io.BytesIO()
        im.crop(geometry.ltrb(cs['contentBounds'])).save(out, format='PNG')
        return out.getvalue()


def _artifacts(folder, state):
    if not isinstance(state, str) or not state or state in ('.', '..') or Path(state).name != state:
        raise ValueError('invalid state')
    for key, suffix in (('screenshot', '.png'), ('after', '#after.png'), ('dom', '.dom.json'),
                        ('afterDom', '#after.dom.json'), ('video', '.mp4')):
        yield key, folder / (state + suffix)
    d = folder.parent / 'interaction' / state
    if d.parent.is_symlink() or d.is_symlink():
        raise ValueError('invalid interaction directory')
    if d.is_dir():
        for path in sorted(d.iterdir()):
            if re.fullmatch(re.escape(folder.name) + r'-(?:before_[ab]|after_(?:[ab]|e\d+))\.png', path.name):
                yield 'interaction', path
        yield 'interactionVideo', d / (folder.name + '.mp4')


def _channel(receipt, key):
    channels = receipt.get('channels')
    if isinstance(channels, dict) and key in channels:
        yield channels[key]
    if key in receipt:
        yield receipt[key]


def _detail(receipt, key, path, digest, *, verify):
    if key.startswith('interaction'):
        hashes = receipt.setdefault('interactionDigests', {})
        if (verify or path.name in hashes) and hashes.get(path.name) != digest:
            raise ValueError(f'{path.name} interaction digest mismatch')
        hashes[path.name] = digest
        return
    records = list(_channel(receipt, key))
    if verify and not records:
        raise ValueError(f'missing channel: {key}')
    for record in records:
        if not isinstance(record, dict) or record.get('file', path.name) != path.name:
            raise ValueError(f'{key} file mismatch')
        previous = record.get('sha256')
        if ((verify or receipt.get('requestId') or len(str(previous)) == 64 or
             (previous is not None and receipt.get('captureSpace'))) and previous != digest):
            raise ValueError(f'{key} sha256 mismatch')


def _manifest_rows(doc, state):
    rows = doc if isinstance(doc, list) else (doc.get('states') or doc.get('items') or doc.get('rows') or [])
    return [r for r in rows if isinstance(r, dict) and
            (r.get('state') or r.get('fixtureId') or r.get('id')) == state]


def _refresh_interaction(row, folder, state, updates):
    """Keep action measurements in the same space as their derived images."""
    from live_capture_lib import tap_changed_pixels
    primary = folder / (state + '.png')
    for g in row.get('gestures', []):
        if g.get('type') != 'tap' or 'index' not in g:
            continue
        filename = f"{folder.name}-after_e{g['index']}.png"
        after = folder.parent / 'interaction' / state / filename
        if updates is None:
            if g.get('afterChangedPx') != tap_changed_pixels(primary, after):
                raise ValueError('manifest tap measurement mismatch')
            continue
        if after not in updates:
            raise ValueError(f'missing per-element evidence: {filename}')
        g['afterChangedPx'] = tap_changed_pixels(io.BytesIO(updates[primary]), io.BytesIO(updates[after]))
        # The physical action is immutable; preserve it explicitly as a raw device point.
        g.setdefault('coordinateSpace', 'raw-screen')
        g.setdefault('rectFormat', 'xywh')
        g.setdefault('unit', 'px')
    old = row.get('interactionEffect')
    if not old:
        return
    import eval_lib
    pixel = old.get('pixel') or {}
    limits = {k: pixel[key] for k, key in (('pixelMaeMin', 'maeMin'), ('pixelDiffRatioMin', 'diffRatioMin'))
              if key in pixel}
    with tempfile.TemporaryDirectory() as tmp:
        files = []
        for suffix in ('.png', '#after.png', '.dom.json', '#after.dom.json'):
            path = folder / (state + suffix)
            dest = path if updates is None else Path(tmp) / path.name
            if updates is not None and path in updates:
                dest.write_bytes(updates[path])
            files.append(dest)
        changed = eval_lib.interaction_receipt_data(row)
        effect = eval_lib.interaction_effect(*files, data_changed=changed, cfg={'interactionEffect': limits})
        if updates is None:
            if any(old.get(k) != v for k, v in effect.items()):
                raise ValueError('manifest interaction effect mismatch')
        else:
            effect['sourceBasis'] = old.get('basis')
            row['interactionEffect'] = effect


def _manifests(folder, state, manifest_path, cs, sha, updates=None):
    paths = {folder / 'capture-manifest.json',
             folder.parent / 'interaction' / ('capture-manifest-' + folder.name + '.json')}
    if manifest_path:
        paths.add(Path(manifest_path).resolve())
    changed = False
    w, h = cs['contentViewport']
    for path in paths:
        if not path.is_file():
            if manifest_path and path == Path(manifest_path).resolve():
                raise FileNotFoundError(f'missing manifest: {path}')
            continue
        doc = _load(path)
        rows = _manifest_rows(doc, state)
        if not rows and manifest_path and path == Path(manifest_path).resolve():
            raise ValueError(f'missing manifest state: {state}')
        for row in rows:
            fields = dict(width=w, height=h, viewport=f'{w}x{h}', captureSpace=cs)
            if 'size' in row:
                fields['size'] = fields['viewport']
            if 'pngSha256_16' in row:
                fields['pngSha256_16'] = sha[:16]
            if any(k in row for k in ('colors', 'std', 'nonBlank')):
                from live_capture_lib import img_stats, DEFAULTS
                png = folder / (state + '.png')
                stats = img_stats(png if updates is None else io.BytesIO(updates[png]),
                                  {**DEFAULTS, **row.get('blankLimits', {})})
                fields.update({k: stats[k] for k in ('std', 'colors', 'nonBlank') if k in row})
            if updates is None:
                if row.get('gestures') or row.get('interactionEffect'):
                    _refresh_interaction(row, folder, state, updates)
                if any(row.get(k) != v for k, v in fields.items()):
                    raise ValueError('manifest mismatch with capture')
                continue
            declared = row.get('captureSpace') or {}
            if declared.get('preCropped'):
                raise ValueError('manifest already cropped')
            if declared.get('mode') == 'app-content':
                spec = geometry.validate_space(declared)
                for key in ('rawViewport', 'contentBounds', 'statusBarPx'):
                    if spec[key] != cs[key]:
                        raise ValueError('manifest geometry mismatch')
            for name in ('subjectBox', 'afterSubjectBox'):
                if row.get(name):
                    _shift_box(row[name], cs['contentBounds'])
            for name in ('contentBand', 'afterContentBand'):
                if name in row:
                    row[name] = [0, h]
                    row[name + 'Provenance'] = 'app-content'
            if row.get('gestures') or row.get('interactionEffect'):
                _refresh_interaction(row, folder, state, updates)
            row.update(fields)
        if rows and updates is not None:
            updates[path] = _json(doc)
            changed = True
    return changed


def _process(folder, state, receipt, cs, *, updates=None, dom_format=None):
    verify = updates is None
    width, height = cs['contentViewport']
    seen = {}
    if (folder / '.raw').is_symlink() or (folder / '.raw' / state).is_symlink():
        raise ValueError('invalid raw archive directory')
    interactions = set()
    captures = receipt.get('captures', {})
    if not isinstance(captures, dict):
        raise ValueError('invalid capture digest map')
    if not verify and captures:
        receipt['rawCaptures'] = dict(captures)
    vspace = geometry.capture_space(cs['rawViewport'], cs['contentBounds'],
                                   pre_cropped=False, status_bar_px=cs['statusBarPx'])
    for key, path in _artifacts(folder, state):
        required = key == 'screenshot' or key in receipt or key in (receipt.get('channels') or [])
        if path.is_symlink():
            raise ValueError(f'symlink: {path}')
        if not path.is_file():
            if required:
                raise FileNotFoundError(f'missing {key}: {path}')
            continue
        digest = _sha256(path)
        if key in captures and captures[key] != digest:
            raise ValueError(f'{key} capture digest mismatch')
        _detail(receipt, key, path, digest, verify=verify)
        if key == 'afterDom' and not (folder / f'{state}#after.png').is_file():
            raise ValueError('afterDom requires after screenshot')
        if key.startswith('interaction'):
            interactions.add(path.name)
        if key in ('video', 'interactionVideo'):
            if verify or 'videoCaptureSpace' in receipt:
                declared = geometry.validate_space(receipt.get('videoCaptureSpace'))
                if any(declared[k] != v for k, v in vspace.items()):
                    raise ValueError('videoCaptureSpace does not describe raw recording')
            if probe_video(path)[0] != vspace['artifactViewport']:
                raise ValueError(f'{path.name} video viewport mismatch')
            receipt['videoCaptureSpace'] = vspace
        else:
            seen[path.name] = path
            dom = key in ('dom', 'afterDom')
            if dom:
                doc = _load(path)
                if not isinstance(doc, dict) or doc.get('stateId') not in (None, state + ('#after' if key == 'afterDom' else '')):
                    raise ValueError(f'DOM state mismatch: {path.name}')
            if verify:
                if dom:
                    if doc.get('viewport') != [width, height] or doc.get('coordinateSpace') != 'app-content':
                        raise ValueError(f'DOM viewport mismatch: {path.name}')
                    _dom_format(doc, None)
                else:
                    geometry.verify_png(path, cs)
            else:
                metadata = {'domFormat': _dom_format(doc, dom_format)} if dom else {}
                data = _json(_shift_dom(doc, cs, dom_format)) if dom else _crop(path, cs)
                original = folder / '.raw' / state / (digest + path.suffix)
                if original.is_symlink() or original.exists() and _sha256(original) != digest:
                    raise ValueError(f'invalid raw archive: {original}')
                if not original.exists():
                    updates[original] = path.read_bytes()
                receipt.setdefault('rawArtifacts', {})[path.name] = {
                    'file': str(original.relative_to(folder)), 'sha256': digest, **metadata}
                updates[path] = data
                digest = hashlib.sha256(data).hexdigest()
        if not verify:
            if key.startswith('interaction'):
                receipt['interactionDigests'][path.name] = digest
            else:
                if key in captures:
                    captures[key] = digest
                receipt.setdefault(key, {})
                for record in _channel(receipt, key):
                    record.update(file=path.name, sha256=digest)
    if verify:
        check_receipt_space(cs, receipt, {key: receipt[key]['sha256'] for key in
                            ('screenshot', 'after', 'dom', 'afterDom', 'video') if key in receipt})
        if interactions != set(receipt.get('interactionDigests', {})):
            raise ValueError('incomplete interaction captures')
        archive = receipt.get('rawArtifacts', {})
        if set(seen) != set(archive):
            raise ValueError('missing raw capture')
        raw_hashes = {key: archive[path.name]['sha256'] if path.name in archive else receipt[key]['sha256']
                      for key, path in _artifacts(folder, state) if key in receipt and not key.startswith('interaction')}
        if captures:
            original = receipt.get('rawCaptures')
            if (not isinstance(original, dict) or original.keys() != captures.keys()
                    or any(original[k] != raw_hashes.get(k, v) for k, v in captures.items())):
                raise ValueError('rawCaptures mismatch')
        raw_cs = receipt.get('rawCaptureSpace')
        nested = (receipt.get('evidence') or {}).get('rawCaptureSpace')
        if raw_cs is not None or nested is not None:
            source = geometry.validate_space(raw_cs)
            if (source['preCropped'] or source['rawViewport'] != cs['rawViewport']
                    or (source['mode'] == 'app-content' and any(source[k] != v for k, v in vspace.items()))):
                raise ValueError('raw capture geometry mismatch')
            check_receipt_space(source, {'captureSpace': nested}, raw_hashes)
        for name, metadata in archive.items():
            digest = metadata['sha256']
            path = folder / '.raw' / state / (digest + Path(name).suffix)
            if (not re.fullmatch('[a-f0-9]{64}', digest) or str(path.relative_to(folder)) != metadata['file']
                    or path.is_symlink() or _sha256(path) != digest):
                raise ValueError('raw artifact mismatch')
            derived = seen[name]
            if name.endswith('.png'):
                # A changed crop origin can leave every artifact size unchanged.
                with Image.open(path) as raw, Image.open(derived) as actual:
                    expected = raw.crop(geometry.ltrb(cs['contentBounds']))
                    if list(raw.size) != cs['rawViewport'] or expected.convert('RGBA').tobytes() != actual.convert('RGBA').tobytes():
                        raise ValueError(f'{name} differs from declared crop')
            else:
                if _shift_dom(_load(path), cs, metadata.get('domFormat')) != _load(derived):
                    raise ValueError(f'{name} differs from declared projection')


def sync_state(end_dir, state, content_bounds=None, status_bar_px=None, nav_bar_px=0,
               manifest_path=None, *, dom_format=None):
    folder = Path(end_dir).resolve()
    png = next(_artifacts(folder, state))[1]
    raw = geometry.verify_png(png)
    path = folder / f'{state}.capture.json'
    receipt = _load(path) if path.is_file() else {}
    evidence = receipt.get('evidence') or {}
    existing = receipt.get('captureSpace') or evidence.get('captureSpace') or {}
    if existing:
        if isinstance(existing.get('rawViewport'), dict) or existing.get('rectFormat') == 'ltrb':
            existing = geometry.normalize_window(existing)
        if existing.get('preCropped') is True:
            raise ValueError('already marked preCropped=true; refusing double crop')
        if 'rawViewport' in existing or existing.get('mode') == 'app-content':
            existing = geometry.validate_space(existing)
            if existing['rawViewport'] != raw:
                raise ValueError('raw viewport mismatch')
    top = status_bar_px if status_bar_px is not None else existing.get('statusBarPx', 0)
    if type(nav_bar_px) is not int or nav_bar_px < 0:
        raise ValueError('invalid nav_bar_px')
    if existing.get('mode') == 'app-content':
        if content_bounds is not None and list(content_bounds) != existing['contentBounds']:
            raise ValueError('contentBounds mismatch with receipt')
        if top != existing['statusBarPx']:
            raise ValueError('statusBarPx mismatch with receipt')
        content_bounds = existing['contentBounds']
    if content_bounds is None:
        content_bounds = [0, top, raw[0], raw[1] - top - nav_bar_px]
    cs = geometry.capture_space(raw, content_bounds, pre_cropped=True, status_bar_px=top)
    if cs['contentBounds'][1] + cs['contentViewport'][1] > raw[1] - nav_bar_px:
        raise ValueError('contentBounds includes navigation bar')
    if isinstance(receipt.get('viewport'), dict):
        vp = receipt['viewport']
        if geometry.viewport([vp.get('width'), vp.get('height')]) != cs['contentViewport']:
            raise ValueError('receipt content viewport mismatch')
    elif receipt.get('viewport') not in (None, raw, f'{raw[0]}x{raw[1]}'):
        raise ValueError('receipt raw viewport mismatch')
    if receipt.get('status', 'OBSERVED') != 'OBSERVED':
        raise ValueError('cannot sync failed capture')
    if receipt.get('state', state) != state:
        raise ValueError('state mismatch')
    if 'rawArtifacts' in receipt:
        raise ValueError('raw archive already present')
    if 'rawViewport' in existing or evidence.get('captureSpace') is not None:
        check_receipt_space(existing, receipt, {k: _sha256(p) for k, p in _artifacts(folder, state)
                                               if p.is_file() and not k.startswith('interaction')})
        receipt['rawCaptureSpace'] = existing
    updates = {}
    _process(folder, state, receipt, cs, updates=updates, dom_format=dom_format)
    digest = receipt['screenshot']['sha256']
    manifest_updated = _manifests(folder, state, manifest_path, cs, digest, updates)
    w, h = cs['contentViewport']
    if 'captureSpace' in evidence:
        evidence['rawCaptureSpace'] = evidence['captureSpace']
        evidence['captureSpace'] = cs
    receipt.update(viewport=f'{w}x{h}', captureSpace=cs)
    updates[path] = _json(receipt)
    _publish(updates)
    return {'state': state, 'captureSpace': cs, 'screenshotSha256': digest,
            'afterSha256': receipt.get('after', {}).get('sha256'),
            'domSha256': receipt.get('dom', {}).get('sha256'), 'manifestUpdated': manifest_updated}


def verify_state(end_dir, state, manifest_path=None):
    folder = Path(end_dir).resolve()
    try:
        receipt = _load(folder / f'{state}.capture.json')
        cs = geometry.validate_space(receipt.get('captureSpace'))
        w, h = cs['contentViewport']
        if (receipt.get('status', 'OBSERVED') != 'OBSERVED' or not cs['preCropped'] or receipt.get('viewport') != f'{w}x{h}' or
                receipt.get('state', state) != state):
            raise ValueError('captureSpace, viewport or state mismatch')
        _process(folder, state, receipt, cs)
        _manifests(folder, state, manifest_path, cs, receipt['screenshot']['sha256'])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        return {'ok': False, 'errors': [str(exc)]}
    return {'ok': True, 'errors': [], 'captureSpace': cs}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Sync or verify all App Content capture channels.')
    ap.add_argument('--end-dir', required=True, help='Directory containing <state>.png/.dom.json/.capture.json')
    ap.add_argument('--state', required=True, help='State identifier')
    ap.add_argument('--content-bounds', help='x,y,w,h crop rectangle in raw viewport pixels')
    ap.add_argument('--status-bar-px', type=int, default=None, help='Top status bar height in pixels')
    ap.add_argument('--nav-bar-px', type=int, default=0, help='Bottom navigation bar height in pixels')
    ap.add_argument('--manifest', default=None, help='Optional manifest.json path to update/verify')
    ap.add_argument('--dom-format', choices=['normalized-xywh', 'px-xywh', 'px-ltrb'])
    ap.add_argument('--verify-only', action='store_true', help='Verify existing app-content artifacts without modifying files')
    args = ap.parse_args(argv)

    if args.verify_only:
        res = verify_state(args.end_dir, args.state, args.manifest)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res['ok'] else 2

    bounds = None
    if args.content_bounds:
        parts = [int(p.strip()) for p in args.content_bounds.split(',')]
        if len(parts) != 4:
            ap.error('--content-bounds must have 4 comma-separated integers: x,y,w,h')
        bounds = parts
    res = sync_state(
        args.end_dir,
        args.state,
        content_bounds=bounds,
        status_bar_px=args.status_bar_px,
        nav_bar_px=args.nav_bar_px,
        manifest_path=args.manifest, dom_format=args.dom_format,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
