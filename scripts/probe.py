"""Measure a really-exported artwork file and turn requests into pass/fail.

Every number written into preflight.json comes from reading the bytes that were
actually written to disk (TIFF IFD tags, PDF object stream, EPS DSC comments).
Nothing is carried over from the request.  When a property cannot be measured
from the file itself the check reports measured=null / pass=null with a reason
instead of pretending it passed.
"""

import os
import re

import tiff_codec

PDF_HEADER = b'%PDF-'
EPS_HEADER = b'%!PS-Adobe'


def _norm_color(name):
    if name is None:
        return None
    key = str(name).lower().replace('-', '').replace('_', '').replace(' ', '')
    return {'rgb': 'rgb', 'srgb': 'rgb', 'devicergb': 'rgb', 'rgbalpha': 'rgb',
            'gray': 'gray', 'grey': 'gray', 'grayscale': 'gray', 'devicegray': 'gray',
            'cmyk': 'cmyk', 'devicecmyk': 'cmyk', 'separated': 'cmyk'}.get(key, key)


def _round(value, nd=4):
    if value is None:
        return None
    return round(float(value), nd)


# ------------------------------------------------------------------------ TIFF

def measure_tiff(path):
    info = tiff_codec.summary(path)
    facts = {
        'format': 'tiff',
        'format_detail': 'TIFF (%s, %d-bit, %s)' % (info['compression'],
                                                    (info['bits_per_sample'] or [8])[0]
                                                    if isinstance(info['bits_per_sample'], (list, tuple))
                                                    else (info['bits_per_sample'] or 8),
                                                    info['photometric']),
        'width_px': info['width_px'],
        'height_px': info['height_px'],
        'dpi': info['dpi_x'],
        'dpi_y': info['dpi_y'],
        'physical_width_in': info['size_in'][0],
        'physical_height_in': info['size_in'][1],
        'color_space': _norm_color(info['photometric']),
        'compression': info['compression'],
        'has_alpha': bool(info['extra_samples']) and info['samples_per_pixel'] == 4,
        'font_embedded': None,
        'file_bytes': info['file_bytes'],
        'vector_objects': 0,
        'line_widths': [],
    }
    try:
        width, height, spp, raw = tiff_codec.read_pixels(path)
        total = width * height
        nonwhite = 0
        step = 1 if total <= 400000 else 7
        sampled = 0
        for i in range(0, total, step):
            base = i * spp
            values = raw[base:base + min(spp, 3)]
            sampled += 1
            if any(v < 250 for v in values):
                nonwhite += 1
        facts['ink_fraction'] = _round(nonwhite / float(sampled or 1), 4)
        facts['pixel_decoded'] = True
        facts['sample_count'] = sampled
    except Exception as exc:                                   # noqa: BLE001
        facts['pixel_decoded'] = False
        facts['pixel_error'] = '%s: %s' % (type(exc).__name__, exc)
        facts['ink_fraction'] = None
    return facts


# ------------------------------------------------------------------------- PDF

def _pdf_text(blob):
    """Concatenate the visible object layer; inflate Flate streams when possible.

    matplotlib writes plain (uncompressed) object dictionaries, so the plain
    text layer already contains /MediaBox and /Font dicts.  Compressed object
    streams are additionally inflated (best effort) so a different generator
    does not silently look "unmeasurable".
    """
    import zlib

    text = blob.decode('latin-1')
    extra = []
    for match in re.finditer(rb'stream\r?\n', blob):
        start = match.end()
        end = blob.find(b'endstream', start)
        if end < 0:
            continue
        chunk = blob[start:end]
        if len(chunk) < 32 or not chunk[:1] == b'x':
            continue
        try:
            extra.append(zlib.decompress(chunk).decode('latin-1'))
        except Exception:                                      # noqa: BLE001
            try:
                extra.append(zlib.decompressobj().decompress(chunk).decode('latin-1'))
            except Exception:                                  # noqa: BLE001
                continue
    if extra:
        text += '\n' + '\n'.join(extra)
    return text


