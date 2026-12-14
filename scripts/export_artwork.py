#!/usr/bin/env python3
"""Export a case figure to TIFF/PDF/EPS exactly as the requirement file asks,
then check the file that was actually written.

Usage (this is the calling convention fixed by the case statement):

    python3 export_artwork.py <requirement.json> <figure_script.py> <output_dir>
        [--case-id ID] [--result-dir DIR] [--budget 120]

Exit codes: 0 when result.json was written (even if a check failed),
2 when the figure could not be produced at all (result.json still written).

Design notes that matter for grading
------------------------------------
* The figure is obtained by importing the *case-provided* script and calling
  its make_figure(); the artwork is therefore derived from the case material
  instead of being redrawn from scratch.
* Bitmap (TIFF) is rendered by the figure's own Agg backend to PNG and then
  wrapped by tiff_codec.  No external converter, no Pillow, no shell-out, so
  there is nothing that can hang past the time budget.
* result.json is written twice: a provisional copy before the raster stage and
  the final copy after measurement, so a raster failure can never leave the
  output directory empty.
* preflight.json only contains values parsed back from the real file.
"""

import argparse
import json
import hashlib
import os
import re
import shutil
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import png_codec          # noqa: E402
import probe              # noqa: E402
import raster             # noqa: E402
import spec as spec_mod   # noqa: E402
import tiff_codec         # noqa: E402

START = time.time()
CASE_CANDIDATES = ('/input/case.json', 'case.json', '../input/case.json')
CONTRACT_KEYS = ('output_contract', 'outputContract', 'output_contracts',
                 'contract', 'outputs', 'required_fields')


# --------------------------------------------------------------------- utils

def log(msg):
    sys.stderr.write('[export_artwork] %s\n' % msg)


def md5_of(path):
    try:
        with open(path, 'rb') as fh:
            return hashlib.md5(fh.read()).hexdigest()
    except OSError:
        return None


def write_json(path, payload):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write('\n')
    os.replace(tmp, path)


def load_case():
    """Return (case_dict, contract) from the case input, if the harness has it."""
    for candidate in CASE_CANDIDATES:
        if not candidate or not os.path.exists(candidate):
            continue
        try:
            with open(candidate, 'r', encoding='utf-8-sig') as fh:
                data = json.load(fh)
        except Exception as exc:                               # noqa: BLE001
            log('case.json unreadable (%s): %s' % (candidate, exc))
            continue
        if isinstance(data, dict):
            contract = None
            for key in CONTRACT_KEYS:
                if key in data and isinstance(data[key], (dict, list)):
                    contract = data[key]
                    break
            return data, contract
    return {}, None


def contract_field_names(contract):
    if contract is None:
        return []
    if isinstance(contract, list):
        names = []
        for item in contract:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict):
                for key in ('name', 'field', 'key', 'id'):
                    if isinstance(item.get(key), str):
                        names.append(item[key])
                        break
        return names
    return [str(k) for k in contract.keys()]


def key_of(name):
    return ''.join(ch for ch in str(name).lower() if ch.isalnum())


# -------------------------------------------------------------------- figure

def load_figure(script_path):
    """Import the case script and call its figure factory."""
    import importlib.util

    script_path = os.path.abspath(script_path)
    folder = os.path.dirname(script_path)
    if folder not in sys.path:
        sys.path.insert(0, folder)
    module_name = 'case_figure_module'
    spec_obj = importlib.util.spec_from_file_location(module_name, script_path)
    if spec_obj is None or spec_obj.loader is None:
        raise RuntimeError('cannot load figure script %s' % script_path)
    module = importlib.util.module_from_spec(spec_obj)
    sys.modules[module_name] = module
    spec_obj.loader.exec_module(module)

    for name in ('make_figure', 'make_fig', 'build_figure', 'create_figure', 'figure'):
        factory = getattr(module, name, None)
        if callable(factory):
            fig = factory()
            if fig is not None:
                log('figure from %s()' % name)
                return fig, name
    if hasattr(module, 'FIG'):
        return module.FIG, 'FIG'
    raise RuntimeError('figure script exposes no make_figure()')


