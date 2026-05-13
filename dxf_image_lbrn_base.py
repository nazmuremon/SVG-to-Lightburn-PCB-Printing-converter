#!/usr/bin/env python3
"""
Universal DXF + image -> LightBurn .lbrn2 generator.

This version keeps the original drawing direction/orientation by default:
- no unwanted mirroring
- no forced vertical flip
- no forced rotation

Use --flip-y only if a specific workflow needs the old flipped behavior.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
from dataclasses import dataclass
from pathlib import Path
import xml.etree.ElementTree as ET

try:
    import ezdxf
    from ezdxf import path as ezpath
except Exception:
    ezdxf = None
    ezpath = None

try:
    from PIL import Image, ImageDraw
except Exception:
    Image = None
    ImageDraw = None

MAX_CUT_INDEX = 29
BITMAP_CUT_INDEX = 0
VECTOR_START_INDEX = 1

INSUNITS_TO_MM = {
    0: 1.0,
    1: 25.4,
    2: 304.8,
    3: 1609344.0,
    4: 1.0,
    5: 10.0,
    6: 1000.0,
    7: 1000000.0,
    8: 0.000001,
    9: 0.0254,
    10: 914.4,
    11: 1e-7,
    12: 1e-6,
    13: 0.001,
    14: 100.0,
}

UNIT_NAME_TO_MM = {
    'auto': None,
    'mm': 1.0,
    'cm': 10.0,
    'm': 1000.0,
    'inch': 25.4,
    'in': 25.4,
    'mil': 0.0254,
    'ft': 304.8,
}


@dataclass
class ShapePath:
    layer: str
    points: list[tuple[float, float]]
    closed: bool
    source_type: str


def fmt_num(v: float) -> str:
    if abs(v) < 1e-12:
        v = 0.0
    s = f"{v:.6f}".rstrip('0').rstrip('.')
    return s if s else '0'


def clamp_cut_index(n: int) -> int:
    return max(0, min(MAX_CUT_INDEX, n))


def make_child(parent: ET.Element, tag: str, value) -> ET.Element:
    el = ET.SubElement(parent, tag)
    el.set('Value', str(value))
    return el


def indent_xml(elem: ET.Element, level: int = 0) -> None:
    i = '\n' + level * '    '
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = i + '    '
        for child in elem:
            indent_xml(child, level + 1)
        if not child.tail or not child.tail.strip():
            child.tail = i
    if level and (not elem.tail or not elem.tail.strip()):
        elem.tail = i


def detect_mm_factor(doc, units_mode: str, extra_scale: float) -> tuple[float, str]:
    if units_mode != 'auto':
        return UNIT_NAME_TO_MM[units_mode] * extra_scale, f'user units={units_mode}'
    try:
        insunits = int(doc.header.get('$INSUNITS', 0))
    except Exception:
        insunits = 0
    factor = INSUNITS_TO_MM.get(insunits, 1.0)
    reason = f'DXF INSUNITS={insunits}' if insunits in INSUNITS_TO_MM else 'DXF unitless/unknown -> assumed mm'
    return factor * extra_scale, reason


def entity_layer(entity, inherited_layer: str | None = None) -> str:
    layer = inherited_layer or '0'
    try:
        layer = entity.dxf.layer or layer
    except Exception:
        pass
    return str(layer)


def points_from_path(p, flatten_distance: float = 0.15, min_segments: int = 8) -> list[tuple[float, float]]:
    pts = []
    try:
        for v in p.flattening(distance=flatten_distance, segments=min_segments):
            pts.append((float(v.x), float(v.y)))
    except Exception:
        return []
    dedup: list[tuple[float, float]] = []
    for pt in pts:
        if not dedup or (abs(dedup[-1][0] - pt[0]) > 1e-9 or abs(dedup[-1][1] - pt[1]) > 1e-9):
            dedup.append(pt)
    return dedup


def paths_from_entity(entity, inherited_layer: str | None = None, flatten_distance: float = 0.15) -> list[ShapePath]:
    shapes: list[ShapePath] = []
    layer = entity_layer(entity, inherited_layer)
    dxftype = entity.dxftype()

    if dxftype == 'INSERT':
        try:
            for e in entity.virtual_entities():
                shapes.extend(paths_from_entity(e, inherited_layer=layer, flatten_distance=flatten_distance))
        except Exception:
            pass
        return shapes

    if dxftype == 'HATCH':
        try:
            p = ezpath.from_hatch(entity)
            for sub in p.sub_paths():
                pts = points_from_path(sub, flatten_distance=flatten_distance)
                if len(pts) >= 2:
                    shapes.append(ShapePath(layer=layer, points=pts, closed=sub.is_closed, source_type=dxftype))
            return shapes
        except Exception:
            pass

    try:
        p = ezpath.make_path(entity)
        for sub in p.sub_paths():
            pts = points_from_path(sub, flatten_distance=flatten_distance)
            if len(pts) >= 2:
                shapes.append(ShapePath(layer=layer, points=pts, closed=sub.is_closed, source_type=dxftype))
        return shapes
    except Exception:
        return []


def load_dxf_shapes(dxf_path: Path, units_mode: str = 'auto', extra_scale: float = 1.0, flatten_distance: float = 0.15) -> tuple[list[ShapePath], dict]:
    if ezdxf is None or ezpath is None:
        raise RuntimeError('This software needs ezdxf. Install with: pip install ezdxf pillow')

    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    mm_factor, scale_reason = detect_mm_factor(doc, units_mode=units_mode, extra_scale=extra_scale)

    shapes: list[ShapePath] = []
    entity_counts: dict[str, int] = {}
    skipped_counts: dict[str, int] = {}

    for entity in msp:
        dxftype = entity.dxftype()
        entity_counts[dxftype] = entity_counts.get(dxftype, 0) + 1
        out = paths_from_entity(entity, flatten_distance=flatten_distance)
        if not out:
            skipped_counts[dxftype] = skipped_counts.get(dxftype, 0) + 1
            continue
        for sp in out:
            scaled = [(x * mm_factor, y * mm_factor) for x, y in sp.points]
            shapes.append(ShapePath(layer=sp.layer, points=scaled, closed=sp.closed, source_type=sp.source_type))

    return shapes, {
        'entity_counts': entity_counts,
        'skipped_counts': skipped_counts,
        'units_mm_factor': mm_factor,
        'units_reason': scale_reason,
    }


def shape_bounds(shapes: list[ShapePath]) -> tuple[float, float, float, float]:
    xs = [x for sp in shapes for x, _ in sp.points]
    ys = [y for sp in shapes for _, y in sp.points]
    if not xs or not ys:
        raise ValueError('No usable geometry found in DXF.')
    return min(xs), min(ys), max(xs), max(ys)


def normalize_shapes(shapes: list[ShapePath], preserve_direction: bool = True) -> tuple[list[ShapePath], dict]:
    min_x, min_y, max_x, max_y = shape_bounds(shapes)
    width = max_x - min_x
    height = max_y - min_y
    out: list[ShapePath] = []
    for sp in shapes:
        if preserve_direction:
            pts = [((x - min_x), (y - min_y)) for x, y in sp.points]
        else:
            pts = [((x - min_x), (max_y - y)) for x, y in sp.points]
        out.append(ShapePath(layer=sp.layer, points=pts, closed=sp.closed, source_type=sp.source_type))
    return out, {
        'min_x': min_x,
        'min_y': min_y,
        'max_x': max_x,
        'max_y': max_y,
        'width': width,
        'height': height,
        'preserve_direction': preserve_direction,
    }


def auto_find_image(dxf_path: Path) -> Path | None:
    candidates = []
    base = dxf_path.with_suffix('')
    for ext in ('.jpg', '.jpeg', '.png', '.bmp', '.tif', '.tiff', '.webp'):
        candidates.append(base.with_suffix(ext))
    clean = dxf_path.stem.replace('_selected', '').replace(' selected', '')
    for ext in ('.jpg', '.jpeg', '.png', '.bmp', '.tif', '.tiff', '.webp'):
        candidates.append(dxf_path.with_name(clean + ext))
    for p in candidates:
        if p.exists():
            return p
    return None


def encode_png_base64(image_path: Path, max_pixels: int | None = None) -> tuple[str, int, int]:
    if Image is None:
        raise RuntimeError('Pillow is required for image embedding. Install with: pip install pillow')
    img = Image.open(image_path).convert('RGB')
    if max_pixels and max(img.size) > max_pixels:
        img.thumbnail((max_pixels, max_pixels), Image.Resampling.LANCZOS)
    bio = io.BytesIO()
    img.save(bio, format='PNG', optimize=True)
    return base64.b64encode(bio.getvalue()).decode('ascii'), img.width, img.height


def make_thumbnail(image_path: Path | None, shapes: list[ShapePath], work_w: float, work_h: float) -> str:
    if Image is None:
        return ''
    try:
        if image_path and image_path.exists():
            img = Image.open(image_path).convert('RGB')
            img.thumbnail((256, 256), Image.Resampling.LANCZOS)
            canvas = Image.new('RGB', (256, 256), 'white')
            canvas.paste(img, ((256 - img.width) // 2, (256 - img.height) // 2))
        else:
            canvas = Image.new('RGB', (256, 256), 'white')
            draw = ImageDraw.Draw(canvas)
            if work_w <= 0 or work_h <= 0:
                work_w, work_h = 1, 1
            scale = min(230 / work_w, 230 / work_h)
            ox = (256 - work_w * scale) / 2
            oy = (256 - work_h * scale) / 2
            for sp in shapes:
                pts = [(ox + x * scale, oy + y * scale) for x, y in sp.points]
                if len(pts) >= 2:
                    draw.line(pts + ([pts[0]] if sp.closed else []), fill='black', width=2)
        bio = io.BytesIO()
        canvas.save(bio, format='PNG', optimize=True)
        return base64.b64encode(bio.getvalue()).decode('ascii')
    except Exception:
        return ''


def build_layer_map(shapes: list[ShapePath], image_present: bool) -> dict[str, dict]:
    ordered_layers: list[str] = []
    for sp in shapes:
        if sp.layer not in ordered_layers:
            ordered_layers.append(sp.layer)

    next_index = VECTOR_START_INDEX if image_present else 0
    layer_map: dict[str, dict] = {}
    for i, layer in enumerate(ordered_layers):
        cut_index = clamp_cut_index(next_index + i)
        layer_map[layer] = {
            'cut_index': cut_index,
            'name': f'C{cut_index:02d}',
            'source_layer': layer,
        }
    return layer_map


def add_standard_header(root: ET.Element, thumbnail_b64: str = '') -> None:
    ET.SubElement(root, 'Thumbnail', {'Source': thumbnail_b64})

    vt = ET.SubElement(root, 'VariableText')
    for tag, val in [('Start', 0), ('End', 999), ('Current', 0), ('Increment', 1), ('AutoAdvance', 0)]:
        make_child(vt, tag, val)

    prefs = ET.SubElement(root, 'UIPrefs')
    prefs_values = {
        'Optimize_ByLayer': 0,
        'Optimize_ByGroup': -1,
        'Optimize_ByPriority': 1,
        'Optimize_WhichDirection': 0,
        'Optimize_InnerToOuter': 1,
        'Optimize_ByDirection': 0,
        'Optimize_ReduceTravel': 1,
        'Optimize_HideBacklash': 0,
        'Optimize_ReduceDirChanges': 0,
        'Optimize_ChooseCorners': 0,
        'Optimize_AllowReverse': 1,
        'Optimize_RemoveOverlaps': 0,
        'Optimize_OptimalEntryPoint': 0,
        'Optimize_OverlapDist': 0.025,
    }
    for k, v in prefs_values.items():
        make_child(prefs, k, v)


def add_cut_settings(root: ET.Element, layer_map: dict[str, dict], image_present: bool, speed: float | None = None, power: float | None = None) -> None:
    for priority, (_layer_name, meta) in enumerate(layer_map.items()):
        el = ET.SubElement(root, 'CutSetting', {'type': 'Cut'})
        make_child(el, 'index', meta['cut_index'])
        make_child(el, 'name', meta['name'])
        make_child(el, 'maxPower', power if power is not None else 20.0)
        make_child(el, 'maxPower2', 20.0)
        make_child(el, 'speed', speed if speed is not None else 100.0)
        make_child(el, 'priority', priority)

    if image_present:
        el = ET.SubElement(root, 'CutSetting_Img', {'type': 'Image'})
        make_child(el, 'index', BITMAP_CUT_INDEX)
        make_child(el, 'name', f'C{BITMAP_CUT_INDEX:02d}')
        make_child(el, 'maxPower', power if power is not None else 20.0)
        make_child(el, 'maxPower2', 20.0)
        make_child(el, 'speed', speed if speed is not None else 100.0)
        make_child(el, 'priority', len(layer_map) + 1)
        make_child(el, 'ditherMode', 'stucki')


def add_path_shape(root: ET.Element, sp: ShapePath, cut_index: int, xform_x: float, xform_y: float, vert_id: int, prim_id: int) -> None:
    el = ET.SubElement(root, 'Shape', {'Type': 'Path', 'CutIndex': str(cut_index), 'VertID': str(vert_id), 'PrimID': str(prim_id)})
    xf = ET.SubElement(el, 'XForm')
    xf.text = f"1 0 0 1 {fmt_num(xform_x)} {fmt_num(xform_y)}"

    vl = ET.SubElement(el, 'VertList')
    vl.text = ''.join(f"V{fmt_num(x)} {fmt_num(y)}c0x1c1x1" for x, y in sp.points)

    pl = ET.SubElement(el, 'PrimList')
    pl.text = 'LineClosed' if sp.closed else 'Line'


def add_bitmap_shape(
    root: ET.Element,
    image_path: Path,
    x_center: float,
    y_center: float,
    width_mm: float,
    height_mm: float,
    *,
    cut_index: int = BITMAP_CUT_INDEX,
) -> None:
    data_b64, _pw, _ph = encode_png_base64(image_path)
    el = ET.SubElement(
        root,
        'Shape',
        {
            'Type': 'Bitmap',
            'CutIndex': str(cut_index),
            'W': fmt_num(width_mm),
            'H': fmt_num(height_mm),
            'Gamma': '1',
            'Contrast': '0',
            'Brightness': '0',
            'EnhanceAmount': '0',
            'EnhanceRadius': '0',
            'EnhanceDenoise': '0',
            'File': str(image_path.resolve()).replace('\\', '/'),
            'SourceHash': '0',
            'Data': data_b64,
        },
    )
    xf = ET.SubElement(el, 'XForm')
    xf.text = f"1 0 0 1 {fmt_num(x_center)} {fmt_num(y_center)}"



def resolve_canvas_size(work_w: float, work_h: float, margin_mm: float, canvas_width_mm: float | None, canvas_height_mm: float | None) -> tuple[float, float]:
    min_canvas_w = work_w + max(0.0, margin_mm) * 2.0
    min_canvas_h = work_h + max(0.0, margin_mm) * 2.0
    if canvas_width_mm is None or canvas_width_mm <= 0:
        canvas_w = min_canvas_w
    else:
        canvas_w = max(canvas_width_mm, min_canvas_w)
    if canvas_height_mm is None or canvas_height_mm <= 0:
        canvas_h = min_canvas_h
    else:
        canvas_h = max(canvas_height_mm, min_canvas_h)
    return canvas_w, canvas_h

def build_lbrn2(
    dxf_path: Path,
    image_path: Path | None,
    output_path: Path,
    *,
    margin_mm: float = 20.0,
    canvas_width_mm: float | None = None,
    canvas_height_mm: float | None = None,
    units_mode: str = 'auto',
    scale: float = 1.0,
    flatten_distance: float = 0.15,
    speed: float | None = None,
    power: float | None = None,
    preserve_direction: bool = True,
) -> dict:
    shapes, info = load_dxf_shapes(dxf_path, units_mode=units_mode, extra_scale=scale, flatten_distance=flatten_distance)
    if not shapes:
        raise ValueError('No usable DXF geometry found. Try exploding blocks or simplifying the DXF first.')

    norm_shapes, bounds = normalize_shapes(shapes, preserve_direction=preserve_direction)
    w = bounds['width']
    h = bounds['height']
    canvas_w, canvas_h = resolve_canvas_size(w, h, margin_mm, canvas_width_mm, canvas_height_mm)
    xform_x = (canvas_w - w) / 2.0
    xform_y = (canvas_h - h) / 2.0

    thumb = make_thumbnail(image_path, norm_shapes, w, h)

    root = ET.Element('LightBurnProject', {
        'AppVersion': '2.0.05',
        'DeviceName': 'JCZFiber',
        'FormatVersion': '1',
        'MaterialHeight': '0',
        'MirrorX': 'False',
        'MirrorY': 'False',
    })

    add_standard_header(root, thumb)
    layer_map = build_layer_map(norm_shapes, image_present=bool(image_path))
    add_cut_settings(root, layer_map=layer_map, image_present=bool(image_path), speed=speed, power=power)

    for idx, sp in enumerate(norm_shapes, start=1):
        add_path_shape(root, sp, cut_index=layer_map[sp.layer]['cut_index'], xform_x=xform_x, xform_y=xform_y, vert_id=idx, prim_id=idx)

    if image_path:
        add_bitmap_shape(root, image_path=image_path, x_center=canvas_w / 2.0, y_center=canvas_h / 2.0, width_mm=w, height_mm=h)

    ET.SubElement(root, 'Notes', {'ShowOnLoad': '0', 'Notes': ''})
    indent_xml(root)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    xml_bytes = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    output_path.write_bytes(xml_bytes)

    source_layer_counts: dict[str, int] = {}
    source_type_counts: dict[str, int] = {}
    for sp in norm_shapes:
        source_layer_counts[sp.layer] = source_layer_counts.get(sp.layer, 0) + 1
        source_type_counts[sp.source_type] = source_type_counts.get(sp.source_type, 0) + 1

    report = {
        'input_dxf': str(dxf_path),
        'input_image': str(image_path) if image_path else None,
        'output_lbrn2': str(output_path),
        'shape_count': len(norm_shapes),
        'physical_size_mm': {'width': w, 'height': h},
        'margin_mm': margin_mm,
        'canvas_size_mm': {'width': canvas_w, 'height': canvas_h},
        'placement_mm': {'x': xform_x, 'y': xform_y, 'centered': True},
        'units_mode': units_mode,
        'preserve_direction': preserve_direction,
        'source_layer_counts': source_layer_counts,
        'source_type_counts': source_type_counts,
        'layer_mapping': layer_map,
        **info,
    }
    output_path.with_suffix('.report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


def run_gui() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title('Universal DXF + Image to LightBurn')
    root.geometry('780x530')

    dxf_var = tk.StringVar()
    img_var = tk.StringVar()
    out_var = tk.StringVar()
    margin_var = tk.StringVar(value='20')
    canvas_w_var = tk.StringVar(value='')
    canvas_h_var = tk.StringVar(value='')
    scale_var = tk.StringVar(value='1.0')
    units_var = tk.StringVar(value='auto')
    flatten_var = tk.StringVar(value='0.15')
    speed_var = tk.StringVar(value='')
    power_var = tk.StringVar(value='')
    preserve_var = tk.BooleanVar(value=True)

    def browse_dxf():
        p = filedialog.askopenfilename(filetypes=[('DXF files', '*.dxf'), ('All files', '*.*')])
        if p:
            dxf_var.set(p)
            ip = auto_find_image(Path(p))
            if ip:
                img_var.set(str(ip))
            if not out_var.get().strip():
                out_var.set(str(Path(p).with_suffix('.lbrn2')))

    def browse_img():
        p = filedialog.askopenfilename(filetypes=[('Image files', '*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp'), ('All files', '*.*')])
        if p:
            img_var.set(p)

    def browse_out():
        p = filedialog.asksaveasfilename(defaultextension='.lbrn2', filetypes=[('LightBurn', '*.lbrn2'), ('All files', '*.*')])
        if p:
            out_var.set(p)

    def make():
        try:
            dxf = Path(dxf_var.get().strip())
            if not dxf.exists():
                raise ValueError('Select a valid DXF file.')
            img = Path(img_var.get().strip()) if img_var.get().strip() else None
            if img and not img.exists():
                raise ValueError('Selected image file does not exist.')
            out = Path(out_var.get().strip()) if out_var.get().strip() else dxf.with_suffix('.lbrn2')
            speed = float(speed_var.get()) if speed_var.get().strip() else None
            power = float(power_var.get()) if power_var.get().strip() else None

            report = build_lbrn2(
                dxf_path=dxf,
                image_path=img,
                output_path=out,
                margin_mm=float(margin_var.get()),
                canvas_width_mm=float(canvas_w_var.get()) if canvas_w_var.get().strip() else None,
                canvas_height_mm=float(canvas_h_var.get()) if canvas_h_var.get().strip() else None,
                units_mode=units_var.get(),
                scale=float(scale_var.get()),
                flatten_distance=float(flatten_var.get()),
                speed=speed,
                power=power,
                preserve_direction=bool(preserve_var.get()),
            )

            layer_lines = [f"{k} -> {v['name']}" for k, v in report['layer_mapping'].items()]
            msg = (
                f"LightBurn file created:\n{out}\n\n"
                f"Shapes: {report['shape_count']}\n"
                f"Size: {report['physical_size_mm']['width']:.3f} x {report['physical_size_mm']['height']:.3f} mm\n"
                f"Canvas: {report['canvas_size_mm']['width']:.3f} x {report['canvas_size_mm']['height']:.3f} mm\n"
                f"Placement: centered at X={report['placement_mm']['x']:.3f}, Y={report['placement_mm']['y']:.3f} mm\n"
                f"Units: {report['units_reason']}\n"
                f"Keep direction: {report['preserve_direction']}\n\n"
                f"Layer mapping:\n" + '\n'.join(layer_lines[:20])
            )
            if len(layer_lines) > 20:
                msg += f"\n... and {len(layer_lines)-20} more"
            msg += '\n\nA .report.json file was also created.'
            messagebox.showinfo('Done', msg)
        except Exception as exc:
            messagebox.showerror('Error', str(exc))

    pad = {'padx': 10, 'pady': 6}

    ttk.Label(root, text='DXF file').grid(row=0, column=0, sticky='w', **pad)
    ttk.Entry(root, textvariable=dxf_var, width=76).grid(row=0, column=1, **pad)
    ttk.Button(root, text='Browse', command=browse_dxf).grid(row=0, column=2, **pad)

    ttk.Label(root, text='Image file (optional)').grid(row=1, column=0, sticky='w', **pad)
    ttk.Entry(root, textvariable=img_var, width=76).grid(row=1, column=1, **pad)
    ttk.Button(root, text='Browse', command=browse_img).grid(row=1, column=2, **pad)

    ttk.Label(root, text='Output .lbrn2').grid(row=2, column=0, sticky='w', **pad)
    ttk.Entry(root, textvariable=out_var, width=76).grid(row=2, column=1, **pad)
    ttk.Button(root, text='Save as', command=browse_out).grid(row=2, column=2, **pad)

    ttk.Label(root, text='Units').grid(row=3, column=0, sticky='w', **pad)
    ttk.Combobox(root, textvariable=units_var, values=['auto', 'mm', 'cm', 'm', 'inch', 'mil', 'ft'], width=12, state='readonly').grid(row=3, column=1, sticky='w', **pad)

    ttk.Label(root, text='Scale multiplier').grid(row=4, column=0, sticky='w', **pad)
    ttk.Entry(root, textvariable=scale_var, width=12).grid(row=4, column=1, sticky='w', **pad)

    ttk.Label(root, text='Margin (mm)').grid(row=5, column=0, sticky='w', **pad)
    ttk.Entry(root, textvariable=margin_var, width=12).grid(row=5, column=1, sticky='w', **pad)

    ttk.Label(root, text='Canvas width mm (optional)').grid(row=6, column=0, sticky='w', **pad)
    ttk.Entry(root, textvariable=canvas_w_var, width=12).grid(row=6, column=1, sticky='w', **pad)

    ttk.Label(root, text='Canvas height mm (optional)').grid(row=7, column=0, sticky='w', **pad)
    ttk.Entry(root, textvariable=canvas_h_var, width=12).grid(row=7, column=1, sticky='w', **pad)

    ttk.Label(root, text='Flatten tolerance').grid(row=8, column=0, sticky='w', **pad)
    ttk.Entry(root, textvariable=flatten_var, width=12).grid(row=8, column=1, sticky='w', **pad)

    ttk.Label(root, text='Speed override (optional)').grid(row=9, column=0, sticky='w', **pad)
    ttk.Entry(root, textvariable=speed_var, width=12).grid(row=9, column=1, sticky='w', **pad)

    ttk.Label(root, text='Power override (optional)').grid(row=10, column=0, sticky='w', **pad)
    ttk.Entry(root, textvariable=power_var, width=12).grid(row=10, column=1, sticky='w', **pad)

    ttk.Checkbutton(root, text='Keep original direction/orientation (recommended)', variable=preserve_var).grid(row=11, column=0, columnspan=2, sticky='w', **pad)

    ttk.Button(root, text='Generate LightBurn File', command=make).grid(row=12, column=1, sticky='w', **pad)

    help_text = (
        'How it works:\n'
        '- Reads general DXF geometry with ezdxf\n'
        '- Explodes block inserts when possible\n'
        '- Preserves DXF layers and maps each source layer to a LightBurn cut layer\n'
        '- Keeps the original drawing direction/orientation by default (no mirror / no unwanted flip)\n'
        '- Optionally places a JPG/PNG over the same DXF bounds\n'
        '- Centers the output automatically in the canvas\n'
        '- Writes .lbrn2 and a .report.json summary\n\n'
        'Tip: If a difficult DXF does not import well, explode blocks and convert splines to polylines in CAD first.'
    )
    ttk.Label(root, text=help_text, justify='left', foreground='gray').grid(row=13, column=0, columnspan=3, sticky='w', **pad)

    root.mainloop()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Universal DXF + image to LightBurn .lbrn2 generator')
    ap.add_argument('--gui', action='store_true', help='Open GUI mode')
    ap.add_argument('--dxf', type=Path, help='Input DXF file')
    ap.add_argument('--image', type=Path, help='Optional image to embed')
    ap.add_argument('--output', type=Path, help='Output LightBurn .lbrn2 file')
    ap.add_argument('--margin-mm', type=float, default=20.0, help='Minimum margin in mm around the drawing')
    ap.add_argument('--canvas-width-mm', type=float, default=None, help='Optional canvas width in mm; output will be centered inside it')
    ap.add_argument('--canvas-height-mm', type=float, default=None, help='Optional canvas height in mm; output will be centered inside it')
    ap.add_argument('--units', choices=['auto', 'mm', 'cm', 'm', 'inch', 'mil', 'ft'], default='auto', help='Interpret DXF units')
    ap.add_argument('--scale', type=float, default=1.0, help='Extra global scale multiplier after unit conversion')
    ap.add_argument('--flatten', type=float, default=0.15, help='Curve flattening tolerance')
    ap.add_argument('--speed', type=float, default=None, help='Override vector/image speed values')
    ap.add_argument('--power', type=float, default=None, help='Override vector/image maxPower values')
    ap.add_argument('--flip-y', action='store_true', help='Optional legacy mode: flip Y instead of keeping original direction')
    args = ap.parse_args(argv)

    if args.gui:
        run_gui()
        return 0

    if not args.dxf:
        ap.error('--dxf is required unless using --gui')

    dxf_path = args.dxf
    img_path = args.image or auto_find_image(dxf_path)
    out_path = args.output or dxf_path.with_suffix('.lbrn2')

    report = build_lbrn2(
        dxf_path=dxf_path,
        image_path=img_path,
        output_path=out_path,
        margin_mm=args.margin_mm,
        canvas_width_mm=args.canvas_width_mm,
        canvas_height_mm=args.canvas_height_mm,
        units_mode=args.units,
        scale=args.scale,
        flatten_distance=args.flatten,
        speed=args.speed,
        power=args.power,
        preserve_direction=not args.flip_y,
    )

    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