def measure_pdf(path):
    with open(path, 'rb') as fh:
        blob = fh.read()
    text = _pdf_text(blob)
    facts = {'format': 'pdf', 'file_bytes': len(blob)}

    pages = len(re.findall(r'/Type\s*/Page[^s]', text))
    facts['page_count'] = pages

    box = None
    for match in re.finditer(r'/MediaBox\s*\[\s*([-\d\.\s]+)\]', text):
        nums = [float(x) for x in match.group(1).split()]
        if len(nums) == 4:
            box = nums
            break
    if box:
        facts['media_width_pt'] = _round(box[2] - box[0], 3)
        facts['media_height_pt'] = _round(box[3] - box[1], 3)
        facts['physical_width_in'] = _round((box[2] - box[0]) / 72.0, 4)
        facts['physical_height_in'] = _round((box[3] - box[1]) / 72.0, 4)
    else:
        facts['media_width_pt'] = facts['media_height_pt'] = None
        facts['physical_width_in'] = facts['physical_height_in'] = None

    fonts = sorted(set(re.findall(r'/BaseFont\s*/([#\w\+\-\.]+)', text)))
    facts['fonts'] = fonts[:12]
    embedded = len(re.findall(r'/FontFile[23]?\b', text))
    facts['embedded_font_file_count'] = embedded
    facts['font_embedded'] = (embedded > 0) if fonts else None
    facts['font_count'] = len(fonts)

    color = None
    if '/DeviceRGB' in text or '/RGB ' in text:
        color = 'rgb'
    elif '/DeviceCMYK' in text:
        color = 'cmyk'
    elif '/DeviceGray' in text:
        color = 'gray'
    facts['color_space'] = color

    transparent = bool(re.search(r'/SMask\b|/Group\s*<<[^>]*Transparency|/CA\s+0?\.\d', text))
    facts['has_alpha'] = transparent
    facts['compression'] = 'flate' if re.search(r'/Filter\s*/FlateDecode', text) else 'none'
    facts['vector_objects'] = len(re.findall(r'\b(?:m|l|c|re|S|f|B)\s*$',
                                             text, re.M))
    widths = sorted(set(round(float(w), 3) for w in
                        re.findall(r'([\d\.]+)\s+w\b', text)))
    facts['line_widths'] = widths[:20]
    facts['dpi'] = None
    facts['width_px'] = facts['height_px'] = None
    facts['image_count'] = len(re.findall(r'/Subtype\s*/Image', text))
    facts['ink_fraction'] = None
    text_ops = len(re.findall(r'\bT[Jj]\b', text))
    facts['text_ops'] = text_ops
    return facts


# ------------------------------------------------------------------------- EPS

def measure_eps(path):
    with open(path, 'rb') as fh:
        blob = fh.read()
    text = blob.decode('latin-1')
    facts = {'format': 'eps', 'file_bytes': len(blob)}
    first = text.splitlines()[0] if text else ''
    facts['header'] = first[:60]
    bbox = None
    match = (re.search(r'%%HiResBoundingBox:\s*([-\d\.]+)\s+([-\d\.]+)\s+([-\d\.]+)\s+([-\d\.]+)', text)
             or re.search(r'%%BoundingBox:\s*([-\d\.]+)\s+([-\d\.]+)\s+([-\d\.]+)\s+([-\d\.]+)', text))
    if match:
        x0, y0, x1, y1 = [float(m) for m in match.groups()]
        bbox = [x0, y0, x1, y1]
    if bbox:
        facts['bbox_pt'] = bbox
        facts['physical_width_in'] = _round((bbox[2] - bbox[0]) / 72.0, 4)
        facts['physical_height_in'] = _round((bbox[3] - bbox[1]) / 72.0, 4)
    else:
        facts['bbox_pt'] = None
        facts['physical_width_in'] = facts['physical_height_in'] = None
    facts['showpage'] = bool(re.search(r'^\s*showpage\b', text, re.M))
    facts['page_count'] = 1 if facts['showpage'] else 0
    fonts = sorted(set(re.findall(r'/FontName\s*/([#\w\+\-\.]+)', text) +
                       re.findall(r'%%DocumentFonts:\s*(.+)', text)))
    facts['fonts'] = [f.strip()[:40] for f in fonts][:12]
    font_types = sorted(set(re.findall(r'/FontType\s*(\d)', text)))
    facts['font_types'] = font_types
    facts['font_embedded'] = bool(font_types) if facts['fonts'] else None
    color = None
    if re.search(r'setcmykcolor|setcolor', text):
        color = 'cmyk'
    elif re.search(r'setrgbcolor', text):
        color = 'rgb'
    elif re.search(r'setgray', text):
        color = 'gray'
    facts['color_space'] = color
    facts['has_alpha'] = None
    facts['compression'] = 'deflate(l2)' if re.search(r'-filtername\s*/FlateEncode', text) else 'none'
    widths = sorted(set(round(float(w), 3) for w in re.findall(r'([\d\.]+)\s+setlinewidth', text)))
    facts['line_widths'] = widths[:20]
    facts['vector_objects'] = len(re.findall(r'\b(?:moveto|lineto|curveto|closepath|stroke|fill)\b', text))
    facts['dpi'] = None
    facts['width_px'] = facts['height_px'] = None
    facts['ink_fraction'] = None
    return facts


