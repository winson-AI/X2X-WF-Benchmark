"""Validate still images before hashing, regardless of the capture transport."""
from io import BytesIO
import struct
import warnings
import zlib

from migration_geometry import viewport_size
from governance import require


PNG = b"\x89PNG\r\n\x1a\n"


def _scanlines(w, h, bits, interlace):
    """A filter byte precedes each nonempty row, including each Adam7 pass."""
    passes = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
              (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)) if interlace else ((0, 0, 1, 1),)
    for x, y, dx, dy in passes:
        width, height = len(range(x, w, dx)), len(range(y, h, dy))
        if width and height:
            yield 1 + (width * bits + 7) // 8, height


def _png_size(data):
    """Require a complete compressed stream even when a decoder can recover partial pixels."""
    offset, size, palette, started, ended = 8, None, False, False, False
    stream = zlib.decompressobj()
    count = 0
    while offset + 12 <= len(data):
        length, tag = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + length
        require(end + 4 <= len(data) and
                zlib.crc32(data[offset + 4:end]) == struct.unpack_from(">I", data, end)[0],
                "invalid visual frame checksum for screenshot")
        payload = data[offset + 8:end]
        offset = end + 4
        if size is None:
            require(tag == b"IHDR" and length == 13, "invalid screenshot header")
            w, h, depth, color, compress, filtering, interlace = struct.unpack(">IIBBBBB", payload)
            require(w and h and not compress and not filtering and interlace in (0, 1),
                    "invalid PNG screenshot header")
            depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
            require(depth in depths.get(color, ()), "invalid screenshot color type")
            bits = depth * {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
            passes = list(_scanlines(w, h, bits, interlace))
            size = sum(stride * rows for stride, rows in passes)
            require(size <= 256 * 1024 * 1024, "screenshot too large for the decoder")
            strides = (stride for stride, rows in passes for _ in range(rows))
            next_filter = 0
        elif tag == b"PLTE":
            require(not palette and not started and color not in (0, 4)
                    and 0 < length <= (3 << depth if color == 3 else 768) and length % 3 == 0,
                    "invalid screenshot palette")
            palette = True
        elif tag == b"IDAT":
            require(not ended and (color != 3 or palette), "invalid screenshot data")
            started = True
            while payload:
                block = stream.decompress(payload, min(65536, size - count + 1))
                require(count + len(block) <= size and not stream.unused_data,
                        "invalid visual frame in screenshot")
                while next_filter < count + len(block):
                    require(block[next_filter - count] < 5, "invalid visual frame in screenshot")
                    next_filter += next(strides)
                count += len(block)
                payload = stream.unconsumed_tail
        elif tag == b"IEND":
            require(length == 0 and offset == len(data) and count == size and stream.eof,
                    "incomplete screenshot")
            return (w, h), depth, interlace
        else:
            require(tag[0] & 32 and tag != b"acTL", "unsupported screenshot chunk")
            ended = started
    raise ValueError("missing screenshot data")


def _decode(data, *, rgba=False):
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError("JPEG, interlaced PNG and pixel checks require Pillow") from exc
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as image:
                require(getattr(image, "n_frames", 1) == 1 and image.getexif().get(274, 1) == 1,
                        "expected a single upright screenshot")
                image.load()
                return image.convert("RGBA") if rgba else image.size
    except (OSError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning,
            struct.error, zlib.error) as exc:
        raise ValueError("invalid visual frame in screenshot") from exc


def image_format(data, viewport=None, *, require_pixels=False):
    if data.startswith(PNG):
        kind = "png"
        try:
            size, depth, interlace = _png_size(data)
        except zlib.error as exc:
            raise ValueError("invalid visual frame in screenshot") from exc
        # Pillow can discard low bits before an RGBA comparison.
        require(not require_pixels or depth <= 8, "unsupported PNG bit depth for exact RGBA comparison")
        if require_pixels or interlace:
            require(_decode(data) == size, "inconsistent screenshot dimensions")
    elif data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
        kind, size = "jpg", _decode(data)
    else:
        raise ValueError("invalid browser screenshot")
    if viewport is not None:
        require(size == tuple(viewport_size(viewport)), "screenshot dimensions differ")
    return kind


def pixels(data):
    """Decode a previously validated frame only while its pair is being compared."""
    return _decode(data, rgba=True)
