"""Normalise a case requirement file into the canonical request dict.

Case requirement files are written by the organiser, so key spelling, nesting
and units vary between cases ("file_name" vs "fileName" vs "output.file_name",
"width" in mm vs "width_in").  This module flattens whatever JSON arrives and
maps it onto the canonical keys documented in SKILL.md.  Unknown keys are
carried through untouched in `raw` and listed in `unused_keys` so the agent can
mention them instead of silently dropping requirements.
"""

import json
import os
import re


def _key(name):
    return re.sub(r'[^a-z0-9]', '', str(name).lower())


def _flatten(node, prefix='', out=None):
    if out is None:
        out = {}
    if isinstance(node, dict):
        if 'value' in node and prefix:
            out[_key(prefix)] = node['value']
        for k, v in node.items():
            _flatten(v, (prefix + '.' + str(k)) if prefix else str(k), out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _flatten(v, '%s[%d]' % (prefix, i), out)
    else:
        out[_key(prefix.rsplit('.', 1)[-1] if prefix else '')] = node
        out.setdefault(_key(prefix), node)
    return out


_LENGTH_UNITS = {
    'in': 1.0, 'inch': 1.0, 'inches': 1.0, '"': 1.0,
    'mm': 1 / 25.4, 'millimetre': 1 / 25.4, 'millimeter': 1 / 25.4,
    'cm': 1 / 2.54, 'centimetre': 1 / 2.54, 'centimeter': 1 / 2.54,
    'pt': 1 / 72.0, 'point': 1 / 72.0, 'points': 1 / 72.0,
    'px': None, 'pixel': None, 'pixels': None,
}


def _to_inches(value, unit=None, dpi=None):
    """Convert a length to inches.  'px' needs dpi, otherwise returns None."""
    if value is None:
        return None
    if isinstance(value, dict):
        unit = unit or value.get('unit') or value.get('units')
        value = value.get('value', value.get('val'))
    if isinstance(value, str):
        match = re.match(r'\s*([-\d\.]+)\s*([a-zA-Z"]*)', value)
        if not match:
            return None
        value = float(match.group(1))
        if not unit and match.group(2):
            unit = match.group(2)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    factor = _LENGTH_UNITS.get(str(unit or 'in').lower().strip('.'), None)
    if factor is None:
        if dpi:
            return round(number / float(dpi), 4)
        return None
    return round(number * factor, 4)


_ALIASES = {
    'file_name': ['filename', 'file_name', 'outputfilename', 'targetfilename',
                  'outputfile', 'exportfilename', 'nameoffile'],
    'format': ['format', 'fileformat', 'filetype', 'targetformat', 'outputformat',
               'exportformat', 'type'],
    'width_in': ['widthin', 'widthinch', 'widthinches', 'physicalwidth', 'width',
                 'figwidth', 'figurewidth', 'panelwidth'],
    'height_in': ['heightin', 'heightinch', 'heightinches', 'physicalheight', 'height',
                  'figheight', 'figureheight', 'panelheight'],
    'dpi': ['dpi', 'resolution', 'ppi', 'pixelsperinch', 'outputdpi'],
    'color_space': ['colorspace', 'colourspace', 'colormode', 'colourmode', 'colorspace',
                    'mode', 'colorspacemode'],
    'compression': ['compression', 'compressiontype', 'compress', 'compressionalgorithm'],
    'font_family': ['fontfamily', 'font', 'fontname', 'fontface', 'typeface'],
    'font_embed': ['fontembed', 'embedfonts', 'embedfont', 'fontembedding', 'embedallfonts'],
    'transparency': ['transparency', 'transparent', 'alpha', 'alphaChannel'],
    'min_line_width': ['minlinewidth', 'linewidthmin', 'minimumlinewidth', 'linewidth',
                       'minstrokewidth'],
    'max_bytes': ['maxfilesize', 'maxbytes', 'maxsize', 'filesizelimit',
                  'maxfilesizebytes', 'size'],
    'max_kb': ['maxfilesizekb', 'maxkb'],
    'min_ink_fraction': ['mininkfraction', 'minink', 'mincoverage'],
}


def _lookup(flat, names):
    for name in names:
        key = _key(name)
        if key in flat and flat[key] is not None:
            return flat[key], name
    return None, None


def _truthy(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ('true', 'yes', 'y', '1', 'required', 'on', '是', '需要'):
            return True
        if low in ('false', 'no', 'n', '0', 'off', 'none', 'not required', '否', '不需要'):
            return False
    return None


def normalize(raw):
    flat = _flatten(raw if isinstance(raw, dict) else {})
    req = {'raw': raw, 'used_keys': [], 'unused_keys': []}

    def take(canon, names):
        value, found = _lookup(flat, names)
        if found is not None:
            req['used_keys'].append(found)
        req[canon] = value
        return value

    take('file_name', _ALIASES['file_name'])
    take('format', _ALIASES['format'])
    take('dpi', _ALIASES['dpi'])
    take('color_space', _ALIASES['color_space'])
    take('compression', _ALIASES['compression'])
    take('font_family', _ALIASES['font_family'])
    take('font_embed', _ALIASES['font_embed'])
    take('transparency', _ALIASES['transparency'])
    take('min_line_width', _ALIASES['min_line_width'])
    take('max_bytes', _ALIASES['max_bytes'])
    max_kb = take('max_kb', _ALIASES['max_kb'])
    take('min_ink_fraction', _ALIASES['min_ink_fraction'])

    width_raw, wfound = _lookup(flat, _ALIASES['width_in'])
    height_raw, hfound = _lookup(flat, _ALIASES['height_in'])
    if wfound:
        req['used_keys'].append(wfound)
    if hfound:
        req['used_keys'].append(hfound)

    dpi = None
    if req.get('dpi') is not None:
        try:
            dpi = int(float(str(req['dpi']).lower().replace('dpi', '').strip()))
        except (TypeError, ValueError):
            dpi = None
    req['dpi'] = dpi

    def own_unit(raw, axis):
        if isinstance(raw, dict):
            found = raw.get('unit') or raw.get('units')
            if found:
                return found
        for candidate in (axis + 'unit', axis + 'units', axis + 'inch', axis + 'lengthunit'):
            if _key(candidate) in flat:
                return flat[_key(candidate)]
        return None

    shared_unit = None
    for candidate in ('sizeunit', 'lengthunit'):
        if _key(candidate) in flat:
            shared_unit = flat[_key(candidate)]
            break
    req['width_in'] = _to_inches(width_raw, own_unit(width_raw, 'width') or shared_unit, dpi)
    req['height_in'] = _to_inches(height_raw, own_unit(height_raw, 'height') or shared_unit, dpi)

    fmt = req.get('format')
    if isinstance(fmt, dict):
        fmt = fmt.get('value') or fmt.get('ext')
    if fmt:
        fmt = str(fmt).lower().lstrip('.').strip()
        fmt = {'tif': 'tiff', 'tiff': 'tiff', 'pdf': 'pdf', 'eps': 'eps',
               'postscript': 'eps', 'ps': 'eps'}.get(fmt, fmt)
    if not fmt and req.get('file_name'):
        ext = os.path.splitext(str(req['file_name']))[1].lower().lstrip('.')
        fmt = {'tif': 'tiff', 'tiff': 'tiff', 'pdf': 'pdf', 'eps': 'eps'}.get(ext)
    req['format'] = fmt

    if req.get('max_bytes') is None and max_kb:
        try:
            req['max_bytes'] = int(float(str(max_kb).replace('kb', '').strip()) * 1024)
        except (TypeError, ValueError):
            req['max_bytes'] = None

    for key in ('font_embed', 'transparency'):
        if req.get(key) is not None:
            parsed = _truthy(req[key])
            req[key] = parsed
    if req.get('max_bytes') is not None:
        try:
            req['max_bytes'] = int(float(str(req['max_bytes']).replace('mb', 'e6')
                                          .replace('kb', 'e3')))
        except (TypeError, ValueError):
            req['max_bytes'] = None

    req.setdefault('size_tol_in', 0.02)
    req['compression'] = (str(req['compression']).lower().strip()
                          if req.get('compression') else None)
    used = set(_key(k) for k in req['used_keys'])
    req['unused_keys'] = sorted(k for k in flat
                                if _key(k) not in used and k not in
                                ('filename', 'width', 'height', 'format', 'dpi'))
    return req


def load(path):
    with open(path, 'r', encoding='utf-8-sig') as fh:
        raw = json.load(fh)
    return normalize(raw)