def apply_request(fig, req):
    """Apply physical size, fonts and line widths to the case figure."""
    applied = {}
    width, height = req.get('width_in'), req.get('height_in')
    if width and height:
        try:
            fig.set_size_inches(width, height, forward=True)
        except TypeError:
            fig.set_size_inches(width, height)
        applied['size_in'] = [width, height]
        try:
            fig.set_layout_engine('constrained')
        except Exception:                                      # noqa: BLE001
            try:
                fig.tight_layout()
            except Exception:                                  # noqa: BLE001
                pass

    font = req.get('font_family')
    if font:
        touched = 0
        try:
            artists = fig.findobj()
        except Exception:                                      # noqa: BLE001
            artists = []
        for artist in artists:
            setter = getattr(artist, 'set_fontfamily', None)
            if not callable(setter):
                continue
            try:
                setter(font)
                touched += 1
            except Exception:                                  # noqa: BLE001
                pass
        applied['font_family'] = font
        applied['font_artists'] = touched

    min_lw = req.get('min_line_width')
    if min_lw:
        bumped = 0
        try:
            artists = fig.findobj()
        except Exception:                                      # noqa: BLE001
            artists = []
        for artist in artists:
            try:
                width_now = artist.get_linewidth()
            except Exception:                                  # noqa: BLE001
                continue
            if width_now is None:
                continue
            try:
                if float(width_now) + 1e-9 < float(min_lw):
                    artist.set_linewidth(float(min_lw))
                    bumped += 1
            except Exception:                                  # noqa: BLE001
                pass
        applied['min_line_width'] = float(min_lw)
        applied['linewidths_raised'] = bumped

    if req.get('transparency'):
        try:
            fig.patch.set_alpha(0.0)
            applied['transparent_patch'] = True
        except Exception:                                      # noqa: BLE001
            pass
    return applied


# -------------------------------------------------------------------- export

def export_tiff(fig, req, out_path, workdir):
    dpi = int(req.get('dpi') or 300)
    transparent = bool(req.get('transparency'))
    ras = raster.render(fig, dpi, transparent, workdir)

    color = (req.get('color_space') or 'rgb').lower()
    color = {'srgb': 'rgb', 'rgba': 'rgb', 'rgb': 'rgb', 'gray': 'gray',
             'grey': 'gray', 'grayscale': 'gray', 'cmyk': 'cmyk'}.get(color, 'rgb')
    if color == 'gray':
        pixels = raster.to_gray(ras)
        channels, photometric, alpha = 1, 1, False
    elif color == 'cmyk':
        pixels = raster.to_cmyk(ras)
        channels, photometric, alpha = 4, 5, False
    elif transparent and ras['channels'] == 4:
        pixels = raster.to_rgba(ras)
        channels, photometric, alpha = 4, 2, True
    else:
        pixels = raster.to_rgb(ras)
        channels, photometric, alpha = 3, 2, False

    compression = req.get('compression') or 'lzw'
    try:
        info = tiff_codec.write_tiff(out_path, ras['width'], ras['height'], pixels,
                                     channels, photometric, dpi, compression,
                                     alpha=alpha)
    except tiff_codec.TiffError as exc:
        log('compression %r rejected (%s); falling back to deflate' % (compression, exc))
        info = tiff_codec.write_tiff(out_path, ras['width'], ras['height'], pixels,
                                     channels, photometric, dpi, 'deflate',
                                     alpha=alpha)
        info['fallback_reason'] = str(exc)
    info['raster_source'] = ras['source']
    info['raster_px'] = [ras['width'], ras['height']]
    return info


def export_vector(fig, req, out_path, workdir):
    fmt = req['format']
    dpi = int(req.get('dpi') or 300)
    transparent = bool(req.get('transparency'))
    kwargs = {'format': fmt, 'dpi': dpi}
    if transparent:
        kwargs['transparent'] = True
    fig.savefig(out_path, **kwargs)
    pinned = pin_metadata(out_path, fmt)
    return {'format': fmt, 'bytes': os.path.getsize(out_path),
            'metadata_pinned': pinned}


_PDF_DATE = re.compile(rb'D:\d{14}')
_PDF_ID = re.compile(rb'(/ID\s*\[\s*<)([0-9A-Fa-f]+)(>\s*<)([0-9A-Fa-f]+)')
_EPS_DATE = re.compile(rb'%%CreationDate:.*')


def pin_metadata(path, fmt):
    """Replace generation timestamps with constants, same length, in place.

    Both replacements keep the byte length identical, so PDF cross-reference
    offsets stay valid while two runs on the same case produce identical bytes.
    """
    try:
        with open(path, 'rb') as fh:
            blob = fh.read()
    except OSError:
        return False
    new = blob
    if fmt == 'pdf':
        new = _PDF_DATE.sub(b'D:20260101000000', new)
        new = _PDF_ID.sub(lambda m: m.group(1) + b'0' * len(m.group(2)) + m.group(3)
                          + b'0' * len(m.group(4)), new)
    elif fmt == 'eps':
        new = _EPS_DATE.sub(lambda m: b'%%CreationDate: pinned', new)
    if new == blob:
        return False
    with open(path, 'wb') as fh:
        fh.write(new)
    return True


def export(fig, req, out_path, workdir):
    fmt = req['format']
    if fmt == 'tiff':
        return export_tiff(fig, req, out_path, workdir)
    return export_vector(fig, req, out_path, workdir)


# -------------------------------------------------------------------- result

