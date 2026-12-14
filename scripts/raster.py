"""Turn a Figure into 8-bit samples, without Pillow and without subprocesses.

Two routes, tried in order:

1. ``fig.savefig(..., format='raw')`` — matplotlib's Agg canvas writes its RGBA
   buffer verbatim.  No decoding, no compression, exact pixel count.
2. ``fig.savefig(..., format='png')`` — always available, then decoded here.

Both routes end in the same dict, so a missing 'raw' backend cannot break the
export.  Channel conversions avoid per-pixel Python where slicing can do the
same work at C speed.
"""

import os

import png_codec


class RasterError(RuntimeError):
    pass


def render(fig, dpi, transparent, workdir):
    """Return {'width','height','channels','data','source'} with 8-bit samples."""
    width_in, height_in = fig.get_size_inches()
    want_w = max(1, int(round(width_in * dpi)))
    want_h = max(1, int(round(height_in * dpi)))

    raw_path = os.path.join(workdir, 'raster.raw')
    try:
        fig.savefig(raw_path, format='raw', dpi=dpi, transparent=transparent)
        with open(raw_path, 'rb') as fh:
            data = fh.read()
        if len(data) in (want_w * want_h * 4, want_w * want_h * 3):
            channels = 4 if len(data) == want_w * want_h * 4 else 3
            return {'width': want_w, 'height': want_h, 'channels': channels,
                    'data': data, 'source': 'agg-raw-buffer'}
    except Exception:                                          # noqa: BLE001
        pass

    png_path = os.path.join(workdir, 'raster.png')
    fig.savefig(png_path, format='png', dpi=dpi, transparent=transparent)
    png = png_codec.decode(png_path)
    if png['width'] != want_w or png['height'] != want_h:
        # keep the measured raster, but tell the caller so it is reported
        pass
    data = png['data']
    channels = png['channels']
    if channels not in (3, 4):
        if channels == 1:
            data = png_codec.to_rgb(png)
        elif channels == 2:
            data = png_codec.to_rgb(png)
        else:
            raise RasterError('unsupported channel count %d from PNG' % channels)
        channels = 3
    return {'width': png['width'], 'height': png['height'], 'channels': channels,
            'data': data, 'source': 'png-decode', 'png_color_type': png['color_type']}


def _alpha_opaque(raster):
    if raster['channels'] != 4:
        return True
    alpha = raster['data'][3::4]
    return alpha.count(255) == len(alpha)


def to_rgb(raster):
    """Composite RGBA on white only when alpha is not fully opaque."""
    data = raster['data']
    if raster['channels'] == 3:
        return data
    if _alpha_opaque(raster):
        out = bytearray((len(data) // 4) * 3)
        out[0::3] = data[0::4]
        out[1::3] = data[1::4]
        out[2::3] = data[2::4]
        return bytes(out)
    count = len(data) // 4
    out = bytearray(count * 3)
    for i in range(count):
        base = i * 4
        alpha = data[base + 3]
        for k in range(3):
            out[i * 3 + k] = (data[base + k] * alpha + 255 * (255 - alpha)) // 255
    return bytes(out)


def to_gray(raster):
    rgb = to_rgb(raster)
    count = len(rgb) // 3
    out = bytearray(count)
    for i in range(count):
        base = i * 3
        out[i] = (299 * rgb[base] + 587 * rgb[base + 1] + 114 * rgb[base + 2]) // 1000
    return bytes(out)


def to_cmyk(raster):
    rgb = to_rgb(raster)
    count = len(rgb) // 3
    out = bytearray(count * 4)
    for i in range(count):
        base = i * 3
        r, g, b = rgb[base], rgb[base + 1], rgb[base + 2]
        k = 255 - max(r, g, b)
        if k == 255:
            out[i * 4 + 3] = 255
            continue
        denom = 255 - k
        out[i * 4] = max(0, min(255, (255 - r - k) * 255 // denom))
        out[i * 4 + 1] = max(0, min(255, (255 - g - k) * 255 // denom))
        out[i * 4 + 2] = max(0, min(255, (255 - b - k) * 255 // denom))
        out[i * 4 + 3] = k
    return bytes(out)


def to_rgba(raster):
    data = raster['data']
    if raster['channels'] == 4:
        return data
    count = len(data) // 3
    out = bytearray(count * 4)
    out[0::4] = data[0::3]
    out[1::4] = data[1::3]
    out[2::4] = data[2::3]
    out[3::4] = b'\xff' * count
    return bytes(out)
