#!/usr/bin/env python3
"""
PCB selected-DXF + SVG-rendered JPG -> LightBurn .lbrn2 merger.

Adds:
- duplicated image layers named pcb1 and pcb2
- pcb1 scanAngle 0
- pcb2 scanAngle 90
- all other image settings remain the same
"""

from __future__ import annotations

import json
from pathlib import Path
import xml.etree.ElementTree as ET

from dxf_image_lbrn_base import (
    add_bitmap_shape,
    add_path_shape,
    add_standard_header,
    indent_xml,
    load_dxf_shapes,
    make_thumbnail,
    normalize_shapes,
    resolve_canvas_size,
)

BOARD_OUTLINE_LAYER = "BOARD_OUTLINE"
HOLE_LAYER = "HOLE_CUT"
SOLDER_LAYER = "SOLDER_PADS"

IMAGE1_CUT_INDEX = 0
IMAGE2_CUT_INDEX = 1
OUTLINE_CHECK_INDEX = 2
HOLE_INDEX = 3
BOARD_CUT_INDEX = 4
SOLDER_PAD_INDEX = 7
EXTRA_TRACE_INDEX = 17


def _child(parent: ET.Element, tag: str, value) -> ET.Element:
    el = ET.SubElement(parent, tag)
    el.set("Value", str(value))
    return el


def _add_cut_setting(root: ET.Element, setting_type: str, index: int, name: str, values: dict) -> None:
    el = ET.SubElement(root, "CutSetting", {"type": setting_type})
    _child(el, "index", index)
    _child(el, "name", name)
    for key, value in values.items():
        _child(el, key, value)


def _add_one_image_setting(root: ET.Element, *, index: int, name: str, scan_angle: int, priority: int) -> None:
    el = ET.SubElement(root, "CutSetting_Img", {"type": "Image"})
    values = {
        "index": index,
        "name": name,
        "maxPower": 100,
        "maxPower2": 20,
        "speed": 1500,
        "interval": "0.0063",
        "priority": priority,
        "doOutput": 0,
        "tabCount": 1,
        "tabCountMax": 1,
        "ditherMode": "stucki",
        "dpi": 4000,
        # LightBurn uses this field for scan angle in .lbrn2 XML.
        "scanAngle": scan_angle,
    }
    for key, value in values.items():
        _child(el, key, value)


def _add_image_settings(root: ET.Element) -> None:
    _add_one_image_setting(root, index=IMAGE1_CUT_INDEX, name="pcb1", scan_angle=0, priority=4)
    _add_one_image_setting(root, index=IMAGE2_CUT_INDEX, name="pcb2", scan_angle=90, priority=5)


def add_reference_pcb_cut_settings(root: ET.Element, include_image: bool = True) -> None:
    _add_cut_setting(
        root,
        "Cut",
        OUTLINE_CHECK_INDEX,
        "Outline Check",
        {
            "maxPower": 20,
            "maxPower2": 20,
            "speed": 1000,
            "priority": 0,
            "doOutput": 0,
            "tabCount": 1,
            "tabCountMax": 1,
        },
    )
    _add_cut_setting(
        root,
        "Offset",
        HOLE_INDEX,
        "hole",
        {
            "minPower": 7,
            "maxPower": 70,
            "maxPower2": 20,
            "speed": 500,
            "interval": "0.01",
            "priority": 1,
            "doOutput": 0,
            "globalRepeat": 3,
            "tabCount": 1,
            "tabCountMax": 1,
        },
    )
    _add_cut_setting(
        root,
        "Cut",
        BOARD_CUT_INDEX,
        "CUT out",
        {
            "maxPower": 100,
            "maxPower2": 20,
            "speed": 1155,
            "wobbleEnable": 1,
            "priority": 2,
            "globalRepeat": 25,
            "tabCount": 1,
            "tabCountMax": 1,
        },
    )
    _add_cut_setting(
        root,
        "Scan",
        SOLDER_PAD_INDEX,
        "Solder PAD",
        {
            "maxPower": 20,
            "maxPower2": 20,
            "speed": 1500,
            "crossHatch": 1,
            "interval": "0.01",
            "priority": 3,
            "doOutput": 0,
            "tabCount": 1,
            "tabCountMax": 1,
        },
    )
    _add_cut_setting(
        root,
        "Cut",
        EXTRA_TRACE_INDEX,
        "C17",
        {
            "maxPower": 80,
            "maxPower2": 20,
            "speed": 100,
            "priority": 6 if include_image else 5,
            "doOutput": 0,
            "tabCount": 1,
            "tabCountMax": 1,
        },
    )
    if include_image:
        _add_image_settings(root)