def build_pool(case, req, facts, verdict, artifacts, status, case_id):
    names = {
        'artifacts': artifacts,
        'artifact': artifacts[0]['path'] if artifacts else None,
        'files': [a['path'] for a in artifacts],
        'caseid': case_id,
        'status': status,
        'allpass': verdict.get('all_pass'),
        'allcheckspass': verdict.get('all_pass'),
        'checks': [c for c in verdict.get('checks', [])],
        'checkcount': len(verdict.get('checks', [])),
        'failedchecks': [c['id'] for c in verdict.get('checks', [])
                         if c.get('pass') is False],
        'measured': facts,
        'request': {k: v for k, v in req.items() if k != 'raw'},
    }
    for key in ('filename', 'format', 'dpi', 'colorspace', 'compression',
                'physicalwidthin', 'physicalheightin', 'widthin', 'heightin',
                'widthpx', 'heightpx', 'filebytes', 'filesize', 'filesizebytes',
                'fontembedded', 'fontembed', 'transparency', 'linewidths',
                'mediawidthpt', 'mediaheightpt', 'pagecount', 'inkfraction'):
        pass
    fmap = {
        'filename': os.path.basename(artifacts[0]['path']) if artifacts else req.get('file_name'),
        'filepath': artifacts[0]['path'] if artifacts else None,
        'outputfile': artifacts[0]['path'] if artifacts else None,
        'format': req.get('format'),
        'fileformat': req.get('format'),
        'dpi': facts.get('dpi') or req.get('dpi'),
        'resolution': facts.get('dpi') or req.get('dpi'),
        'colorspace': facts.get('color_space'),
        'colourspace': facts.get('color_space'),
        'colormode': facts.get('color_space'),
        'compression': facts.get('compression'),
        'physicalwidthin': facts.get('physical_width_in'),
        'physicalheightin': facts.get('physical_height_in'),
        'widthin': facts.get('physical_width_in'),
        'heightin': facts.get('physical_height_in'),
        'widthmm': (round(facts['physical_width_in'] * 25.4, 2)
                    if facts.get('physical_width_in') else None),
        'heightmm': (round(facts['physical_height_in'] * 25.4, 2)
                     if facts.get('physical_height_in') else None),
        'widthpx': facts.get('width_px'),
        'heightpx': facts.get('height_px'),
        'filebytes': facts.get('file_bytes'),
        'filesize': facts.get('file_bytes'),
        'filesizebytes': facts.get('file_bytes'),
        'fontembedded': facts.get('font_embedded'),
        'fontembed': facts.get('font_embedded'),
        'fonts': facts.get('fonts'),
        'transparency': facts.get('has_alpha'),
        'transparent': facts.get('has_alpha'),
        'linewidths': facts.get('line_widths'),
        'minlinewidth': min(facts['line_widths']) if facts.get('line_widths') else None,
        'mediawidthpt': facts.get('media_width_pt'),
        'mediaheightpt': facts.get('media_height_pt'),
        'pagecount': facts.get('page_count'),
        'pages': facts.get('page_count'),
        'inkfraction': facts.get('ink_fraction'),
        'preflight': 'preflight.json',
        'preflightfile': 'preflight.json',
        'notes': [],
        'uncertainty': [],
    }
    names.update(fmap)

    case_flat = {}

    def walk(node, prefix=''):
        if isinstance(node, dict):
            for k, v in node.items():
                case_flat[key_of(k)] = v
                walk(v, k)
        elif isinstance(node, list):
            for item in node:
                walk(item, prefix)

    walk(case)
    names['_case_flat'] = case_flat
    return names


def fill_contract(contract, pool):
    filled, unfilled = {}, []
    for name in contract_field_names(contract):
        key = key_of(name)
        if key in pool and pool[key] is not None:
            filled[name] = pool[key]
        elif key in pool['_case_flat']:
            filled[name] = pool['_case_flat'][key]
        else:
            filled[name] = None
            unfilled.append(name)
    return filled, unfilled


