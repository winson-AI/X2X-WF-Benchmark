"""File measurements and receipt consistency shared by capture, sync and import."""
import hashlib
import json
import math
import os
import shutil
import subprocess

import geometry_contract as geo


def load_evidence(raw):
    """Reject ambiguous object fields and non-finite values in measurement JSON."""
    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError('duplicate evidence key')
        return result

    def finite(token):
        number = float(token)
        if not math.isfinite(number):
            raise ValueError('nonfinite evidence number')
        return number

    return json.loads(raw, object_pairs_hook=unique, parse_float=finite, parse_constant=finite)


def _find_bin(name):
    found = shutil.which(name)
    if found:
        return found
    for d in ('/opt/homebrew/bin', '/usr/local/bin'):
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def digest(path):
    sha = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            sha.update(chunk)
    return sha.hexdigest()


def probe_video(path):
    try:
        probe = subprocess.run([_find_bin('ffprobe') or 'ffprobe', '-v', 'error',
            '-select_streams', 'v:0', '-show_entries', 'stream=width,height,duration:format=format_name',
            '-of', 'json', str(path)], check=True, capture_output=True, timeout=30)
        video = json.loads(probe.stdout)
        stream = video['streams'][0]
        duration = float(stream['duration'])
        if 'mp4' not in video['format']['format_name'].split(',') or not 0 < duration < math.inf:
            raise ValueError('invalid MP4')
        return geo.viewport([stream['width'], stream['height']]), duration
    except (OSError, subprocess.SubprocessError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f'{path.name}: unable to verify MP4 geometry and duration') from exc


def _milliseconds(seconds):
    # Convert the media time base before rounding. 2.007 * 1000 otherwise exceeds 2007.
    from fractions import Fraction
    return float(Fraction(str(seconds)) * 1000)


def verify_presentations(path, duration, samples, space):
    """Replay only requested displayed frames. The original video always stays in its native space."""
    from io import BytesIO
    from PIL import Image
    from handoff_rules import presentation_indices

    try:
        probe = subprocess.run([_find_bin("ffprobe") or "ffprobe", "-v", "error", "-select_streams", "v:0",
                                "-show_entries", "frame=best_effort_timestamp_time", "-of", "json", str(path)],
                               timeout=60, check=True, capture_output=True)
        pts = [_milliseconds(f["best_effort_timestamp_time"]) for f in json.loads(probe.stdout)["frames"]]
        indices = presentation_indices(pts, _milliseconds(duration), [sample["atMs"] for sample in samples])
        seen = {}
        for index, sample in zip(indices, samples):
            if index not in seen:
                decode = subprocess.run([_find_bin("ffmpeg") or "ffmpeg", "-v", "error", "-i", str(path),
                                        "-vf", f"select=eq(n\\,{index})", "-frames:v", "1",
                                        "-vcodec", "png", "-f", "image2pipe", "pipe:1"],
                                        timeout=60, check=True, capture_output=True)
                with Image.open(BytesIO(decode.stdout)) as frame:
                    image = frame.convert("RGBA")
                if space and space["mode"] == "app-content" and not space["preCropped"]:
                    image = image.crop(geo.ltrb(space["contentBounds"]))
                seen[index] = hashlib.sha256(image.tobytes()).hexdigest()
            if seen[index] != sample["rgbaSha256"]:
                raise ValueError("displayed frame differs from capture")
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{path.name}: cannot verify displayed frame ({exc})") from exc


def check_receipt_space(space, receipt, hashes):
    expected = geo.validate_space(space) if space else None
    for cs in (expected, receipt.get('captureSpace'), (receipt.get('evidence') or {}).get('captureSpace')):
        if cs is None:
            continue
        # Canonical handoffs require XYWH. Only the native receipt may need conversion.
        values = geo.normalize_window(cs) if isinstance(cs, dict) and (
            isinstance(cs.get('rawViewport'), dict) or cs.get('rectFormat') == 'ltrb'
            or 'mode' not in cs) else geo.validate_space(cs)
        if not expected or any(values[k] != expected[k] for k in (
                'mode', 'preCropped', 'rawViewport', 'contentBounds', 'statusBarPx')):
            raise ValueError('capture receipt space mismatch')
        for channel, sha in values.get('captures', {}).items():
            if channel in hashes and sha != hashes[channel]:
                raise ValueError(f'{channel} capture digest mismatch')
