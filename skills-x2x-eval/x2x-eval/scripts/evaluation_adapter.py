#!/usr/bin/env python3
"""Offline diagnostic adapter. Discover capabilities or evaluate one immutable handoff."""
import argparse
from contextlib import redirect_stdout
import importlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

import capture_evidence
import handoff_contract
import handoff_evidence
import metric_contract
import metric_plan


def _local_lpips():
    """A missing AlexNet checkpoint would trigger a download during model initialization."""
    if not all(importlib.util.find_spec(name) for name in ('torch', 'torchvision', 'lpips')):
        return False
    try:
        from torch.hub import get_dir
        from torchvision.models import AlexNet_Weights
        import lpips
        weights = Path(get_dir()) / 'checkpoints' / Path(AlexNet_Weights.DEFAULT.url).name
        return weights.is_file() and callable(lpips.LPIPS)
    except Exception:
        # Broken optional native extensions should not disable DOM or checkpoint measurements.
        return False


def describe():
    """Keep the capability probe local and usable even before dependencies are installed."""
    root = Path(__file__).resolve().parent
    files = {p.name: capture_evidence.digest(p) for p in root.glob('*.py') if p.is_file()}
    deps = {}
    for module in ('numpy', 'PIL.Image', 'scipy.ndimage'):
        try:
            importlib.import_module(module)
            deps[module] = True
        except (ImportError, OSError, RuntimeError, ValueError):
            deps[module] = False
    ready = all(deps.values())
    deps['lpips'] = ready and _local_lpips()
    for binary in ('ffprobe', 'ffmpeg'):
        deps[binary] = bool(capture_evidence._find_bin(binary))
    video = deps['ffprobe'] and deps['ffmpeg']
    channels = ['screenshot', 'after', 'dom', 'afterDom', 'captureReceipt']
    if video:
        channels.extend(('video', 'videoAnchors'))
    metrics, unavailable = [], {}
    for name, spec in metric_contract.METRICS.items():
        if spec['evidence'] in ('ocr', 'functional'):
            continue
        if not ready:
            unavailable[name] = 'EVALUATION_DEPENDENCY_MISSING'
        elif spec['evidence'] == 'video' and not video:
            unavailable[name] = 'VIDEO_TOOLS_MISSING'
        elif name == 'lpips' and not deps['lpips']:
            unavailable[name] = 'LOCAL_LPIPS_UNAVAILABLE'
        else:
            metrics.append(name)
    return dict(protocol=handoff_contract.PROTOCOL, diagnosticOnly=True, ready=ready, pageChecks=ready,
                artifactSha256=handoff_evidence.binding_digest(files), dependencies=deps,
                metricContractSha256=metric_plan.contract_digest(), metricSelectors=metric_plan.SELECTORS,
                videoPresentations=ready and video,
                channels=channels if ready else [], metrics=sorted(metrics), unavailable=unavailable)


def evaluate(args, capabilities):
    if not capabilities['ready']:
        raise ValueError('evaluation dependencies missing')
    import metric_reconcile
    path = Path(args.handoff)
    doc = capture_evidence.load_evidence(path.read_bytes())
    if not isinstance(doc, dict) or 'metricPlan' not in doc:
        raise ValueError('evaluation requires a handoff metric plan')
    base = Path(args.base_dir) if args.base_dir else path.resolve().parent
    dest = Path(args.out)
    if dest.exists() or dest.is_symlink():
        raise ValueError('refusing to overwrite an evaluation result')
    config = handoff_contract.to_eval_config(doc, args.output_root, base)
    with tempfile.TemporaryDirectory(prefix='x2x-eval-') as tmp:
        config_path = Path(tmp) / 'config.json'
        config_path.write_text(json.dumps(config, allow_nan=False), encoding='utf-8')
        result = metric_reconcile.compute(config_path, unavailable=capabilities['unavailable'])
    data = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + '\n'
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open('x', encoding='utf-8') as stream:
        stream.write(data)
    return dict(diagnosticOnly=True, coverage=result['coverage'], resultSha256=result['resultSha256'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--describe', action='store_true')
    mode.add_argument('--handoff')
    parser.add_argument('--base-dir')
    parser.add_argument('--output-root')
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    if args.handoff and (not args.output_root or not args.out):
        parser.error('--handoff requires --output-root and --out')
    try:
        # Measurement modules can log details. Reserve stdout for the machine result.
        with redirect_stdout(sys.stderr):
            capabilities = describe()
            response = capabilities if args.describe else evaluate(args, capabilities)
    except (OSError, KeyError, TypeError, ValueError, ImportError) as exc:
        print(json.dumps(dict(error=str(exc)), ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(response, ensure_ascii=False, allow_nan=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