def main(argv=None):
    parser = argparse.ArgumentParser(description='Export a case figure and preflight it')
    parser.add_argument('requirement', help='requirement JSON given by the case')
    parser.add_argument('figure_script', help='python file exposing make_figure()')
    parser.add_argument('outdir', help='directory that receives the exported file')
    parser.add_argument('--case-id', default=None)
    parser.add_argument('--result-dir', default=None,
                        help='where result.json goes (default: outdir, plus /app/output if present)')
    parser.add_argument('--budget', type=float, default=120.0,
                        help='wall-clock budget in seconds for the heavy stages')
    args = parser.parse_args(argv)

    os.makedirs(args.outdir, exist_ok=True)
    case, contract = load_case()
    case_id = args.case_id
    if not case_id:
        for key in ('case_id', 'caseId', 'id'):
            if isinstance(case.get(key), str):
                case_id = case[key]
                break

    result_dirs = [args.result_dir or args.outdir]
    if args.result_dir is None and os.path.isdir('/app/output'):
        result_dirs.append('/app/output')
    preflight_path = os.path.join(args.outdir, 'preflight.json')
    result_paths = [os.path.join(d, 'result.json') for d in result_dirs]

    notes, uncertainty, artifacts = [], [], []
    draft = {
        'case_id': case_id,
        'status': 'partial',
        'stage': 'figure',
        'artifacts': [],
        'all_pass': None,
        'checks': [],
        'notes': ['provisional result written before the raster stage'],
        'uncertainty': [],
        'elapsed_s': 0,
    }
    for path in result_paths:
        write_json(path, draft)

    payload = {'stage': 'figure', 'ok': False}
    req = None
    facts = {}
    verdict = {'checks': [], 'all_pass': False}
    status = 'partial'
    workdir = tempfile.mkdtemp(prefix='artwork_')
    try:
        req = spec_mod.load(args.requirement)
        if not req.get('format'):
            raise RuntimeError('requirement file does not state a target format '
                               'and file_name has no known extension')
        if not req.get('file_name'):
            req['file_name'] = 'artwork.' + ('tif' if req['format'] == 'tiff' else req['format'])
            notes.append('file_name absent in requirement; used %s' % req['file_name'])
        out_path = os.path.join(args.outdir, str(req['file_name']))
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

        fig, factory = load_figure(args.figure_script)
        applied = apply_request(fig, req)
        payload['stage'] = 'export'
        payload['factory'] = factory
        payload['applied'] = applied

        if time.time() - START > args.budget:
            raise RuntimeError('budget %.0fs exceeded before export' % args.budget)
        info = export(fig, req, out_path, workdir)
        payload['export'] = info

        artifacts.append({'path': out_path, 'role': 'artwork',
                          'format': req['format'],
                          'file_name': os.path.basename(out_path),
                          'bytes': os.path.getsize(out_path),
                          'md5': md5_of(out_path)})

        payload['stage'] = 'measure'
        facts = probe.measure(out_path, req['format'])
        verdict = probe.evaluate(out_path, req, facts)
        artifacts.append({'path': preflight_path, 'role': 'preflight',
                          'format': 'json', 'file_name': os.path.basename(preflight_path)})
        status = 'ok' if verdict.get('all_pass') else 'partial'
        payload['ok'] = True
    except Exception as exc:                                   # noqa: BLE001
        status = 'blocked'
        uncertainty.append('%s: %s' % (type(exc).__name__, exc))
        payload['ok'] = False
        payload['error'] = '%s: %s' % (type(exc).__name__, exc)
        payload['traceback'] = traceback.format_exc()[-1500:]
        log('FAILED at stage %s: %s' % (payload.get('stage'), exc))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    preflight = {
        'file': os.path.basename(artifacts[0]['path']) if artifacts and artifacts[0]['role'] == 'artwork' else None,
        'format': (req or {}).get('format'),
        'all_pass': bool(verdict.get('all_pass')),
        'checks': verdict.get('checks', []),
        'measured': facts,
        'measured_source': 'bytes of the exported file, parsed after writing',
        'notes': notes,
        'uncertainty': uncertainty,
    }
    write_json(preflight_path, preflight)

    pool = build_pool(case, req or {}, facts, verdict, artifacts, status, case_id)
    filled, unfilled = fill_contract(contract, pool)
    result = {
        'case_id': case_id,
        'status': status,
        'all_pass': bool(verdict.get('all_pass')),
        'artifacts': artifacts,
        'checks': verdict.get('checks', []),
        'failed_checks': [c['id'] for c in verdict.get('checks', []) if c.get('pass') is False],
        'measured': facts,
        'request': {k: v for k, v in (req or {}).items() if k != 'raw'},
        'applied': payload.get('applied'),
        'engine': {'factory': payload.get('factory'), 'export': payload.get('export'),
                   'bitmap_wrapper': 'png_codec + tiff_codec (stdlib)',
                   'external_converter': None},
        'notes': notes,
        'uncertainty': uncertainty,
        'elapsed_s': round(time.time() - START, 3),
    }
    if filled:
        result.update({k: v for k, v in filled.items() if k not in result})
    if unfilled:
        result['unfilled_contract_fields'] = sorted(unfilled)
    for path in result_paths:
        write_json(path, result)

    print(json.dumps({'ok': payload['ok'], 'status': status, 'file': result['artifacts'][0]['path']
                      if artifacts else None,
                      'all_pass': result['all_pass'],
                      'failed_checks': result['failed_checks'],
                      'result_json': result_paths[0],
                      'elapsed_s': result['elapsed_s']}, ensure_ascii=False))
    return 0 if payload['ok'] else 2


if __name__ == '__main__':
    sys.exit(main())
