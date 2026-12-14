"""PNG decoding for the raster path (standard library only).

The case figure scripts return matplotlib Figure objects.  matplotlib can
always write a PNG through its Agg backend without Pillow, while it can only
write TIFF when Pillow happens to be installed.  So the raster path is:
  Figure -> PNG (matplotlib, always available) -> RGB(A) pixels -> TIFF
and this module is the "PNG -> pixels" step.

Only 8-bit, non-interlaced PNG is accepted, which is exactly what matplotlib
emits.  Any other variant raises PngError so the caller can degrade honestly
instead of writing a guessed image.

decode(path) -> dict with keys:
  width, height, channels, color_type, data (bytes, 8-bit), has_alpha, phys
decode_bytes(blob) -> same, for in-memory use by tests.
"""

import struct
import zlib


class PngError(ValueError):
    """Raised when a PNG cannot be decoded by this minimal decoder."""


_SIG = b'\x89PNG\r\n\x1a\n'
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_CT_NAMES = {0: 'gray', 2: 'rgb', 3: 'palette', 4: 'gray_alpha', 6: 'rgba'}


def _paeth(a, b, c):
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter(raw, width, height, channels):
    stride = width * channels
    out = bytearray(height * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        if pos >= len(raw):
            raise PngError('truncated scanline data at row %d' % y)
        ftype = raw[pos]
        pos += 1
        line = bytearray(raw[pos:pos + stride])
        if len(line) != stride:
            raise PngError('truncated scanline data at row %d' % y)
        pos += stride
        if ftype == 0:
            pass
        elif ftype == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                c = prev[i - channels] if i >= channels else 0
                line[i] = (line[i] + _paeth(a, prev[i], c)) & 0xFF
        else:
            raise PngError('unsupported scanline filter %d' % ftype)
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return bytes(out)


def _expand_palette(data, plte, width, height):
    if not plte:
        raise PngError('palette PNG without PLTE chunk')
    rgb = bytearray(width * height * 3)
    for i, idx in enumerate(data):
        base = idx * 3
        if base + 2 >= len(plte):
            raise PngError('palette index %d outside PLTE' % idx)
        rgb[i * 3:i * 3 + 3] = plte[base:base + 3]
    return bytes(rgb)


def decode_bytes(blob):
    if blob[:8] != _SIG:
        raise PngError('not a PNG stream')
    pos = 8
    idat = []
    width = height = bit_depth = color_type = None
    interlace = 0
    plte = None
    phys = None
    ndata = len(blob)
    while pos + 8 <= ndata:
        (length,) = struct.unpack('>I', blob[pos:pos + 4])
        ctype = blob[pos + 4:pos + 8]
        body = blob[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b'IHDR':
            if len(body) < 13:
                raise PngError('bad IHDR')
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack('>IIBBBBB', body[:13])
        elif ctype == b'IDAT':
            idat.append(body)
        elif ctype == b'PLTE':
            plte = body
        elif ctype == b'pHYs':
            if len(body) >= 9:
                phys = struct.unpack('>IIB', body[:9])
        elif ctype == b'IEND':
            break
    if width is None or color_type is None:
        raise PngError('missing IHDR')
    if bit_depth != 8:
        raise PngError('only 8-bit PNG supported, got %d' % bit_depth)
    if interlace != 0:
        raise PngError('interlaced PNG not supported')
    if color_type not in _CHANNELS:
        raise PngError('unsupported PNG color type %d' % color_type)
    if not idat:
        raise PngError('missing IDAT')
    try:
        raw = zlib.decompress(b''.join(idat))
    except zlib.error as exc:
        raise PngError('IDAT zlib error: %s' % exc)
    channels = _CHANNELS[color_type]
    data = _unfilter(raw, width, height, channels)
    if color_type == 3:
        data = _expand_palette(data, plte, width, height)
        channels = 3
    return {
        'width': width,
        'height': height,
        'channels': channels,
        'color_type': color_type,
        'color_name': _CT_NAMES[color_type],
        'data': data,
        'has_alpha': color_type in (4, 6),
        'phys': phys,
    }


def decode(path):
    with open(path, 'rb') as fh:
        return decode_bytes(fh.read())


def to_rgb(png):
    """Drop alpha (composite on white) -> 3-channel bytes."""
    ch = png['channels']
    data = png['data']
    if ch == 3:
        return data
    if ch == 1:
        out = bytearray(len(data) * 3)
        out[0::3] = data
        out[1::3] = data
        out[2::3] = data
        return bytes(out)
    if ch == 4:
        out = bytearray(png['width'] * png['height'] * 3)
        for i in range(png['width'] * png['height']):
            a = data[i * 4 + 3]
            for k in range(3):
                v = data[i * 4 + k]
                out[i * 3 + k] = (v * a + 255 * (255 - a)) // 255
        return bytes(out)
    if ch == 2:
        out = bytearray(png['width'] * png['height'] * 3)
        for i in range(png['width'] * png['height']):
            g = data[i * 2]
            out[i * 3] = g
            out[i * 3 + 1] = g
            out[i * 3 + 2] = g
        return bytes(out)
    raise PngError('unsupported channel count %d' % ch)


def to_gray(png):
    rgb = to_rgb(png)
    n = png['width'] * png['height']
    out = bytearray(n)
    for i in range(n):
        r = rgb[i * 3]
        g = rgb[i * 3 + 1]
        b = rgb[i * 3 + 2]
        out[i] = (299 * r + 587 * g + 114 * b) // 1000
    return bytes(out)


def to_cmyk(png):
    """Naive but exact-inverse RGB -> CMYK (no black generation surprises)."""
    rgb = to_rgb(png)
    n = png['width'] * png['height']
    out = bytearray(n * 4)
    for i in range(n):
        r = rgb[i * 3]
        g = rgb[i * 3 + 1]
        b = rgb[i * 3 + 2]
        k = 255 - max(r, g, b)
        if k == 255:
            out[i * 4:i * 4 + 4] = b'\x00\x00\x00\xff'
            continue
        denom = 255 - k
        c = (255 - r - k) * 255 // denom
        m = (255 - g - k) * 255 // denom
        y = (255 - b - k) * 255 // denom
        out[i * 4:i * 4 + 4] = bytes((max(0, min(255, c)), max(0, min(255, m)),
                                      max(0, min(255, y)), k))
    return bytes(out)