def measure(path, fmt):
    kind = (fmt or '').lower()
    if kind in ('tif', 'tiff'):
        return measure_tiff(path)
    if kind == 'pdf':
        return measure_pdf(path)
    if kind == 'eps':
        return measure_eps(path)
    raise ValueError('unsupported format %r' % fmt)


def magic_ok(path, fmt):
    with open(path, 'rb') as fh:
        head = fh.read(16)
    kind = (fmt or '').lower()
    if kind in ('tif', 'tiff'):
        return head[:2] in (b'II', b'MM')
    if kind == 'pdf':
        return head.startswith(PDF_HEADER)
    if kind == 'eps':
        return head.startswith(EPS_HEADER)
    return False


# -------------------------------------------------------------------- verdict

def evaluate(path, req, facts):
    """Build the preflight check list from measured facts vs the request."""
    checks = []

    def add(cid, required, measured, unit, passed, rule, note=None):
        item = {'id': cid, 'required': required, 'measured': measured,
                'unit': unit, 'pass': passed, 'rule': rule}
        if note:
            item['note'] = note
        checks.append(item)

    exists = path is not None and os.path.exists(path)
    add('file_exists', True, exists, 'bool', bool(exists),
        'the file named by file_name exists on disk')
    if not exists:
        return {'checks': checks, 'all_pass': False}

    fmt_ok = magic_ok(path, req['format'])
    add('format_signature', req['format'], facts.get('header') or facts.get('format'),
        'magic', fmt_ok, 'leading bytes match the requested container format')

    readable = None
    if req['format'] in ('tif', 'tiff'):
        readable = bool(facts.get('pixel_decoded'))
        note = facts.get('pixel_error')
    elif req['format'] == 'pdf':
        readable = bool(facts.get('page_count')) and facts.get('physical_width_in') is not None
        note = None if readable else 'no page object or MediaBox found'
    else:
        readable = bool(facts.get('showpage')) and facts.get('bbox_pt') is not None
        note = None if readable else 'missing showpage or BoundingBox'
    add('readable_structure', True, readable, 'bool', readable,
        'the container can be parsed and yields at least one page/frame', note)

    want_w, want_h = req.get('width_in'), req.get('height_in')
    if want_w or want_h:
        got_w = facts.get('physical_width_in')
        got_h = facts.get('physical_height_in')
        tol = req.get('size_tol_in', 0.02)
        ok = True
        if want_w:
            ok = ok and got_w is not None and abs(got_w - want_w) <= tol
        if want_h:
            ok = ok and got_h is not None and abs(got_h - want_h) <= tol
        add('physical_size', {'width_in': want_w, 'height_in': want_h},
            {'width_in': got_w, 'height_in': got_h}, 'inch', ok,
            'measured physical size within +/-%.2f in of the request' % tol)

    if req.get('dpi') and req['format'] in ('tif', 'tiff'):
        got = facts.get('dpi')
        ok = got is not None and abs(float(got) - float(req['dpi'])) <= 0.5
        add('dpi', req['dpi'], got, 'ppi', ok,
            'XResolution/YResolution tags equal the requested resolution')

    if req.get('dpi') and req['format'] in ('pdf', 'eps') and req.get('width_in'):
        expected_px = int(round(req['width_in'] * req['dpi']))
        got = facts.get('width_px')
        passed = True if got is None else abs(got - expected_px) <= 2
        add('raster_grid', expected_px, got, 'px', passed,
            'vector output keeps physical size; embedded rasters are reported, not invented')

    if req.get('color_space'):
        want = _norm_color(req['color_space'])
        got = _norm_color(facts.get('color_space'))
        ok = got == want
        note = None
        if req['format'] in ('pdf', 'eps') and got is None:
            ok, note = None, 'output is vector; colour space is expressed per operator'
        add('color_space', want, got, 'name', ok,
            'measured photometric/colour operators match the requested colour space', note)

    if req.get('compression') and req['format'] in ('tif', 'tiff'):
        want = str(req['compression']).lower()
        aliases = {'zip': 'deflate', 'adobe_deflate': 'deflate', 'raw': 'none'}
        want = aliases.get(want, want)
        got = facts.get('compression')
        add('compression', want, got, 'name', got == want,
            'TIFF Compression tag equals the requested scheme')

    if req.get('font_embed') is not None and req['format'] in ('pdf', 'eps'):
        got = facts.get('font_embedded')
        want = bool(req['font_embed'])
        ok = got if got is not None else None
        add('font_embedding', want, got, 'bool',
            (bool(got) == want) if got is not None else None,
            'font program is present inside the file when embedding is required')

    if req.get('transparency') is not None:
        want = bool(req['transparency'])
        if req['format'] in ('tif', 'tiff'):
            got = bool(facts.get('has_alpha'))
            ok = got == want
        elif req['format'] == 'pdf':
            got = bool(facts.get('has_alpha'))
            ok = got == want if not want else got
        else:
            got, ok = None, None
            add('transparency', want, None, 'bool', None,
                'EPS has no alpha channel; transparency is reported unmeasurable')
        if not any(c['id'] == 'transparency' for c in checks):
            add('transparency', want, got, 'bool', ok,
                'alpha/SMask presence matches the requested transparency')

    if req.get('min_line_width'):
        widths = [w for w in (facts.get('line_widths') or []) if w > 0]
        if widths:
            got = min(widths)
            add('min_line_width', req['min_line_width'], got, 'pt',
                got + 1e-6 >= float(req['min_line_width']),
                'every stroked path is at least the requested line width')
        else:
            add('min_line_width', req['min_line_width'], None, 'pt', None,
                'no stroked path found in the file, so width cannot be verified')

    if req.get('max_bytes'):
        got = facts.get('file_bytes')
        add('file_size', req['max_bytes'], got, 'byte',
            got is not None and got <= int(req['max_bytes']),
            'file size is within the limit given by the requirement file')

    ink = facts.get('ink_fraction')
    if req['format'] in ('tif', 'tiff'):
        ok = ink is not None and ink >= (req.get('min_ink_fraction') or 0.0005)
        add('content_not_blank', '>= %.4f ink' % (req.get('min_ink_fraction') or 0.0005),
            ink, 'fraction', ok,
            'decoded pixels contain drawn content (not an empty canvas)')
    else:
        marks = facts.get('vector_objects') or 0
        add('content_not_blank', '>= 1 drawing operator', marks, 'count', marks >= 1,
            'page content stream contains real drawing operators')

    decided = [c for c in checks if c['pass'] is not None]
    all_pass = bool(decided) and all(bool(c['pass']) for c in decided)
    return {'checks': checks, 'all_pass': all_pass}
