"""Respect paired capture receipts before auxiliary screenshot comparisons."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys


def _receipt(path, payload):
    receipt = path.with_suffix(".capture.json")
    channel = "screenshot"
    if not receipt.exists() and path.stem.endswith("#after"):
        receipt = path.with_name(path.stem[:-6] + ".capture.json")
        channel = "after"
    if not receipt.exists():
        return None
    data = json.loads(receipt.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("stable", True) is not True or
            data.get("ok", True) is not True or str(data.get("status")).upper() in ("FAIL", "FAILED", "BLOCKED")):
        raise ValueError("invalid or failed capture receipt")
    evidence = data.get("evidence")
    records = (data, evidence, data.get("channels"))
    digests, declared = [], []
    for row in records:
        if not isinstance(row, dict):
            continue
        record = row.get(channel)
        if isinstance(record, dict) and "sha256" in record:
            digests.append(record["sha256"])
        if "captureSpace" in row:
            declared.append(row["captureSpace"])
    space = None
    if declared:
        # Resolve relative to the installed roles. No dependency on another package.
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "x2x-migration-orchestrator/scripts"))
        try:
            from geometry_contract import normalize_window
        finally:
            sys.path.pop(0)
        for spec in declared:
            current = normalize_window(spec)
            if current.get("stable", True) is not True:
                raise ValueError("unstable capture geometry")
            if space and any(current[k] != space[k] for k in (
                    "mode", "rawViewport", "contentBounds", "statusBarPx", "preCropped")):
                raise ValueError("conflicting capture geometry")
            if channel in current.get("captures", {}):
                digests.append(current["captures"][channel])
            space = space or current
    if digests:
        digest = hashlib.sha256(payload).hexdigest()
        if any(v != digest for v in digests):
            raise ValueError("capture digest mismatch")
    return space


def _load(path, decode):
    from PIL import Image

    payload = path.read_bytes()
    space = _receipt(path, payload)
    with Image.open(BytesIO(payload)) as raw:
        if space and (raw.getexif().get(274, 1) != 1 or getattr(raw, "n_frames", 1) != 1):
            raise ValueError("capture requires one orientation-corrected frame")
        image = decode(raw)
    if space:
        if list(image.size) != space["artifactViewport"]:
            raise ValueError("screenshot and captureSpace dimensions differ")
        if not space["preCropped"]:
            x, y, w, h = space["contentBounds"]
            image = image.crop((x, y, x + w, y + h))
    return image, space


def paired(source, target, decode):
    a, sa = _load(source, decode)
    b, sb = _load(target, decode)
    if (sa or {}).get("mode") != (sb or {}).get("mode"):
        raise ValueError("incompatible capture spaces")
    return a, b, dict(source=sa, target=sb) if sa else None