def map_pcb_layer_to_cut_indices(layer_name: str) -> list[int]:
    layer = (layer_name or "").strip().upper()
    if layer == BOARD_OUTLINE_LAYER:
        return [OUTLINE_CHECK_INDEX, BOARD_CUT_INDEX]
    if layer == HOLE_LAYER:
        return [HOLE_INDEX]
    if layer == SOLDER_LAYER:
        return [SOLDER_PAD_INDEX]
    if "OUTLINE" in layer:
        return [OUTLINE_CHECK_INDEX, BOARD_CUT_INDEX]
    if "HOLE" in layer or "DRILL" in layer:
        return [HOLE_INDEX]
    if "SOLDER" in layer or "PAD" in layer:
        return [SOLDER_PAD_INDEX]
    return [EXTRA_TRACE_INDEX]


def build_pcb_lbrn2(
    dxf_path: Path,
    image_path: Path | None,
    output_path: Path,
    *,
    canvas_width_mm: float | None = 150.0,
    canvas_height_mm: float | None = 150.0,
    margin_mm: float = 20.0,
    units_mode: str = "auto",
    scale: float = 1.0,
    flatten_distance: float = 0.15,
    preserve_direction: bool = True,
    duplicate_image_layers: bool = True,
) -> dict:
    dxf_path = Path(dxf_path)
    output_path = Path(output_path)
    image_path = Path(image_path) if image_path else None

    shapes, info = load_dxf_shapes(
        dxf_path,
        units_mode=units_mode,
        extra_scale=scale,
        flatten_distance=flatten_distance,
    )
    if not shapes:
        raise ValueError("No usable DXF geometry found. The SVG-to-DXF step may have failed.")

    norm_shapes, bounds = normalize_shapes(shapes, preserve_direction=preserve_direction)
    work_w = bounds["width"]
    work_h = bounds["height"]

    canvas_w, canvas_h = resolve_canvas_size(
        work_w,
        work_h,
        margin_mm=margin_mm,
        canvas_width_mm=canvas_width_mm,
        canvas_height_mm=canvas_height_mm,
    )
    xform_x = (canvas_w - work_w) / 2.0
    xform_y = (canvas_h - work_h) / 2.0

    thumb = make_thumbnail(image_path, norm_shapes, work_w, work_h)
    root = ET.Element(
        "LightBurnProject",
        {
            "AppVersion": "2.0.05",
            "DeviceName": "JCZFiber",
            "FormatVersion": "1",
            "MaterialHeight": "0",
            "MirrorX": "False",
            "MirrorY": "False",
        },
    )
    add_standard_header(root, thumb)
    add_reference_pcb_cut_settings(root, include_image=bool(image_path))

    shape_counter = 1
    layer_counts: dict[str, int] = {}
    cut_counts: dict[str, int] = {}
    for sp in norm_shapes:
        layer_counts[sp.layer] = layer_counts.get(sp.layer, 0) + 1
        cut_indices = map_pcb_layer_to_cut_indices(sp.layer)
        for cut_index in cut_indices:
            add_path_shape(
                root,
                sp,
                cut_index=cut_index,
                xform_x=xform_x,
                xform_y=xform_y,
                vert_id=shape_counter,
                prim_id=shape_counter,
            )
            cut_counts[str(cut_index)] = cut_counts.get(str(cut_index), 0) + 1
            shape_counter += 1

    if image_path:
        image_cut_indices = [IMAGE1_CUT_INDEX, IMAGE2_CUT_INDEX] if duplicate_image_layers else [IMAGE1_CUT_INDEX]
        for image_cut_index in image_cut_indices:
            add_bitmap_shape(
                root,
                image_path=image_path,
                x_center=canvas_w / 2.0,
                y_center=canvas_h / 2.0,
                width_mm=work_w,
                height_mm=work_h,
                cut_index=image_cut_index,
            )
            cut_counts[str(image_cut_index)] = cut_counts.get(str(image_cut_index), 0) + 1

    ET.SubElement(root, "Notes", {"ShowOnLoad": "0", "Notes": "Generated by Universal PCB SVG to LightBurn"})
    indent_xml(root)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))

    report = {
        "input_dxf": str(dxf_path),
        "input_image": str(image_path) if image_path else None,
        "output_lbrn2": str(output_path),
        "physical_size_mm": {"width": work_w, "height": work_h},
        "canvas_size_mm": {"width": canvas_w, "height": canvas_h},
        "placement_mm": {"x": xform_x, "y": xform_y, "center_x": canvas_w / 2.0, "center_y": canvas_h / 2.0},
        "preserve_direction": preserve_direction,
        "duplicate_image_layers": duplicate_image_layers,
        "source_layer_counts": layer_counts,
        "cut_index_counts": cut_counts,
        "layer_mapping": {
            BOARD_OUTLINE_LAYER: [OUTLINE_CHECK_INDEX, BOARD_CUT_INDEX],
            HOLE_LAYER: [HOLE_INDEX],
            SOLDER_LAYER: [SOLDER_PAD_INDEX],
            "unknown": [EXTRA_TRACE_INDEX],
            "bitmap": [IMAGE1_CUT_INDEX, IMAGE2_CUT_INDEX] if image_path and duplicate_image_layers else ([IMAGE1_CUT_INDEX] if image_path else []),
        },
        **info,
    }
    output_path.with_suffix(".report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
