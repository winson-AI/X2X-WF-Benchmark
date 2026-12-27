#!/usr/bin/env python3
"""清单内位图资源的冻结工具。

Never infer resource URLs."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlparse
from urllib.request import urlopen
import warnings

MAX_BYTES = 20 * 1024 * 1024


def fetch_image(url):
    with urlopen(url, timeout=30) as response:
        body = response.read(MAX_BYTES + 1)
        return body, response.geturl()


def image_metadata(body):
    from PIL import Image
    if not body or len(body) > MAX_BYTES:
        raise ValueError('IMAGE_SIZE_LIMIT')
    with warnings.catch_warnings():
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(body)) as img:
            width, height = img.size
            mime = Image.MIME.get(img.format)
            if not mime or width <= 0 or height <= 0:
                raise ValueError('INVALID_IMAGE')
            img.verify()
    return {'mimeType': mime, 'width': width, 'height': height,
            'sha256': hashlib.sha256(body).hexdigest(), 'byteLength': len(body)}


def valid_url(value):
    if not isinstance(value, str) or any(c.isspace() for c in value):
        return False
    parsed = urlparse(value)
    return parsed.scheme in {'http', 'https'} and bool(parsed.hostname) and not parsed.username and not parsed.password


def freeze(manifest, output, fetcher=fetch_image, reuse=None):
    if not manifest.get('sourceRevision') or not isinstance(manifest.get('assets'), list) or not manifest['assets']:
        raise ValueError('Nonempty source revision and asset inventory required')
    ids = [a.get('assetId') for a in manifest['assets']]
    if any(not isinstance(i, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', i) for i in ids) or len(ids) != len(set(ids)):
        raise ValueError('Asset IDs must be unique safe identifiers')
    # Fail dependency readiness before creating a partially populated output.
    from PIL import Image  # noqa: F401
    input_hash = hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    cached = {}
    if reuse is not None:
        reuse = Path(reuse).resolve()
        previous = json.loads((reuse / 'resource-manifest.json').read_text())
        if previous.get('inputSha256') != input_hash:
            raise ValueError('Resource inventory changed; frozen collection cannot be reused')
        for asset in previous['assets']:
            if asset.get('status') != 'FROZEN':
                continue
            file = (reuse / asset['frozenFile']).resolve()
            if not file.is_relative_to(reuse):
                raise ValueError('Frozen resource path escaped collection')
            body = file.read_bytes()
            actual = image_metadata(body)
            if any(actual[k] != asset.get(k) for k in actual):
                raise ValueError('Frozen resource changed')
            cached[asset['assetId']] = (body, asset['finalUrl'])
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    (output / 'bytes').mkdir()
    def unresolved(original):
        return {**original, 'frozenFile': None, 'sha256': None, 'mimeType': None,
                'width': None, 'height': None, 'byteLength': None, 'finalUrl': None,
                'status': 'UNRESOLVED', 'reason': 'NOT_COLLECTED', 'fetchError': None,
                'reused': False}
    result = {**manifest, 'assets': [unresolved(a) for a in manifest['assets']],
              'status': 'INCOMPLETE', 'missingAssetIds': [], 'pendingAssetIds': list(ids),
              'inputSha256': input_hash,
              'evidenceKind': 'SOURCE_RESOURCE_BYTES_NOT_TARGET_RENDERING'}
    def save():
        temporary = output / 'resource-manifest.json.tmp'
        temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        temporary.replace(output / 'resource-manifest.json')
    save()
    for index, original in enumerate(manifest['assets']):
        asset = unresolved(original)
        try:
            if not valid_url(asset.get('sourceUrl')):
                raise ValueError('EXACT_SOURCE_URL_REQUIRED')
            try:
                body, final_url = cached[asset['assetId']] if asset['assetId'] in cached else fetcher(asset['sourceUrl'])
                asset['reused'] = asset['assetId'] in cached
            except Exception as error:
                code = getattr(error, 'code', None)
                asset['fetchError'] = {'type': type(error).__name__,
                                       'httpStatus': code if isinstance(code, int) else None}
                raise ValueError('FETCH_FAILED') from None
            if not valid_url(final_url):
                raise ValueError('INVALID_FINAL_URL')
            metadata = image_metadata(body)
            suffix = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp',
                      'image/gif': '.gif', 'image/bmp': '.bmp', 'image/tiff': '.tiff'}.get(metadata['mimeType'], '.image')
            relative = 'bytes/' + asset['assetId'] + suffix
            (output / relative).write_bytes(body)
            asset.update(metadata, frozenFile=relative, finalUrl=final_url, status='FROZEN', reason=None)
        except Exception as error:
            # Exceptions from HTTP can contain signed URLs. Persist only a safe category.
            known = {'EXACT_SOURCE_URL_REQUIRED', 'INVALID_FINAL_URL', 'IMAGE_SIZE_LIMIT', 'INVALID_IMAGE', 'FETCH_FAILED'}
            reason = str(error) if str(error) in known else 'INVALID_OR_UNSUPPORTED_IMAGE'
            asset.update(status='UNRESOLVED', reason=reason)
            result['missingAssetIds'].append(asset['assetId'])
        result['assets'][index] = asset
        result['pendingAssetIds'].remove(asset['assetId'])
        result['status'] = 'FROZEN' if not result['pendingAssetIds'] and not result['missingAssetIds'] else 'INCOMPLETE'
        # A restart never overwrites this collection; preserve partial evidence.
        save()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--reuse', type=Path, help='Validate and reuse a previous collection for the exact input inventory')
    args = parser.parse_args()
    try:
        result = freeze(json.loads(args.manifest.read_text()), args.output, reuse=args.reuse)
        print(json.dumps({'status': result['status'], 'frozen': len(result['assets']) - len(result['missingAssetIds']),
                          'missingAssetIds': result['missingAssetIds'], 'output': str(args.output)}, ensure_ascii=False))
        return 0 if result['status'] == 'FROZEN' else 2
    except (OSError, ValueError, ImportError):
        print('Resource collection could not start: check input, fresh output path and Pillow dependency', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
