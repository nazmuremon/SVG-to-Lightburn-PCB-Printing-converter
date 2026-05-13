from __future__ import annotations

import argparse
from copy import copy
import json
import logging
import math
import sys
import textwrap
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import ezdxf
from ezdxf import const
from shapely.geometry import GeometryCollection, LineString, MultiPolygon, Point, Polygon
from shapely.ops import polygonize, unary_union
from svgelements import Close, Line, Move, Path as SVGPath, SVG


# Configure logging
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger("lightburn_converter")


DEFAULT_TEMPLATE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<LightBurnProject AppVersion="1.6.03" FormatVersion="1" MaterialHeight="0" MirrorX="False" MirrorY="False">
    <Thumbnail Source=""/>
    <VariableText>
        <Start Value="0"/>
        <End Value="999"/>
        <Current Value="0"/>
        <Increment Value="1"/>
        <AutoAdvance Value="0"/>
    </VariableText>
    <UIPrefs>
        <Optimize_ByLayer Value="0"/>
        <Optimize_ByGroup Value="-1"/>
        <Optimize_ByPriority Value="1"/>
        <Optimize_WhichDirection Value="0"/>
        <Optimize_InnerToOuter Value="1"/>
        <Optimize_ByDirection Value="0"/>
        <Optimize_ReduceTravel Value="1"/>
        <Optimize_HideBacklash Value="0"/>
        <Optimize_ReduceDirChanges Value="0"/>
        <Optimize_ChooseCorners Value="0"/>
        <Optimize_AllowReverse Value="1"/>
        <Optimize_RemoveOverlaps Value="0"/>
        <Optimize_OptimalEntryPoint Value="0"/>
        <Optimize_OverlapDist Value="0.025"/>
    </UIPrefs>
    <CutSetting type="Scan">
        <index Value="0"/>
        <name Value="Reference guide"/>
        <maxPower Value="20"/>
        <maxPower2 Value="20"/>
        <speed Value="100"/>
        <priority Value="5"/>
        <doOutput Value="0"/>
        <hide Value="1"/>
        <tabCount Value="1"/>
        <tabCountMax Value="1"/>
    </CutSetting>
    <CutSetting type="Cut">
        <index Value="2"/>
        <name Value="Outline check"/>
        <minPower Value="5"/>
        <maxPower Value="5"/>
        <maxPower2 Value="20"/>
        <speed Value="1500"/>
        <priority Value="0"/>
        <doOutput Value="0"/>
        <tabCount Value="1"/>
        <tabCountMax Value="1"/>
    </CutSetting>
    <CutSetting type="Cut">
        <index Value="3"/>
        <name Value="Board cut"/>
        <maxPower Value="100"/>
        <maxPower2 Value="20"/>
        <speed Value="1500"/>
        <wobbleEnable Value="1"/>
        <priority Value="3"/>
        <globalRepeat Value="14"/>
        <tabCount Value="1"/>
        <tabCountMax Value="1"/>
    </CutSetting>
    <CutSetting type="Scan">
        <index Value="9"/>
        <name Value="Copper clear"/>
        <maxPower Value="100"/>
        <maxPower2 Value="20"/>
        <speed Value="1500"/>
        <crossHatch Value="1"/>
        <dotWidth Value="0.005"/>
        <interval Value="0.01"/>
        <angle Value="90"/>
        <autoRotate Value="1"/>
        <priority Value="2"/>
        <tabCount Value="1"/>
        <tabCountMax Value="1"/>
    </CutSetting>
    <CutSetting type="Offset">
        <index Value="27"/>
        <name Value="Hole cut"/>
        <minPower Value="2"/>
        <maxPower Value="70"/>
        <maxPower2 Value="20"/>
        <speed Value="500"/>
        <dotWidth Value="0.005"/>
        <useDotCorrection Value="1"/>
        <interval Value="0.01"/>
        <priority Value="1"/>
        <globalRepeat Value="3"/>
        <tabCount Value="1"/>
        <tabCountMax Value="1"/>
    </CutSetting>
    <CutSetting type="Scan">
        <index Value="28"/>
        <name Value="Solder pads"/>
        <minPower Value="5"/>
        <maxPower Value="5"/>
        <maxPower2 Value="20"/>
        <speed Value="1500"/>
        <interval Value="0.01"/>
        <priority Value="1"/>
        <doOutput Value="0"/>
        <tabCount Value="1"/>
        <tabCountMax Value="1"/>
    </CutSetting>
    <CutSetting type="Tool">
        <index Value="30"/>
        <name Value="Hole guide"/>
        <hide Value="0"/>
        <frame Value="0"/>
        <priority Value="4"/>
    </CutSetting>
</LightBurnProject>
"""

REFERENCE_CUT_INDEX = 0
OUTLINE_CHECK_CUT_INDEX = 2
BOARD_CUT_INDEX = 3
COPPER_CUT_INDEX = 9
HOLE_CUT_INDEX = 27
SOLDER_POINTS_CUT_INDEX = 28
HOLE_GUIDE_CUT_INDEX = 30

DXF_VECTOR_LAYER = "VECTOR_ART"
DXF_COPPER_LAYER = "COPPER_TRACE"
DXF_SOLDER_POINTS_LAYER = "SOLDER_PADS"
DXF_HOLE_CUT_LAYER = "HOLE_CUT"
DXF_COPPER_CLEAR_LAYER = "COPPER_CLEAR"
DXF_COPPER_FILL_TRACE_LAYER = "COPPER_FILL_TRACE"
DXF_OUTLINE_CHECK_LAYER = "OUTLINE_CHECK"
DXF_BOARD_CUT_LAYER = "BOARD_CUT"
DXF_DOC_BOUNDS_LAYER = "DOC_BOUNDS"

LIGHTBURN_LAYER_NAME_DEFAULTS = {
    REFERENCE_CUT_INDEX: "Reference guide",
    OUTLINE_CHECK_CUT_INDEX: "Outline check",
    BOARD_CUT_INDEX: "Board cut",
    COPPER_CUT_INDEX: "Copper clear",
    HOLE_CUT_INDEX: "Hole cut",
    SOLDER_POINTS_CUT_INDEX: "Solder pads",
    HOLE_GUIDE_CUT_INDEX: "Hole guide",
}

LIGHTBURN_CUT_SETTING_DEFAULTS = {
    REFERENCE_CUT_INDEX: {
        "type": "Scan",
        "maxPower": "20",
        "maxPower2": "20",
        "speed": "100",
        "priority": "5",
        "doOutput": "0",
        "hide": "1",
        "tabCount": "1",
        "tabCountMax": "1",
    },
    OUTLINE_CHECK_CUT_INDEX: {
        "type": "Cut",
        "minPower": "5",
        "maxPower": "5",
        "maxPower2": "20",
        "speed": "1500",
        "priority": "0",
        "doOutput": "0",
        "tabCount": "1",
        "tabCountMax": "1",
    },
    BOARD_CUT_INDEX: {
        "type": "Cut",
        "maxPower": "100",
        "maxPower2": "20",
        "speed": "1500",
        "wobbleEnable": "1",
        "priority": "3",
        "globalRepeat": "14",
        "tabCount": "1",
        "tabCountMax": "1",
    },
    COPPER_CUT_INDEX: {
        "type": "Scan",
        "maxPower": "100",
        "maxPower2": "20",
        "speed": "1500",
        "crossHatch": "1",
        "dotWidth": "0.005",
        "interval": "0.01",
        "angle": "90",
        "autoRotate": "1",
        "priority": "2",
        "tabCount": "1",
        "tabCountMax": "1",
    },
    HOLE_CUT_INDEX: {
        "type": "Offset",
        "minPower": "2",
        "maxPower": "70",
        "maxPower2": "20",
        "speed": "500",
        "dotWidth": "0.005",
        "useDotCorrection": "1",
        "interval": "0.01",
        "priority": "1",
        "globalRepeat": "3",
        "tabCount": "1",
        "tabCountMax": "1",
    },
    SOLDER_POINTS_CUT_INDEX: {
        "type": "Scan",
        "minPower": "5",
        "maxPower": "5",
        "maxPower2": "20",
        "speed": "1500",
        "interval": "0.01",
        "priority": "1",
        "doOutput": "0",
        "tabCount": "1",
        "tabCountMax": "1",
    },
    HOLE_GUIDE_CUT_INDEX: {
        "type": "Tool",
        "hide": "0",
        "frame": "0",
        "priority": "4",
    },
}

UNIT_TO_MM = {
    "pt": 25.4 / 72.0,
    "px": 25.4 / 96.0,
    "mm": 1.0,
    "cm": 10.0,
    "in": 25.4,
}



def parse_svg_length_mm(value: str | None, default_scale: float) -> float | None:
    if not value:
        return None
    lowered = value.strip().lower()
    for suffix, scale in UNIT_TO_MM.items():
        if lowered.endswith(suffix):
            try:
                return float(lowered[: -len(suffix)]) * scale
            except ValueError:
                return None
    try:
        return float(lowered) * default_scale
    except ValueError:
        return None


@dataclass
class ConverterConfig:
    processing_mode: str = "auto"
    mirror_mode: str = "none"
    unit_mode: str = "auto"
    curve_step_mm: float = 0.15
    hole_pad_max_mm: float = 3.0
    hole_min_mm: float = 0.8
    hole_max_aspect_ratio: float = 1.4
    hole_min_circularity: float = 0.72
    hole_diameter_mm: float = 0.9
    copper_fill_enabled: bool = True
    copper_empty_mode: str = "hatch"
    copper_clearance_mm: float = 0.0
    hatch_min_area_mm2: float = 50.0
    lbrn_margin_mm: float = 5.0
    template_lbrn2: Path | None = None
    target_width_mm: float | None = None
    target_height_mm: float | None = None


@dataclass
class FlatShape:
    source_type: str
    points_svg_mm: list[tuple[float, float]]
    closed: bool
    bbox_svg_mm: tuple[float, float, float, float]
    area_mm2: float
    perimeter_mm: float
    circularity: float
    aspect_ratio: float
    stroke_width_mm: float = 0.0
    has_fill: bool = False
    fill_color: str | None = None
    stroke_color: str | None = None
    element_id: str | None = None
    layer_id: str | None = None
    c_etype: str | None = None
    c_partid: str | None = None
    attached_copper_id: str | None = None

    @property
    def center_svg_mm(self) -> tuple[float, float]:
        min_x, min_y, max_x, max_y = self.bbox_svg_mm
        return ((min_x + max_x) / 2.0, (min_y + max_y) / 2.0)

    @property
    def width_mm(self) -> float:
        return self.bbox_svg_mm[2] - self.bbox_svg_mm[0]

    @property
    def height_mm(self) -> float:
        return self.bbox_svg_mm[3] - self.bbox_svg_mm[1]


@dataclass
class FillRegion:
    exterior_svg_mm: list[tuple[float, float]]
    holes_svg_mm: list[list[tuple[float, float]]]


@dataclass
class PreparedGeometry:
    outline: FlatShape | None
    copper: list[FlatShape]
    copper_trace_shapes: list[FlatShape]
    copper_trace_regions_svg_mm: list[FillRegion]
    solder_pads: list[FlatShape]
    hole_centers_svg_mm: list[tuple[float, float]]
    hole_cut_paths_svg_mm: list[list[tuple[float, float]]]
    scan_fill_regions_svg_mm: list[FillRegion]
    geometry_bbox_svg_mm: tuple[float, float, float, float]
    canvas_bbox_svg_mm: tuple[float, float, float, float]
    detected_mode: str
    manual_copper_traces_svg_mm: list[list[tuple[float, float]]] = field(default_factory=list)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert EasyEDA/Illustrator SVG into a layered DXF and LightBurn-ready LBRN2 project."
    )
    parser.add_argument("--input", type=Path, help="Input SVG file")
    parser.add_argument("--output-dir", type=Path, help="Directory for generated files")
    parser.add_argument("--basename", type=str, help="Override output filename stem")
    parser.add_argument(
        "--processing-mode",
        choices=["auto", "pcb", "generic"],
        default="auto",
        help="Auto-detect PCB-style SVGs or force PCB / generic vector processing.",
    )
    parser.add_argument(
        "--mirror-mode",
        choices=["none", "x", "y", "both"],
        default="none",
        help="Mirror the exported DXF / LightBurn geometry horizontally, vertically, or both.",
    )
    parser.add_argument(
        "--unit-mode",
        choices=["auto", "pt", "px", "mm", "cm", "in"],
        default="auto",
        help="Interpretation for SVG coordinate units. 'auto' assumes Illustrator-style points for unitless files.",
    )
    parser.add_argument("--template-lbrn2", type=Path, help="Optional LightBurn project to reuse cut settings from")
    parser.add_argument("--hole-diameter-mm", type=float, default=0.9, help="Generated drill cut diameter")
    parser.add_argument("--hole-pad-max-mm", type=float, default=3.0, help="Largest pad size still treated as a through-hole candidate")
    parser.add_argument("--hole-min-mm", type=float, default=0.8, help="Ignore smaller circular details when generating drill cuts")
    parser.add_argument("--hole-max-aspect-ratio", type=float, default=1.4, help="Max width/height ratio for hole-pad detection")
    parser.add_argument("--hole-min-circularity", type=float, default=0.72, help="Min circularity for hole-pad detection")
    parser.add_argument("--curve-step-mm", type=float, default=0.15, help="Polyline sampling step for curves")
    parser.add_argument("--disable-copper-fill", action="store_true", help="Do not auto-fill empty PCB space with copper-removal hatch regions")
    parser.add_argument(
        "--copper-empty-mode",
        choices=["hatch", "trace"],
        default="hatch",
        help="How to render empty board copper regions in DXF: hatch fills or trace contours.",
    )
    parser.add_argument("--copper-clearance-mm", type=float, default=0.0, help="Extra keep-out distance around copper when generating empty-space fill")
    parser.add_argument("--hatch-min-area-mm2", type=float, default=50.0, help="Only add DXF hatches for closed copper shapes above this area")
    parser.add_argument("--lbrn-margin-mm", type=float, default=5.0, help="Top-left margin used when placing shapes in LightBurn")
    parser.add_argument("--target-width-mm", type=float, default=None, help="Target width in mm for output (extends corner to corner)")
    parser.add_argument("--target-height-mm", type=float, default=None, help="Target height in mm for output (extends corner to corner)")
    return parser.parse_args()


def determine_scale(svg_path: Path, unit_mode: str) -> float:
    scale_x, scale_y, _ = detect_unit_scale(svg_path, unit_mode)
    if abs(scale_x - scale_y) <= max(scale_x, scale_y) * 0.01:
        return (scale_x + scale_y) / 2.0
    # Legacy callers expect a scalar; prefer x-scale when anisotropic.
    return scale_x


def determine_canvas_bbox(svg_path: Path, scale_to_mm: float, fallback_bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    try:
        root = ET.parse(svg_path).getroot()
    except ET.ParseError:
        return fallback_bbox

    view_box = parse_view_box(root)
    width_mm = parse_svg_length_mm(root.get("width"), scale_to_mm)
    height_mm = parse_svg_length_mm(root.get("height"), scale_to_mm)
    if width_mm is not None and height_mm is not None:
        return (0.0, 0.0, width_mm, height_mm)

    if view_box is not None:
        _, _, width, height = view_box
        return (0.0, 0.0, width * scale_to_mm, height * scale_to_mm)

    return fallback_bbox


def parse_view_box(root: ET.Element) -> tuple[float, float, float, float] | None:
    view_box = root.get("viewBox")
    if not view_box:
        return None
    try:
        min_x, min_y, width, height = [float(part) for part in view_box.replace(",", " ").split()]
    except ValueError:
        return None
    return (min_x, min_y, width, height)


def distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def dedupe_points(points: Iterable[tuple[float, float]], tolerance: float = 1e-6) -> list[tuple[float, float]]:
    cleaned: list[tuple[float, float]] = []
    for point in points:
        if not cleaned or distance(cleaned[-1], point) > tolerance:
            cleaned.append(point)
    return cleaned


def polygon_area(points: list[tuple[float, float]]) -> float:
    total = 0.0
    for index in range(len(points)):
        x1, y1 = points[index]
        x2, y2 = points[(index + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return total / 2.0


def perimeter(points: list[tuple[float, float]], closed: bool) -> float:
    total = 0.0
    count = len(points)
    if count < 2:
        return 0.0
    limit = count if closed else count - 1
    for index in range(limit):
        total += distance(points[index], points[(index + 1) % count])
    return total


def bbox(points: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def sample_curve_points(segment, segments: int) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    for index in range(1, segments + 1):
        point = segment.point(index / segments)
        points.append((float(point.x), float(point.y)))
    return points


def normalize_color(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text or text == "none":
        return None
    return text


def is_white_fill(color: str | None) -> bool:
    return color in {
        "#fff",
        "#ffffff",
        "white",
        "rgb(255,255,255)",
        "rgb(100%,100%,100%)",
    }


def parse_element_stroke_width_mm(values: dict, scale_x_mm: float, scale_y_mm: float) -> float:
    raw_value = values.get("stroke-width")
    if raw_value is None:
        return 0.0
    stroke_scale = (scale_x_mm + scale_y_mm) / 2.0
    parsed = parse_svg_length_mm(str(raw_value), stroke_scale)
    return parsed or 0.0


def flatten_element(element, scale_x_mm: float, scale_y_mm: float, curve_step_mm: float) -> list[FlatShape]:
    # Reify applies any transform matrix into explicit coordinates so downstream
    # geometric measurements always use the transformed shape.
    element_to_use = copy(element)
    if hasattr(element_to_use, "reify"):
        try:
            element_to_use.reify()
        except Exception:
            pass

    path = SVGPath(element_to_use)
    step_scale = max(min(scale_x_mm, scale_y_mm), 1e-9)
    curve_step_units = max(curve_step_mm / step_scale, 0.1)
    shapes: list[FlatShape] = []
    current_points: list[tuple[float, float]] = []
    current_closed = False
    values = getattr(element_to_use, "values", {})
    stroke_width_mm = parse_element_stroke_width_mm(values, scale_x_mm, scale_y_mm)
    fill_color = normalize_color(values.get("fill", getattr(element, "fill", None)))
    stroke_color = normalize_color(values.get("stroke", getattr(element, "stroke", None)))

    def flush() -> None:
        nonlocal current_points, current_closed
        points = dedupe_points(current_points)
        if len(points) < 2:
            current_points = []
            current_closed = False
            return

        if current_closed and distance(points[0], points[-1]) <= 1e-5:
            points = points[:-1]

        if len(points) < 2:
            current_points = []
            current_closed = False
            return

        points_mm = [(x * scale_x_mm, y * scale_y_mm) for x, y in points]
        shape_bbox = bbox(points_mm)
        shape_area = 0.0
        shape_perimeter = perimeter(points_mm, current_closed)
        shape_circularity = 0.0
        if current_closed and len(points_mm) >= 3:
            shape_area = abs(polygon_area(points_mm))
            if shape_perimeter > 0.0:
                shape_circularity = (4.0 * math.pi * shape_area) / (shape_perimeter * shape_perimeter)

        width = max(shape_bbox[2] - shape_bbox[0], 1e-9)
        height = max(shape_bbox[3] - shape_bbox[1], 1e-9)
        shape_aspect_ratio = max(width, height) / min(width, height)

        shapes.append(
            FlatShape(
                source_type=type(element).__name__,
                points_svg_mm=points_mm,
                closed=current_closed,
                bbox_svg_mm=shape_bbox,
                area_mm2=shape_area,
                perimeter_mm=shape_perimeter,
                circularity=shape_circularity,
                aspect_ratio=shape_aspect_ratio,
                stroke_width_mm=stroke_width_mm,
                has_fill=fill_color is not None,
                fill_color=fill_color,
                stroke_color=stroke_color,
                element_id=str(values.get("id")) if values.get("id") is not None else None,
                layer_id=str(values.get("layerid")) if values.get("layerid") is not None else None,
                c_etype=str(values.get("c_etype")) if values.get("c_etype") is not None else None,
                c_partid=str(values.get("c_partid")) if values.get("c_partid") is not None else None,
                attached_copper_id=str(values.get("attachedcopperid")) if values.get("attachedcopperid") is not None else None,
            )
        )
        current_points = []
        current_closed = False

    for segment in path:
        if isinstance(segment, Move):
            flush()
            if getattr(segment, "end", None) is not None:
                current_points = [(float(segment.end.x), float(segment.end.y))]
            continue

        if isinstance(segment, Close):
            if current_points:
                current_points.append(current_points[0])
                current_closed = True
            flush()
            continue

        if not current_points:
            if getattr(segment, "start", None) is not None:
                current_points.append((float(segment.start.x), float(segment.start.y)))

        if isinstance(segment, Line):
            current_points.append((float(segment.end.x), float(segment.end.y)))
            continue

        segment_length = getattr(segment, "length", lambda: 0.0)()
        sample_count = max(4, int(math.ceil(segment_length / curve_step_units)))
        current_points.extend(sample_curve_points(segment, sample_count))

    flush()
    return shapes


def is_skippable_element(element_type: str) -> bool:
    return element_type in {
        "SVG",
        "Group",
        "Defs",
        "Title",
        "Desc",
        "Metadata",
        "Style",
        "Text",
        "TSpan",
        "TextPath",
        "SVGElement",
    }


def build_flat_shape(
    points_svg_mm: list[tuple[float, float]],
    template: FlatShape,
    *,
    source_type: str | None = None,
    closed: bool = True,
    has_fill: bool | None = None,
) -> FlatShape | None:
    cleaned = dedupe_points(points_svg_mm)
    if closed and len(cleaned) >= 2 and distance(cleaned[0], cleaned[-1]) <= 1e-6:
        cleaned = cleaned[:-1]
    if len(cleaned) < (3 if closed else 2):
        return None

    shape_bbox = bbox(cleaned)
    shape_area = abs(polygon_area(cleaned)) if closed and len(cleaned) >= 3 else 0.0
    shape_perimeter = perimeter(cleaned, closed)
    shape_circularity = 0.0
    if closed and shape_area > 0.0 and shape_perimeter > 0.0:
        shape_circularity = (4.0 * math.pi * shape_area) / (shape_perimeter * shape_perimeter)

    width = max(shape_bbox[2] - shape_bbox[0], 1e-9)
    height = max(shape_bbox[3] - shape_bbox[1], 1e-9)
    shape_aspect_ratio = max(width, height) / min(width, height)

    return FlatShape(
        source_type=source_type or template.source_type,
        points_svg_mm=cleaned,
        closed=closed,
        bbox_svg_mm=shape_bbox,
        area_mm2=shape_area,
        perimeter_mm=shape_perimeter,
        circularity=shape_circularity,
        aspect_ratio=shape_aspect_ratio,
        stroke_width_mm=template.stroke_width_mm,
        has_fill=template.has_fill if has_fill is None else has_fill,
        fill_color=template.fill_color,
        stroke_color=template.stroke_color,
        element_id=template.element_id,
        layer_id=template.layer_id,
        c_etype=template.c_etype,
        c_partid=template.c_partid,
        attached_copper_id=template.attached_copper_id,
    )


def points_to_linestring(points_svg_mm: list[tuple[float, float]], closed: bool) -> LineString | None:
    cleaned = dedupe_points(points_svg_mm)
    if closed and cleaned and distance(cleaned[0], cleaned[-1]) > 1e-6:
        cleaned = cleaned + [cleaned[0]]
    if len(cleaned) < 2:
        return None
    return LineString(cleaned)


def shape_to_painted_geometry(shape: FlatShape):
    painted_parts = []

    if shape.closed and shape.has_fill and shape.area_mm2 > 0.0:
        fill_geometry = polygon_from_points(shape.points_svg_mm)
        if fill_geometry is not None:
            painted_parts.append(fill_geometry)

    if shape.stroke_width_mm > 0.0 and shape.perimeter_mm > 0.0:
        line = points_to_linestring(shape.points_svg_mm, shape.closed)
        if line is not None and not line.is_empty:
            painted_parts.append(line.buffer(shape.stroke_width_mm / 2.0, cap_style=1, join_style=1))

    if not painted_parts and shape.closed and shape.area_mm2 > 0.0:
        fallback_geometry = polygon_from_points(shape.points_svg_mm)
        if fallback_geometry is not None:
            painted_parts.append(fallback_geometry)

    if not painted_parts:
        return None

    return unary_union(painted_parts).buffer(0)


def geometry_to_flat_shapes(geometry_obj, template: FlatShape, *, source_type: str | None = None) -> list[FlatShape]:
    shapes: list[FlatShape] = []
    for region in geometry_to_fill_regions(geometry_obj):
        exterior_shape = build_flat_shape(region.exterior_svg_mm, template, source_type=source_type, closed=True, has_fill=True)
        if exterior_shape is not None:
            shapes.append(exterior_shape)
        for hole_points in region.holes_svg_mm:
            hole_shape = build_flat_shape(hole_points, template, source_type=source_type or template.source_type, closed=True, has_fill=True)
            if hole_shape is not None:
                shapes.append(hole_shape)
    return shapes


def polygonized_outline_shape(outline_shapes: list[FlatShape]) -> FlatShape | None:
    if not outline_shapes:
        return None

    linework = []
    for shape in outline_shapes:
        line = points_to_linestring(shape.points_svg_mm, shape.closed)
        if line is not None:
            linework.append(line)

    if not linework:
        return None

    polygons = list(polygonize(unary_union(linework)))
    if not polygons:
        return None

    polygon = max(polygons, key=lambda item: item.area)
    return build_flat_shape(list(polygon.exterior.coords)[:-1], outline_shapes[0], source_type="Outline")


def looks_like_pcb_metadata(shape: FlatShape) -> bool:
    return any(
        value
        for value in (
            shape.layer_id,
            shape.c_etype,
            shape.c_partid,
            shape.attached_copper_id,
        )
    )


def is_visible_nonwhite_shape(shape: FlatShape) -> bool:
    return not (shape.has_fill and is_white_fill(shape.fill_color) and shape.stroke_width_mm <= 0.0)


def find_outline_from_metadata(flat_shapes: list[FlatShape]) -> FlatShape | None:
    outline_shapes = [shape for shape in flat_shapes if shape.layer_id == "10"]
    if not outline_shapes:
        return None

    explicit_closed = [shape for shape in outline_shapes if shape.closed and shape.area_mm2 > 0.1]
    if explicit_closed:
        return max(explicit_closed, key=lambda shape: (shape.area_mm2, shape.perimeter_mm))

    return polygonized_outline_shape(outline_shapes)


def build_render_shapes(shapes: Iterable[FlatShape]) -> list[FlatShape]:
    rendered: list[FlatShape] = []
    seen_signatures: set[tuple[tuple[int, int], ...]] = set()
    for shape in shapes:
        geometry_obj = shape_to_painted_geometry(shape)
        if geometry_obj is None or geometry_obj.is_empty:
            continue
        for rendered_shape in geometry_to_flat_shapes(geometry_obj, shape, source_type=f"Painted{shape.source_type}"):
            signature = tuple(
                (round(x * 1000), round(y * 1000))
                for x, y in rendered_shape.points_svg_mm
            )
            if signature not in seen_signatures:
                seen_signatures.add(signature)
                rendered.append(rendered_shape)
    return rendered


def dedupe_flat_shapes(shapes: Iterable[FlatShape]) -> list[FlatShape]:
    deduped: list[FlatShape] = []
    seen_signatures: set[tuple[tuple[int, int], ...]] = set()
    for shape in shapes:
        signature = tuple(
            (round(x * 1000), round(y * 1000))
            for x, y in shape.points_svg_mm
        )
        if signature not in seen_signatures:
            seen_signatures.add(signature)
            deduped.append(shape)
    return deduped


def find_pad_shape_for_center(
    center_svg_mm: tuple[float, float],
    candidate_shapes: list[FlatShape],
    max_pad_dim_mm: float,
    search_mode: str = "containment",
) -> FlatShape | None:
    """
    Find a pad shape that covers or is near the given center point.
    
    Args:
        center_svg_mm: Hole center coordinate
        candidate_shapes: Shapes to search (copper regions, pads, etc)
        max_pad_dim_mm: Maximum pad dimension to consider
        search_mode: "containment" (strict), "distance" (loose), or "both" (comprehensive)
    
    Returns:
        Best matching shape or None
    """
    point = Point(center_svg_mm)
    matches: list[tuple[float, float, FlatShape]] = []
    
    for shape in candidate_shapes:
        if not shape.closed:
            continue
        if max(shape.width_mm, shape.height_mm) > max_pad_dim_mm:
            continue
            
        geometry_obj = polygon_from_points(shape.points_svg_mm)
        if geometry_obj is None:
            continue
        
        # Strategy 1: Point containment with adaptive buffer
        if search_mode in ("containment", "both"):
            # Buffer scales with shape size: at least 0.1mm, max 10% of smallest dimension
            min_dim = min(shape.width_mm, shape.height_mm)
            buffer_mm = max(0.1, min(min_dim * 0.1, 0.5))
            
            if geometry_obj.buffer(buffer_mm).contains(point):
                matches.append((shape.area_mm2, shape.perimeter_mm, shape))
                if search_mode == "containment":
                    continue
        
        # Strategy 2: Distance-based matching (fallback for adjacent pads)
        if search_mode in ("distance", "both"):
            # Distance from point to polygon boundary
            distance_to_geom = geometry_obj.exterior.distance(point)
            
            # Accept if very close: 0.15-0.3mm threshold depending on shape size
            distance_threshold = min(0.3, max(0.15, shape.area_mm2 * 0.01))
            
            if distance_to_geom <= distance_threshold:
                # Boost score for contained points vs near points
                area_bonus = shape.area_mm2 if geometry_obj.contains(point) else shape.area_mm2 * 1.5
                matches.append((area_bonus, shape.perimeter_mm, shape))
    
    if not matches:
        return None
    
    # Return smallest matching shape (likely the actual pad, not a large copper region)
    matches.sort(key=lambda item: (item[0], item[1]))
    return matches[0][2]


def build_solder_pad_shapes(
    visible_shapes: list[FlatShape],
    copper_shapes: list[FlatShape],
    hole_centers_svg_mm: list[tuple[float, float]],
    fallback_pad_max_mm: float,
) -> list[FlatShape]:
    """
    Build solder pad shapes using multi-stage detection:
    1. Explicit pads marked in SVG metadata
    2. Copper regions containing holes (with enhanced search)
    3. All visible closed shapes near holes (fallback)
    """
    # Stage 1: Explicit pads from metadata
    explicit_pad_sources = [
        shape
        for shape in visible_shapes
        if shape.c_etype == "pad_shell"
    ]
    solder_pads = build_render_shapes(explicit_pad_sources)

    if hole_centers_svg_mm:
        explicit_pad_cover_centers = []
        uncovered_centers: list[tuple[float, float]] = []
        
        # Find which holes are already covered by explicit pads
        for center in hole_centers_svg_mm:
            explicit_pad = find_pad_shape_for_center(
                center, solder_pads, fallback_pad_max_mm * 2.0
            )
            if explicit_pad is not None:
                explicit_pad_cover_centers.append(explicit_pad)
                continue
            uncovered_centers.append(center)

        if uncovered_centers:
            # Stage 2: Search copper regions for uncovered holes
            inferred_pads_copper = []
            still_uncovered = []
            
            for center in uncovered_centers:
                # Broader search in copper: 3x the normal size threshold
                pad = find_pad_shape_for_center(
                    center,
                    copper_shapes,
                    fallback_pad_max_mm * 3.0,  # INCREASED from 1x to 3x
                    search_mode="both"  # Use both containment AND distance
                )
                if pad is not None:
                    inferred_pads_copper.append(pad)
                else:
                    still_uncovered.append(center)
            
            solder_pads.extend(inferred_pads_copper)
            
            # Stage 3: Fallback to all visible shapes (not just copper)
            if still_uncovered:
                inferred_pads_fallback = []
                for center in still_uncovered:
                    # Search ALL closed shapes (pads, rings, etc)
                    pad = find_pad_shape_for_center(
                        center,
                        [s for s in visible_shapes if s.closed],
                        fallback_pad_max_mm * 2.0,
                        search_mode="distance"  # More lenient for fallback
                    )
                    if pad is not None:
                        inferred_pads_fallback.append(pad)
                
                solder_pads.extend(inferred_pads_fallback)
            
            # Add explicit covers last (highest priority)
            solder_pads.extend(explicit_pad_cover_centers)

    return dedupe_flat_shapes(solder_pads)


def detect_unit_scale(svg_path: Path, unit_mode: str) -> tuple[float, float, str]:
    """Detect anisotropic mm/unit scale from SVG metadata and viewBox."""
    if unit_mode != "auto":
        scale = UNIT_TO_MM[unit_mode]
        logger.info(f"Using explicit unit mode '{unit_mode}': {scale:.6f} mm/unit")
        return scale, scale, f"explicit unit_mode='{unit_mode}'"

    try:
        root = ET.parse(svg_path).getroot()
    except ET.ParseError as e:
        logger.warning(f"Failed to parse SVG: {e}; using px fallback (25.4/96 mm/unit)")
        scale = UNIT_TO_MM["px"]
        return scale, scale, "parse_error_px_fallback_96dpi"

    width_attr = root.get("width", "").strip().lower()
    height_attr = root.get("height", "").strip().lower()
    view_box = parse_view_box(root)

    # Highest-confidence path: root physical size + viewBox dimensions.
    width_mm = parse_svg_length_mm(width_attr, 1.0)
    height_mm = parse_svg_length_mm(height_attr, 1.0)
    if view_box is not None:
        _, _, vb_width, vb_height = view_box
        scale_x = (width_mm / vb_width) if (width_mm is not None and abs(vb_width) > 1e-9) else None
        scale_y = (height_mm / vb_height) if (height_mm is not None and abs(vb_height) > 1e-9) else None

        if scale_x is not None and scale_y is not None:
            close_enough = abs(scale_x - scale_y) <= max(scale_x, scale_y) * 0.01
            if close_enough:
                avg = (scale_x + scale_y) / 2.0
                logger.info(
                    "Computed scale_x/scale_y from physical size + viewBox; nearly identical, "
                    f"using unified scale {avg:.6f} mm/unit"
                )
                return avg, avg, "physical_size_plus_viewbox_uniform"
            logger.info(
                "Computed anisotropic scale from physical size + viewBox: "
                f"scale_x={scale_x:.6f}, scale_y={scale_y:.6f} mm/unit"
            )
            return scale_x, scale_y, "physical_size_plus_viewbox_anisotropic"

        if scale_x is not None:
            logger.info("Computed scale from width + viewBox; applying same scale to Y")
            return scale_x, scale_x, "physical_width_plus_viewbox"
        if scale_y is not None:
            logger.info("Computed scale from height + viewBox; applying same scale to X")
            return scale_y, scale_y, "physical_height_plus_viewbox"

    # Explicit non-px units without viewBox still give a direct mm/unit map.
    for suffix, scale_factor in UNIT_TO_MM.items():
        if suffix == "px":
            continue
        if width_attr.endswith(suffix) or height_attr.endswith(suffix):
            logger.info(f"SVG root has physical units ({suffix}): {scale_factor:.6f} mm/unit")
            return scale_factor, scale_factor, f"svg_root_units={suffix}"

    # SVGs that are px-only should use the standard 96-dpi conversion.
    if width_attr.endswith("px") or height_attr.endswith("px"):
        logger.warning("SVG uses px-only units; using fallback 25.4/96 mm/px")
        scale = UNIT_TO_MM["px"]
        return scale, scale, "px_fallback_96dpi"

    # Legacy fallback for otherwise ambiguous files.
    if width_attr or height_attr:
        try:
            float(width_attr.rstrip("abcdefghijklmnopqrstuvwxyz%"))
            logger.info("Unitless root size detected; assuming pt units for compatibility")
            scale = UNIT_TO_MM["pt"]
            return scale, scale, "unitless_assumed_pt"
        except ValueError:
            pass

    logger.warning("Could not determine SVG units; using px fallback (25.4/96 mm/unit)")
    scale = UNIT_TO_MM["px"]
    return scale, scale, "unknown_units_px_fallback_96dpi"


def outline_shape_from_bbox(candidate: FlatShape) -> FlatShape | None:
    return build_flat_shape(rectangle_from_bbox(candidate.bbox_svg_mm), candidate, source_type="OutlineBBox", closed=True, has_fill=True)


def parse_points_attribute(points_attr: str) -> list[tuple[float, float]]:
    raw = points_attr.replace(",", " ").split()
    coords: list[float] = []
    for token in raw:
        try:
            coords.append(float(token))
        except ValueError:
            continue
    points: list[tuple[float, float]] = []
    for index in range(0, len(coords) - 1, 2):
        points.append((coords[index], coords[index + 1]))
    return points


def layer10_raw_bbox_units(svg_path: Path) -> tuple[tuple[float, float, float, float], str, str | None] | None:
    try:
        root = ET.parse(svg_path).getroot()
    except ET.ParseError:
        return None

    best: tuple[float, tuple[float, float, float, float], str, str | None] | None = None
    for el in root.iter():
        attrs = el.attrib
        if attrs.get("layerid") != "10":
            continue
        tag = el.tag.split("}")[-1].lower()
        if tag not in {"polyline", "polygon", "path"}:
            continue

        box: tuple[float, float, float, float] | None = None
        if tag in {"polyline", "polygon"}:
            points = parse_points_attribute(attrs.get("points", ""))
            if len(points) >= 2:
                box = bbox(points)
        elif tag == "path":
            d = attrs.get("d")
            if d:
                try:
                    p = SVGPath(d=d)
                    b = p.bbox()
                    if b is not None:
                        box = (float(b[0]), float(b[1]), float(b[2]), float(b[3]))
                except Exception:
                    box = None

        if box is None:
            continue

        w = box[2] - box[0]
        h = box[3] - box[1]
        area = max(w * h, 0.0)
        if area <= 0.0:
            continue
        candidate = (area, box, tag, attrs.get("id"))
        if best is None or candidate[0] > best[0]:
            best = candidate

    if best is None:
        return None
    return best[1], best[2], best[3]


def layer10_transformed_bbox_units(svg_path: Path, curve_step_units: float) -> tuple[tuple[float, float, float, float], str, str | None] | None:
    svg = SVG.parse(svg_path)
    best: tuple[float, tuple[float, float, float, float], str, str | None] | None = None
    for element in svg.elements():
        values = getattr(element, "values", {})
        if str(values.get("layerid")) != "10":
            continue
        element_type = type(element).__name__.lower()
        if element_type not in {"polyline", "polygon", "path"}:
            continue
        try:
            shapes_units = flatten_element(element, 1.0, 1.0, curve_step_units)
        except (AttributeError, TypeError, ValueError):
            continue

        for shape in shapes_units:
            b = shape.bbox_svg_mm
            w = b[2] - b[0]
            h = b[3] - b[1]
            area = max(w * h, 0.0)
            if area <= 0.0:
                continue
            candidate = (area, b, element_type, str(values.get("id")) if values.get("id") is not None else None)
            if best is None or candidate[0] > best[0]:
                best = candidate

    if best is None:
        return None
    return best[1], best[2], best[3]


def compute_layer10_scale_correction(
    svg_path: Path,
    scale_x: float,
    scale_y: float,
    curve_step_mm: float,
) -> tuple[float, float, str] | None:
    step_scale = max(min(scale_x, scale_y), 1e-9)
    curve_step_units = max(curve_step_mm / step_scale, 0.1)

    raw_info = layer10_raw_bbox_units(svg_path)
    transformed_info = layer10_transformed_bbox_units(svg_path, curve_step_units)
    if raw_info is None or transformed_info is None:
        return None

    raw_bbox, raw_type, raw_id = raw_info
    tx_bbox, tx_type, tx_id = transformed_info

    raw_w = raw_bbox[2] - raw_bbox[0]
    raw_h = raw_bbox[3] - raw_bbox[1]
    tx_w = tx_bbox[2] - tx_bbox[0]
    tx_h = tx_bbox[3] - tx_bbox[1]
    if tx_w <= 1e-9 or tx_h <= 1e-9:
        return None

    corr_x = raw_w / tx_w
    corr_y = raw_h / tx_h
    if corr_x <= 0.0 or corr_y <= 0.0:
        return None

    source = (
        f"layer10_raw_vs_transformed(id_raw={raw_id}, type_raw={raw_type}, "
        f"id_tx={tx_id}, type_tx={tx_type})"
    )
    return corr_x, corr_y, source


def is_outline_excluded_shape(shape: FlatShape) -> bool:
    # Exclude known non-outline PCB features from board-edge detection.
    if shape.c_etype in {"pad_shell", "pad_hole", "hole", "via"}:
        return True
    if shape.source_type in {"Circle", "Ellipse"} and max(shape.width_mm, shape.height_mm) <= 8.0:
        return True
    if shape.circularity >= 0.9 and max(shape.width_mm, shape.height_mm) <= 8.0:
        return True
    # Filled regions are commonly copper pours, logos, or decorative blocks.
    if shape.has_fill and not is_white_fill(shape.fill_color):
        return True
    return False


def is_reliable_closed_outline(shape: FlatShape, content_shapes: list[FlatShape]) -> bool:
    if not shape.closed or shape.area_mm2 <= 1.0:
        return False
    poly = polygon_from_points(shape.points_svg_mm)
    if not isinstance(poly, Polygon) or poly.is_empty:
        return False
    if shape.width_mm <= 5.0 or shape.height_mm <= 5.0:
        return False

    if not content_shapes:
        return True

    contains = 0
    for item in content_shapes:
        cx, cy = item.center_svg_mm
        if poly.buffer(1e-6).contains(Point(cx, cy)):
            contains += 1
    ratio = contains / len(content_shapes)
    return ratio >= 0.7


def find_layer10_outline_from_svg(
    svg_path: Path,
    scale_x: float,
    scale_y: float,
    curve_step_mm: float,
) -> tuple[FlatShape | None, tuple[float, float, float, float] | None, str | None]:
    """Extract the board outline from SVG elements carrying layerid='10'."""
    svg = SVG.parse(svg_path)
    step_scale = max(min(scale_x, scale_y), 1e-9)
    curve_step_units = max(curve_step_mm / step_scale, 0.1)

    best_shape_mm: FlatShape | None = None
    best_bbox_units: tuple[float, float, float, float] | None = None
    best_element_type: str | None = None
    best_area_units = -1.0

    for element in svg.elements():
        values = getattr(element, "values", {})
        if str(values.get("layerid")) != "10":
            continue

        element_type = type(element).__name__.lower()
        if element_type not in {"polyline", "polygon", "path"}:
            continue

        try:
            # Flatten in raw SVG units (scale 1:1) while preserving transforms.
            layer_shapes_units = flatten_element(element, 1.0, 1.0, curve_step_units)
        except (AttributeError, TypeError, ValueError):
            continue

        for shape_units in layer_shapes_units:
            if len(shape_units.points_svg_mm) < 2:
                continue

            bbox_units = shape_units.bbox_svg_mm
            width_units = bbox_units[2] - bbox_units[0]
            height_units = bbox_units[3] - bbox_units[1]
            if width_units <= 0.0 or height_units <= 0.0:
                continue

            points_mm = [(x * scale_x, y * scale_y) for x, y in shape_units.points_svg_mm]
            shape_mm = build_flat_shape(
                points_mm,
                shape_units,
                source_type=type(element).__name__,
                closed=shape_units.closed,
            )
            if shape_mm is None:
                continue

            area_units = width_units * height_units
            if area_units > best_area_units:
                best_area_units = area_units
                best_shape_mm = shape_mm
                best_bbox_units = bbox_units
                best_element_type = element_type

    return best_shape_mm, best_bbox_units, best_element_type


def is_box_like_path(shape: FlatShape) -> bool:
    if len(shape.points_svg_mm) < 4:
        return False

    min_x, min_y, max_x, max_y = shape.bbox_svg_mm
    width = max_x - min_x
    height = max_y - min_y
    if width <= 1e-6 or height <= 1e-6:
        return False

    if shape.closed:
        bbox_area = width * height
        fill_ratio = shape.area_mm2 / max(bbox_area, 1e-9)
        if fill_ratio < 0.85:
            return False

    edge_tol = max(width, height) * 0.02 + 0.02
    on_edge = 0
    for x, y in shape.points_svg_mm:
        if (
            abs(x - min_x) <= edge_tol
            or abs(x - max_x) <= edge_tol
            or abs(y - min_y) <= edge_tol
            or abs(y - max_y) <= edge_tol
        ):
            on_edge += 1
    return (on_edge / max(len(shape.points_svg_mm), 1)) >= 0.9


def find_board_outline_shape(flat_shapes: list[FlatShape]) -> FlatShape | None:
    """Find board outline from metadata first, then outer closed contour fallback."""
    visible_shapes = [s for s in flat_shapes if is_visible_nonwhite_shape(s)]
    content_shapes = [
        s
        for s in visible_shapes
        if not is_outline_excluded_shape(s)
    ]

    outline_candidates = [
        s
        for s in visible_shapes
        if s.closed and s.area_mm2 > 0.1 and not is_outline_excluded_shape(s)
    ]

    # Prefer metadata/layer-based outline first, but only if reliable.
    layer10_shapes = [s for s in visible_shapes if s.layer_id == "10"]
    reliable_layer10_closed = [s for s in layer10_shapes if is_reliable_closed_outline(s, content_shapes)]
    if reliable_layer10_closed:
        best = max(reliable_layer10_closed, key=lambda s: (s.area_mm2, s.perimeter_mm))
        logger.info(
            "Outline source: layerid=10 closed reliable "
            f"(id={best.element_id}, layerid={best.layer_id})"
        )
        return best

    metadata_outline = find_outline_from_metadata(visible_shapes)
    if metadata_outline is not None and is_reliable_closed_outline(metadata_outline, content_shapes):
        logger.info(
            "Outline source: metadata polygonized reliable "
            f"(id={metadata_outline.element_id}, layerid={metadata_outline.layer_id})"
        )
        return metadata_outline

    # Fallback to best outer closed contour that encloses PCB content.
    if outline_candidates:
        content_points = [shape.center_svg_mm for shape in content_shapes]
        geometry_bbox = bbox([p for s in visible_shapes for p in s.points_svg_mm])
        candidate = find_outline_candidate(outline_candidates, geometry_bbox, content_points)
        if candidate is not None:
            if layer10_shapes:
                layer10_bbox = bbox([p for s in layer10_shapes for p in s.points_svg_mm])
                layer10_area = max((layer10_bbox[2] - layer10_bbox[0]) * (layer10_bbox[3] - layer10_bbox[1]), 1e-9)
                candidate_area = max(
                    (candidate.bbox_svg_mm[2] - candidate.bbox_svg_mm[0])
                    * (candidate.bbox_svg_mm[3] - candidate.bbox_svg_mm[1]),
                    0.0,
                )
                if candidate_area < layer10_area * 0.8:
                    candidate = None
            if candidate is None:
                pass
            else:
                logger.info(
                    "Outline source: outer closed contour fallback "
                    f"(id={candidate.element_id}, layerid={candidate.layer_id})"
                )
                return candidate

    # Last-resort recovery from layerid=10 bounding rectangle only if no better outline exists.
    if layer10_shapes:
        best_layer10 = max(layer10_shapes, key=lambda s: (s.width_mm * s.height_mm, s.perimeter_mm))
        outline_from_bbox = outline_shape_from_bbox(best_layer10)
        if outline_from_bbox is not None and is_reliable_closed_outline(outline_from_bbox, content_shapes):
            logger.warning(
                "Outline source: layerid=10 bbox recovery (last resort) "
                f"(id={best_layer10.element_id}, layerid={best_layer10.layer_id})"
            )
            return outline_from_bbox

    logger.error("No reliable board outline found after metadata and contour fallback")
    return None


def _extract_copper_layer(
    svg_path: Path, scale_x: float, scale_y: float, curve_step_mm: float
) -> list[FlatShape]:
    """Extract copper geometry from Layer 2 (SVG layerid='2')."""
    try:
        svg = SVG.parse(svg_path)
        copper_shapes: list[FlatShape] = []
        
        for element in svg.elements():
            element_type = type(element).__name__
            if is_skippable_element(element_type):
                continue
            
            # Check layer ID
            values = getattr(element, "values", {})
            layer_id = str(values.get("layerid", "")).strip()
            
            if layer_id != "2":
                continue
            
            try:
                flat_shapes = flatten_element(element, scale_x, scale_y, curve_step_mm)
                copper_shapes.extend(flat_shapes)
            except (AttributeError, TypeError, ValueError):
                continue
        
        logger.info(f"Layer 2 (copper): {len(copper_shapes)} shapes extracted")
        return copper_shapes
    except Exception as e:
        logger.warning(f"Failed to extract copper layer: {e}")
        return []


def _extract_outline_layer(
    svg_path: Path, scale_x: float, scale_y: float, curve_step_mm: float
) -> list[FlatShape]:
    """Extract board outline from Layer 10 (SVG layerid='10')."""
    try:
        svg = SVG.parse(svg_path)
        outline_shapes: list[FlatShape] = []
        
        for element in svg.elements():
            element_type = type(element).__name__
            if is_skippable_element(element_type):
                continue
            
            # Check layer ID
            values = getattr(element, "values", {})
            layer_id = str(values.get("layerid", "")).strip()
            
            if layer_id != "10":
                continue
            
            try:
                flat_shapes = flatten_element(element, scale_x, scale_y, curve_step_mm)
                outline_shapes.extend(flat_shapes)
            except (AttributeError, TypeError, ValueError):
                continue
        
        logger.info(f"Layer 10 (outline): {len(outline_shapes)} shapes extracted")
        return outline_shapes
    except Exception as e:
        logger.warning(f"Failed to extract outline layer: {e}")
        return []


def _extract_holes_layer(
    svg_path: Path, scale_x: float, scale_y: float, curve_step_mm: float
) -> list[FlatShape]:
    """Extract holes/drills from Layer 11 (SVG layerid='11')."""
    try:
        svg = SVG.parse(svg_path)
        holes_shapes: list[FlatShape] = []
        
        for element in svg.elements():
            element_type = type(element).__name__
            if is_skippable_element(element_type):
                continue
            
            # Check layer ID
            values = getattr(element, "values", {})
            layer_id = str(values.get("layerid", "")).strip()
            
            if layer_id != "11":
                continue
            
            try:
                flat_shapes = flatten_element(element, scale_x, scale_y, curve_step_mm)
                holes_shapes.extend(flat_shapes)
            except (AttributeError, TypeError, ValueError):
                continue
        
        logger.info(f"Layer 11 (holes): {len(holes_shapes)} shapes extracted")
        return holes_shapes
    except Exception as e:
        logger.warning(f"Failed to extract holes layer: {e}")
        return []


def classify_geometry(svg_path: Path, config: ConverterConfig) -> PreparedGeometry:
    scale_x, scale_y, unit_source = detect_unit_scale(svg_path, config.unit_mode)
    correction = compute_layer10_scale_correction(svg_path, scale_x, scale_y, config.curve_step_mm)
    if correction is not None:
        corr_x, corr_y, corr_source = correction
        if abs(corr_x - 1.0) > 0.01 or abs(corr_y - 1.0) > 0.01:
            logger.warning(
                "Applying layerid=10 size correction: corr_x=%.6f, corr_y=%.6f (%s)",
                corr_x,
                corr_y,
                corr_source,
            )
            scale_x *= corr_x
            scale_y *= corr_y

    scalar_scale = (scale_x + scale_y) / 2.0
    svg = SVG.parse(svg_path)

    flat_shapes: list[FlatShape] = []
    for element in svg.elements():
        element_type = type(element).__name__
        if is_skippable_element(element_type):
            continue
        try:
            flat_shapes.extend(flatten_element(element, scale_x, scale_y, config.curve_step_mm))
        except (AttributeError, TypeError, ValueError):
            continue

    if not flat_shapes:
        raise ValueError("No drawable geometry was found in the SVG.")

    logger.info(f"Unit detection: {unit_source}")
    logger.info(f"scale_x={scale_x:.6f} mm/unit, scale_y={scale_y:.6f} mm/unit")

    visible_shapes = [shape for shape in flat_shapes if is_visible_nonwhite_shape(shape)]
    closed_shapes = [shape for shape in visible_shapes if shape.closed and shape.area_mm2 > 0.1]
    all_points = [point for shape in visible_shapes for point in shape.points_svg_mm]
    geometry_bbox = bbox(all_points)
    canvas_bbox = determine_canvas_bbox(svg_path, scalar_scale, geometry_bbox)
    
    detected_board_outline, outline_bbox_units, outline_element_type = find_layer10_outline_from_svg(
        svg_path,
        scale_x,
        scale_y,
        config.curve_step_mm,
    )
    if detected_board_outline is not None and outline_bbox_units is not None:
        logger.info(f"Outline element type: {outline_element_type}")
        logger.info(
            "Outline bbox (SVG units): "
            f"min=({outline_bbox_units[0]:.3f}, {outline_bbox_units[1]:.3f}) "
            f"max=({outline_bbox_units[2]:.3f}, {outline_bbox_units[3]:.3f})"
        )
        if not detected_board_outline.closed:
            recovered = outline_shape_from_bbox(detected_board_outline)
            if recovered is not None:
                logger.warning("layerid=10 outline is open; using controlled bbox recovery")
                detected_board_outline = recovered

    if detected_board_outline is None:
        logger.warning("No reliable layerid=10 outline found; using controlled fallback contour detection")
        detected_board_outline = find_board_outline_shape(flat_shapes)

    if detected_board_outline is None:
        raise ValueError("No reliable PCB board outline found (layerid=10 missing/invalid and fallback failed).")

    outline_bbox = detected_board_outline.bbox_svg_mm
    outline_width = outline_bbox[2] - outline_bbox[0]
    outline_height = outline_bbox[3] - outline_bbox[1]
    logger.info(
        "Board outline bbox (mm): "
        f"min=({outline_bbox[0]:.3f}, {outline_bbox[1]:.3f}) "
        f"max=({outline_bbox[2]:.3f}, {outline_bbox[3]:.3f})"
    )
    logger.info(
        "pcb_width_mm=%.3f, pcb_height_mm=%.3f, outline_id=%s, outline_layer=%s",
        outline_width,
        outline_height,
        detected_board_outline.element_id,
        detected_board_outline.layer_id,
    )

    # For PCB exports, use board outline bounds as the canonical export canvas.
    canvas_bbox = outline_bbox
    canvas_width = max(canvas_bbox[2] - canvas_bbox[0], 1e-9)
    canvas_height = max(canvas_bbox[3] - canvas_bbox[1], 1e-9)
    dynamic_hole_pad_max_mm = max(config.hole_pad_max_mm, min(canvas_width, canvas_height) * 0.04)
    metadata_outline = find_outline_from_metadata(visible_shapes)

    hole_centers: list[tuple[float, float]] = []
    explicit_holes = [shape for shape in visible_shapes if shape.c_etype == "pad_hole"]
    for shape in explicit_holes:
        hole_centers.append(shape.center_svg_mm)

    for shape in visible_shapes:
        if shape.c_etype == "pad_hole":
            continue
        max_dim = max(shape.width_mm, shape.height_mm)
        min_dim = min(shape.width_mm, shape.height_mm)
        is_hole_candidate = (
            shape.closed
            and shape.area_mm2 > 0.1
            and max_dim <= dynamic_hole_pad_max_mm
            and min_dim >= config.hole_min_mm
            and shape.aspect_ratio <= config.hole_max_aspect_ratio
            and (
                shape.source_type in {"Circle", "Ellipse"}
                or shape.circularity >= max(config.hole_min_circularity, 0.88)
            )
        )
        if is_hole_candidate:
            hole_centers.append(shape.center_svg_mm)

    deduped_hole_centers: list[tuple[float, float]] = []
    for center in hole_centers:
        if not any(distance(center, existing) <= 0.05 for existing in deduped_hole_centers):
            deduped_hole_centers.append(center)

    outline = detected_board_outline if detected_board_outline is not None else metadata_outline
    has_pcb_metadata = any(looks_like_pcb_metadata(shape) for shape in visible_shapes)
    detected_mode = detect_processing_mode(
        config.processing_mode,
        closed_shapes,
        outline,
        deduped_hole_centers,
        canvas_bbox,
        has_pcb_metadata,
    )

    if detected_mode == "pcb" and has_pcb_metadata:
        copper_source_shapes = [
            shape
            for shape in visible_shapes
            if shape is not outline
            and shape.c_etype != "pad_hole"
        ]
        # Keep the same copper trace recall as generic mode: do not drop pad_shell
        # objects here, because EasyEDA can encode valid short/attached traces with
        # this metadata in some boards.
        copper_trace_source_shapes = list(copper_source_shapes)
    else:
        copper_source_shapes = [
            shape
            for shape in visible_shapes
            if shape is not outline
        ]
        copper_trace_source_shapes = list(copper_source_shapes)

    copper = build_render_shapes(copper_source_shapes)
    copper_trace_shapes = build_render_shapes(copper_trace_source_shapes)
    solder_pad_max_mm = max(dynamic_hole_pad_max_mm * 1.75, config.hole_diameter_mm * 3.5)
    solder_pads = (
        build_solder_pad_shapes(visible_shapes, copper, deduped_hole_centers, solder_pad_max_mm)
        if detected_mode == "pcb"
        else []
    )

    if detected_mode == "pcb" and solder_pads:
        # Keep raw copper paths intact for fallback fidelity; apply solder-pad
        # closure on the trace set used for optional region merging.
        copper_trace_shapes = close_copper_trace_at_solder_pads(copper_trace_shapes, solder_pads)

    if detected_mode == "pcb" and outline is not None:
        geometry_bbox = outline.bbox_svg_mm
    elif copper:
        geometry_bbox = bbox([point for shape in copper for point in shape.points_svg_mm])

    hole_cut_paths = [build_circle(center, config.hole_diameter_mm / 2.0) for center in deduped_hole_centers] if detected_mode == "pcb" else []
    scan_fill_regions = (
        build_scan_fill_regions(outline, copper, solder_pads, config.copper_clearance_mm)
        if detected_mode == "pcb" and outline is not None and config.copper_fill_enabled
        else []
    )
    copper_trace_regions = (
        build_copper_trace_regions(copper_trace_shapes, solder_pads)
        if detected_mode == "pcb"
        else []
    )

    return PreparedGeometry(
        outline=outline,
        copper=copper,
        copper_trace_shapes=copper_trace_shapes,
        copper_trace_regions_svg_mm=copper_trace_regions,
        solder_pads=solder_pads,
        hole_centers_svg_mm=deduped_hole_centers if detected_mode == "pcb" else [],
        hole_cut_paths_svg_mm=hole_cut_paths,
        scan_fill_regions_svg_mm=scan_fill_regions,
        geometry_bbox_svg_mm=geometry_bbox,
        canvas_bbox_svg_mm=canvas_bbox,
        detected_mode=detected_mode,
    )


def build_circle(center: tuple[float, float], radius_mm: float, segments: int = 48) -> list[tuple[float, float]]:
    cx, cy = center
    points: list[tuple[float, float]] = []
    for index in range(segments):
        angle = (2.0 * math.pi * index) / segments
        points.append((cx + radius_mm * math.cos(angle), cy + radius_mm * math.sin(angle)))
    return points


def apply_target_dimensions(
    geometry: PreparedGeometry,
    target_width_mm: float | None,
    target_height_mm: float | None,
) -> PreparedGeometry:
    """
    Apply target dimensions to the geometry, scaling and extending the canvas.
    
    When target dimensions are specified, the geometry is scaled to fit and the
    canvas is extended to match the target dimensions exactly.
    """
    if target_width_mm is None and target_height_mm is None:
        return geometry
    
    current_bbox = geometry.canvas_bbox_svg_mm
    current_width = current_bbox[2] - current_bbox[0]
    current_height = current_bbox[3] - current_bbox[1]
    
    # Determine target dimensions (use current if not specified)
    target_w = target_width_mm if target_width_mm is not None else current_width
    target_h = target_height_mm if target_height_mm is not None else current_height
    
    if target_w <= 0 or target_h <= 0:
        return geometry
    
    # Calculate scale factor (use smaller scale to fit both dimensions)
    scale_x = target_w / current_width if current_width > 0 else 1.0
    scale_y = target_h / current_height if current_height > 0 else 1.0
    scale = min(scale_x, scale_y)
    
    # Scale and center geometry
    def scale_points(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [(x * scale, y * scale) for x, y in points]
    
    def scale_shape(shape: FlatShape) -> FlatShape:
        return FlatShape(
            source_type=shape.source_type,
            points_svg_mm=scale_points(shape.points_svg_mm),
            closed=shape.closed,
            bbox_svg_mm=(
                shape.bbox_svg_mm[0] * scale,
                shape.bbox_svg_mm[1] * scale,
                shape.bbox_svg_mm[2] * scale,
                shape.bbox_svg_mm[3] * scale,
            ),
            area_mm2=shape.area_mm2 * scale * scale,
            perimeter_mm=shape.perimeter_mm * scale,
            circularity=shape.circularity,
            aspect_ratio=shape.aspect_ratio,
            stroke_width_mm=shape.stroke_width_mm * scale,
            has_fill=shape.has_fill,
            fill_color=shape.fill_color,
            stroke_color=shape.stroke_color,
            element_id=shape.element_id,
            layer_id=shape.layer_id,
            c_etype=shape.c_etype,
            c_partid=shape.c_partid,
            attached_copper_id=shape.attached_copper_id,
        )
    
    def scale_fill_region(region: FillRegion) -> FillRegion:
        return FillRegion(
            exterior_svg_mm=scale_points(region.exterior_svg_mm),
            holes_svg_mm=[scale_points(hole) for hole in region.holes_svg_mm],
        )
    
    # Scale geometry elements
    scaled_outline = scale_shape(geometry.outline) if geometry.outline else None
    scaled_copper = [scale_shape(s) for s in geometry.copper]
    scaled_copper_trace_shapes = [scale_shape(s) for s in geometry.copper_trace_shapes]
    scaled_copper_trace_regions = [scale_fill_region(r) for r in geometry.copper_trace_regions_svg_mm]
    scaled_solder_pads = [scale_shape(s) for s in geometry.solder_pads]
    scaled_hole_centers = [(x * scale, y * scale) for x, y in geometry.hole_centers_svg_mm]
    scaled_hole_cut_paths = [scale_points(path) for path in geometry.hole_cut_paths_svg_mm]
    scaled_scan_fill_regions = [scale_fill_region(r) for r in geometry.scan_fill_regions_svg_mm]
    
    # Calculate new bounding boxes
    scaled_geometry_bbox = (
        geometry.geometry_bbox_svg_mm[0] * scale,
        geometry.geometry_bbox_svg_mm[1] * scale,
        geometry.geometry_bbox_svg_mm[2] * scale,
        geometry.geometry_bbox_svg_mm[3] * scale,
    )
    
    # Create new canvas bbox with target dimensions
    new_canvas_bbox = (0.0, 0.0, target_w, target_h)
    
    return PreparedGeometry(
        outline=scaled_outline,
        copper=scaled_copper,
        copper_trace_shapes=scaled_copper_trace_shapes,
        copper_trace_regions_svg_mm=scaled_copper_trace_regions,
        solder_pads=scaled_solder_pads,
        hole_centers_svg_mm=scaled_hole_centers,
        hole_cut_paths_svg_mm=scaled_hole_cut_paths,
        scan_fill_regions_svg_mm=scaled_scan_fill_regions,
        geometry_bbox_svg_mm=scaled_geometry_bbox,
        canvas_bbox_svg_mm=new_canvas_bbox,
        detected_mode=geometry.detected_mode,
    )


def build_solder_pad_paths(solder_pads: list[FlatShape]) -> list[list[tuple[float, float]]]:
    """Build solder pad paths with union: merge touching/overlapping pads into one."""
    # First merge all overlapping/touching pads using union
    solder_pad_union = build_closed_shape_union(solder_pads)
    
    # Convert the union back to paths
    if solder_pad_union is None or solder_pad_union.is_empty:
        return []
    
    # Get fill regions (which have the union applied)
    regions = geometry_to_fill_regions(solder_pad_union)
    
    # Extract exterior paths from each region (merged shapes)
    paths = []
    for region in regions:
        if len(region.exterior_svg_mm) >= 3:
            paths.append(region.exterior_svg_mm)
    
    return paths


def build_closed_shape_union(shapes: Iterable[FlatShape]):
    geometries = []
    for shape in shapes:
        if not shape.closed:
            continue
        geometry_obj = polygon_from_points(shape.points_svg_mm)
        if geometry_obj is None or geometry_obj.is_empty:
            continue
        geometries.append(geometry_obj)
    if not geometries:
        return None
    return unary_union(geometries).buffer(0)


def build_solder_pad_fill_regions(solder_pads: list[FlatShape]) -> list[FillRegion]:
    solder_pad_union = build_closed_shape_union(solder_pads)
    return geometry_to_fill_regions(solder_pad_union)


def close_copper_trace_at_solder_pads(
    copper_trace_shapes: list[FlatShape],
    solder_pads: list[FlatShape],
    *,
    max_area_loss_ratio: float = 0.90,
) -> list[FlatShape]:
    """
    COPPER TRACE WRAPPING LOGIC: Make copper traces wrap around solder pads.
    
    This implements the core wrapping behavior for ALL trace sizes:
    1. When a copper trace meets a solder pad, the trace wraps around it
    2. No copper cuts through pads - all pad area is preserved
    3. Traces that stop near pads (within 0.5mm) are bridged to connect
    4. Overlapping traces are clipped to follow pad boundaries exactly
    5. Works for small AND large traces
    
    For traces that already intersect pads, overlap is removed so the final
    copper boundary follows the pad edge exactly. For traces that stop within a
    small tolerance, a minimal bridge is added to reach the pad boundary before
    subtracting pad area.
    """
    if not solder_pads:
        return copper_trace_shapes

    solder_union = build_closed_shape_union(solder_pads)
    if solder_union is None or solder_union.is_empty:
        return copper_trace_shapes

    solder_union = solder_union.buffer(0)
    modified_traces: list[FlatShape] = []
    snap_distance_mm = 0.5  # Increased from 0.2 to catch more near-traces

    for copper_shape in copper_trace_shapes:
        if not copper_shape.closed:
            modified_traces.append(copper_shape)
            continue

        copper_geom = polygon_from_points(copper_shape.points_svg_mm)
        if copper_geom is None or copper_geom.is_empty:
            modified_traces.append(copper_shape)
            continue

        working_geom = copper_geom.buffer(0)
        gap_to_pad = working_geom.distance(solder_union)
        needs_closure = working_geom.intersects(solder_union) or (0.0 < gap_to_pad <= snap_distance_mm)
        if not needs_closure:
            modified_traces.append(copper_shape)
            continue

        if 0.0 < gap_to_pad <= snap_distance_mm:
            # Extend only enough to bridge tiny gaps up to the solder pad edge.
            expand_by = gap_to_pad + 1e-4
            expanded_trace = working_geom.buffer(expand_by, join_style=2).buffer(0)
            bridge_region = (
                expanded_trace
                .intersection(solder_union.buffer(expand_by, join_style=2))
                .difference(solder_union)
                .difference(working_geom)
                .buffer(0)
            )
            if not bridge_region.is_empty:
                working_geom = unary_union([working_geom, bridge_region]).buffer(0)

        clipped_trace = working_geom.difference(solder_union).buffer(0)
        if clipped_trace.is_empty:
            continue

        if working_geom.area > 0.0:
            removed_ratio = 1.0 - (clipped_trace.area / working_geom.area)
            # Allow wrapping for all traces (even if large area is removed by pad)
            # Only reject if the removed area is EXTREMELY excessive (>90%)
            # This ensures small traces wrap just as well as large ones
            if removed_ratio > max_area_loss_ratio:
                modified_traces.append(copper_shape)
                continue

        rebuilt = geometry_to_flat_shapes(clipped_trace, copper_shape, source_type=copper_shape.source_type)
        if rebuilt:
            modified_traces.extend(rebuilt)
        else:
            modified_traces.append(copper_shape)

    return dedupe_flat_shapes(modified_traces)


def build_copper_trace_regions(
    copper_trace_shapes: list[FlatShape],
    solder_pads: list[FlatShape],
) -> list[FillRegion]:
    """
    Build copper trace regions: unions overlapping/adjacent copper traces into unified shapes.
    When multiple copper trace paths cross or touch each other, they merge into a single unified path.
    Algorithm: unary_union combines geometry outlines and removes intersecting interior lines.
    """
    copper_geometries = []

    for shape in copper_trace_shapes:
        if not shape.closed:
            continue
        geometry_obj = polygon_from_points(shape.points_svg_mm)
        if geometry_obj is None or geometry_obj.is_empty:
            continue
        copper_geometries.append(geometry_obj.buffer(0))

    if not copper_geometries:
        return []

    # Union all copper geometries: merges overlapping/adjacent traces into single shapes
    # unary_union combines all outlines and removes any intersecting interior lines
    combined_geometry = unary_union(copper_geometries).buffer(0)
    
    # Remove solder pad areas from copper traces
    solder_union = build_closed_shape_union(solder_pads)
    if solder_union is not None and not solder_union.is_empty:
        combined_geometry = combined_geometry.difference(solder_union).buffer(0)

    # Convert unified geometry to fill regions (each region is now a merged shape)
    fill_regions = geometry_to_fill_regions(combined_geometry)
    return dedupe_fill_regions(fill_regions)


def should_fallback_to_raw_copper_paths(
    copper_trace_shapes: list[FlatShape],
    copper_trace_regions: list[FillRegion],
) -> bool:
    if not copper_trace_shapes:
        return False
    if not copper_trace_regions:
        return True

    input_copper_area = 0.0
    for shape in copper_trace_shapes:
        if shape.closed and shape.area_mm2 > 0.0:
            input_copper_area += shape.area_mm2

    output_copper_area = 0.0
    for region in copper_trace_regions:
        if len(region.exterior_svg_mm) < 3:
            continue
        region_polygon = Polygon(region.exterior_svg_mm, region.holes_svg_mm)
        if not region_polygon.is_valid:
            region_polygon = region_polygon.buffer(0)
        if region_polygon.is_empty:
            continue
        output_copper_area += region_polygon.area

    if input_copper_area > 0.0:
        area_loss_ratio = 1.0 - (output_copper_area / input_copper_area)
        if area_loss_ratio > 0.2:
            return True

    return len(copper_trace_shapes) >= 40 and len(copper_trace_regions) <= max(2, len(copper_trace_shapes) // 25)


def dedupe_fill_regions(regions: Iterable[FillRegion]) -> list[FillRegion]:
    deduped: list[FillRegion] = []
    seen_signatures: set[tuple[tuple[tuple[int, int], ...], tuple[tuple[tuple[int, int], ...], ...]]] = set()
    for region in regions:
        exterior_signature = tuple(
            (round(x * 1000), round(y * 1000))
            for x, y in region.exterior_svg_mm
        )
        holes_signature = tuple(
            tuple((round(x * 1000), round(y * 1000)) for x, y in hole)
            for hole in region.holes_svg_mm
        )
        signature = (exterior_signature, holes_signature)
        if signature in seen_signatures:
            continue
        seen_signatures.add(signature)
        deduped.append(region)
    return deduped


def build_copper_trace_paths(
    copper_trace_shapes: list[FlatShape],
    copper_trace_regions_svg_mm: list[FillRegion],
) -> list[tuple[list[tuple[float, float]], bool]]:
    if copper_trace_shapes:
        return [(shape.points_svg_mm, shape.closed) for shape in copper_trace_shapes]
    if copper_trace_regions_svg_mm:
        paths: list[tuple[list[tuple[float, float]], bool]] = []
        for region in copper_trace_regions_svg_mm:
            paths.append((region.exterior_svg_mm, True))
            for hole_points in region.holes_svg_mm:
                paths.append((hole_points, True))
        return paths
    return []


def get_primary_dxf_layer_name(detected_mode: str) -> str:
    return DXF_COPPER_LAYER if detected_mode == "pcb" else DXF_VECTOR_LAYER


def normalized_closed_points(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    cleaned = dedupe_points(points)
    if len(cleaned) >= 2 and distance(cleaned[0], cleaned[-1]) <= 1e-6:
        cleaned = cleaned[:-1]
    return cleaned


def polygon_from_points(points: list[tuple[float, float]]) -> Polygon | MultiPolygon | GeometryCollection | None:
    cleaned = normalized_closed_points(points)
    if len(cleaned) < 3:
        return None
    polygon = Polygon(cleaned)
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
    if polygon.is_empty:
        return None
    return polygon


def geometry_to_fill_regions(geometry_obj) -> list[FillRegion]:
    if geometry_obj is None or geometry_obj.is_empty:
        return []
    if isinstance(geometry_obj, Polygon):
        return [
            FillRegion(
                exterior_svg_mm=[(float(x), float(y)) for x, y in list(geometry_obj.exterior.coords)[:-1]],
                holes_svg_mm=[
                    [(float(x), float(y)) for x, y in list(interior.coords)[:-1]]
                    for interior in geometry_obj.interiors
                ],
            )
        ]
    if isinstance(geometry_obj, (MultiPolygon, GeometryCollection)):
        regions: list[FillRegion] = []
        for sub_geometry in geometry_obj.geoms:
            regions.extend(geometry_to_fill_regions(sub_geometry))
        return regions
    return []


def build_scan_fill_regions(
    outline: FlatShape,
    copper: list[FlatShape],
    solder_pads: list[FlatShape],
    clearance_mm: float,
) -> list[FillRegion]:
    outline_geometry = polygon_from_points(outline.points_svg_mm)
    if outline_geometry is None:
        return []

    copper_geometries = []
    for shape in list(copper) + list(solder_pads):
        if not shape.closed:
            continue
        geometry_obj = polygon_from_points(shape.points_svg_mm)
        if geometry_obj is not None:
            copper_geometries.append(geometry_obj)

    if not copper_geometries:
        return geometry_to_fill_regions(outline_geometry)

    copper_union = unary_union(copper_geometries)
    if clearance_mm > 0.0:
        copper_union = copper_union.buffer(clearance_mm, join_style=2).buffer(0)
    inverse = outline_geometry.difference(copper_union).buffer(0)
    return geometry_to_fill_regions(inverse)


def find_outline_candidate(
    closed_shapes: list[FlatShape],
    canvas_bbox: tuple[float, float, float, float],
    content_points: list[tuple[float, float]] | None = None,
) -> FlatShape | None:
    if not closed_shapes:
        return None

    shape_polygons: list[tuple[FlatShape, Polygon]] = []
    for shape in closed_shapes:
        poly = polygon_from_points(shape.points_svg_mm)
        if isinstance(poly, Polygon) and not poly.is_empty:
            shape_polygons.append((shape, poly))

    if not shape_polygons:
        return None

    canvas_area = max((canvas_bbox[2] - canvas_bbox[0]) * (canvas_bbox[3] - canvas_bbox[1]), 1e-9)

    def score(item: tuple[FlatShape, Polygon]) -> tuple[float, float, float, float, float]:
        shape, poly = item
        contains_count = 0
        for other_shape, other_poly in shape_polygons:
            if other_shape is shape:
                continue
            if poly.buffer(1e-6).contains(other_poly.representative_point()):
                contains_count += 1

        encloses_ratio = 0.0
        if content_points:
            inside = 0
            for px, py in content_points:
                if poly.buffer(1e-6).contains(Point(px, py)):
                    inside += 1
            encloses_ratio = inside / max(len(content_points), 1)

        shape_bbox = shape.bbox_svg_mm
        bbox_area = max((shape_bbox[2] - shape_bbox[0]) * (shape_bbox[3] - shape_bbox[1]), 0.0)
        canvas_coverage = bbox_area / canvas_area
        # Prefer contours that enclose PCB content and sit outermost.
        return (encloses_ratio, float(contains_count), canvas_coverage, shape.area_mm2, shape.perimeter_mm)

    return max(shape_polygons, key=score)[0]


def detect_processing_mode(
    requested_mode: str,
    closed_shapes: list[FlatShape],
    outline_candidate: FlatShape | None,
    hole_centers: list[tuple[float, float]],
    canvas_bbox: tuple[float, float, float, float],
    has_pcb_metadata: bool,
) -> str:
    if requested_mode in {"pcb", "generic"}:
        return requested_mode

    if has_pcb_metadata and (outline_candidate is not None or len(hole_centers) >= 2):
        return "pcb"

    if outline_candidate is None:
        return "generic"

    canvas_area = max((canvas_bbox[2] - canvas_bbox[0]) * (canvas_bbox[3] - canvas_bbox[1]), 1e-9)
    outline_bbox = outline_candidate.bbox_svg_mm
    outline_coverage = (
        (outline_bbox[2] - outline_bbox[0]) * (outline_bbox[3] - outline_bbox[1])
    ) / canvas_area

    pcb_like = (
        len(closed_shapes) >= 12
        and len(hole_centers) >= 8
        and outline_coverage >= 0.2
    )
    return "pcb" if pcb_like else "generic"


def rectangle_from_bbox(shape_bbox: tuple[float, float, float, float]) -> list[tuple[float, float]]:
    min_x, min_y, max_x, max_y = shape_bbox
    return [
        (min_x, min_y),
        (max_x, min_y),
        (max_x, max_y),
        (min_x, max_y),
    ]


def apply_mirror(
    point: tuple[float, float],
    export_bbox_mm: tuple[float, float, float, float],
    mirror_mode: str,
) -> tuple[float, float]:
    x, y = point
    min_x, min_y, max_x, max_y = export_bbox_mm
    if mirror_mode in {"x", "both"}:
        x = max_x - (x - min_x)
    if mirror_mode in {"y", "both"}:
        y = max_y - (y - min_y)
    return (x, y)


def to_dxf_coords(
    points_svg_mm: list[tuple[float, float]],
    export_bbox_mm: tuple[float, float, float, float],
    mirror_mode: str,
) -> list[tuple[float, float]]:
    min_x, _, _, max_y = export_bbox_mm
    mirrored = [apply_mirror(point, export_bbox_mm, mirror_mode) for point in points_svg_mm]
    return [(x - min_x, max_y - y) for x, y in mirrored]


def to_lbrn_coords(
    points_svg_mm: list[tuple[float, float]],
    export_bbox_mm: tuple[float, float, float, float],
    mirror_mode: str,
    margin_mm: float,
) -> list[tuple[float, float]]:
    min_x, min_y, _, _ = export_bbox_mm
    mirrored = [apply_mirror(point, export_bbox_mm, mirror_mode) for point in points_svg_mm]
    return [
        (x - min_x + margin_mm, y - min_y + margin_mm)
        for x, y in mirrored
    ]


def add_closed_polyline(msp, points: list[tuple[float, float]], layer: str) -> None:
    if len(points) < 3:
        return
    msp.add_lwpolyline(points, format="xy", close=True, dxfattribs={"layer": layer})


def add_open_polyline(msp, points: list[tuple[float, float]], layer: str) -> None:
    if len(points) < 2:
        return
    msp.add_lwpolyline(points, format="xy", close=False, dxfattribs={"layer": layer})


def add_hatch_region(
    msp,
    exterior: list[tuple[float, float]],
    holes: list[list[tuple[float, float]]],
    layer: str,
) -> None:
    if len(exterior) < 3:
        return
    hatch = msp.add_hatch(color=7, dxfattribs={"layer": layer})
    hatch.paths.add_polyline_path(exterior, is_closed=True, flags=const.BOUNDARY_PATH_EXTERNAL)
    for hole in holes:
        if len(hole) >= 3:
            hatch.paths.add_polyline_path(hole, is_closed=True, flags=const.BOUNDARY_PATH_DEFAULT)


def write_dxf(output_path: Path, geometry: PreparedGeometry, config: ConverterConfig) -> None:
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.MM
    doc.header["$INSUNITS"] = ezdxf.units.MM
    doc.header["$MEASUREMENT"] = 1
    primary_layer_name = get_primary_dxf_layer_name(geometry.detected_mode)
    for name, color in (
        (primary_layer_name, 5),
        (DXF_COPPER_CLEAR_LAYER, 4),
        (DXF_COPPER_FILL_TRACE_LAYER, 6),
        (DXF_SOLDER_POINTS_LAYER, 6),
        (DXF_HOLE_CUT_LAYER, 3),
        (DXF_OUTLINE_CHECK_LAYER, 1),
        (DXF_BOARD_CUT_LAYER, 2),
        (DXF_DOC_BOUNDS_LAYER, 8),
    ):
        if name not in doc.layers:
            doc.layers.new(name, dxfattribs={"color": color})
    doc.layers.get(DXF_DOC_BOUNDS_LAYER).off()

    msp = doc.modelspace()
    export_bbox = geometry.canvas_bbox_svg_mm
    solder_pad_paths = build_solder_pad_paths(geometry.solder_pads)
    solder_pad_regions = build_solder_pad_fill_regions(geometry.solder_pads)
    copper_paths = build_copper_trace_paths(geometry.copper_trace_shapes, geometry.copper_trace_regions_svg_mm)

    if geometry.detected_mode != "pcb":
        for path_points, closed in copper_paths:
            points = to_dxf_coords(path_points, export_bbox, config.mirror_mode)
            if closed:
                add_closed_polyline(msp, points, primary_layer_name)
            else:
                add_open_polyline(msp, points, primary_layer_name)

    canvas_points = to_dxf_coords(rectangle_from_bbox(export_bbox), export_bbox, config.mirror_mode)
    add_closed_polyline(msp, canvas_points, DXF_DOC_BOUNDS_LAYER)

    if geometry.outline is not None:
        outline_points = to_dxf_coords(geometry.outline.points_svg_mm, export_bbox, config.mirror_mode)
        add_closed_polyline(msp, outline_points, primary_layer_name)
        if geometry.detected_mode == "pcb":
            add_closed_polyline(msp, outline_points, DXF_OUTLINE_CHECK_LAYER)
            add_closed_polyline(msp, outline_points, DXF_BOARD_CUT_LAYER)

    if geometry.detected_mode == "pcb":
        if config.copper_fill_enabled:
            if config.copper_empty_mode == "trace":
                for region in geometry.scan_fill_regions_svg_mm:
                    exterior = to_dxf_coords(region.exterior_svg_mm, export_bbox, config.mirror_mode)
                    add_closed_polyline(msp, exterior, DXF_COPPER_FILL_TRACE_LAYER)
                    for hole in region.holes_svg_mm:
                        hole_points = to_dxf_coords(hole, export_bbox, config.mirror_mode)
                        add_closed_polyline(msp, hole_points, DXF_COPPER_FILL_TRACE_LAYER)
            else:
                for region in geometry.scan_fill_regions_svg_mm:
                    exterior = to_dxf_coords(region.exterior_svg_mm, export_bbox, config.mirror_mode)
                    holes = [to_dxf_coords(hole, export_bbox, config.mirror_mode) for hole in region.holes_svg_mm]
                    add_hatch_region(msp, exterior, holes, DXF_COPPER_CLEAR_LAYER)

        for hole_path in geometry.hole_cut_paths_svg_mm:
            points = to_dxf_coords(hole_path, export_bbox, config.mirror_mode)
            add_closed_polyline(msp, points, DXF_HOLE_CUT_LAYER)

        for solder_path in solder_pad_paths:
            points = to_dxf_coords(solder_path, export_bbox, config.mirror_mode)
            add_closed_polyline(msp, points, DXF_SOLDER_POINTS_LAYER)
        for region in solder_pad_regions:
            exterior = to_dxf_coords(region.exterior_svg_mm, export_bbox, config.mirror_mode)
            holes = [to_dxf_coords(hole, export_bbox, config.mirror_mode) for hole in region.holes_svg_mm]
            add_hatch_region(msp, exterior, holes, DXF_SOLDER_POINTS_LAYER)
        for path_points, closed in copper_paths:
            points = to_dxf_coords(path_points, export_bbox, config.mirror_mode)
            if closed:
                add_closed_polyline(msp, points, primary_layer_name)
            else:
                add_open_polyline(msp, points, primary_layer_name)

    for manual_trace in geometry.manual_copper_traces_svg_mm:
        if len(manual_trace) < 3:
            continue
        points = to_dxf_coords(manual_trace, export_bbox, config.mirror_mode)
        add_closed_polyline(msp, points, primary_layer_name)

    width = export_bbox[2] - export_bbox[0]
    height = export_bbox[3] - export_bbox[1]
    doc.header["$EXTMIN"] = (0.0, 0.0, 0.0)
    doc.header["$EXTMAX"] = (width, height, 0.0)

    doc.saveas(output_path)


def find_lightburn_cut_setting(root: ET.Element, index: int) -> ET.Element | None:
    index_text = str(index)
    for cut_setting in root.findall("CutSetting"):
        index_node = cut_setting.find("index")
        if index_node is not None and index_node.get("Value") == index_text:
            return cut_setting
    return None


def append_lightburn_cut_setting(root: ET.Element, index: int, name: str) -> ET.Element:
    defaults = LIGHTBURN_CUT_SETTING_DEFAULTS[index]
    cut_setting = ET.SubElement(root, "CutSetting", {"type": defaults["type"]})
    ET.SubElement(cut_setting, "index", {"Value": str(index)})
    ET.SubElement(cut_setting, "name", {"Value": name})
    for key, value in defaults.items():
        if key == "type":
            continue
        ET.SubElement(cut_setting, key, {"Value": value})
    return cut_setting


def set_lightburn_cut_setting_value(root: ET.Element, index: int, key: str, value: str) -> None:
    cut_setting = find_lightburn_cut_setting(root, index)
    if cut_setting is None:
        cut_setting = append_lightburn_cut_setting(root, index, LIGHTBURN_LAYER_NAME_DEFAULTS[index])
    node = cut_setting.find(key)
    if node is None:
        node = ET.SubElement(cut_setting, key)
    node.set("Value", value)


def rename_lightburn_layers(root: ET.Element, detected_mode: str) -> None:
    layer_names = dict(LIGHTBURN_LAYER_NAME_DEFAULTS)
    if detected_mode != "pcb":
        layer_names[REFERENCE_CUT_INDEX] = "Artwork reference"
        layer_names[COPPER_CUT_INDEX] = "Artwork"

    for index, name in layer_names.items():
        cut_setting = find_lightburn_cut_setting(root, index)
        if cut_setting is None:
            append_lightburn_cut_setting(root, index, name)
            continue
        name_node = cut_setting.find("name")
        if name_node is None:
            name_node = ET.SubElement(cut_setting, "name")
        name_node.set("Value", name)


def get_lightburn_root(template_path: Path | None, detected_mode: str) -> ET.Element:
    if template_path:
        root = ET.parse(template_path).getroot()
    else:
        root = ET.fromstring(DEFAULT_TEMPLATE_XML)

    rename_lightburn_layers(root, detected_mode)
    if detected_mode == "pcb":
        # Keep key preview layers visible even when a template hides them.
        set_lightburn_cut_setting_value(root, REFERENCE_CUT_INDEX, "hide", "0")
        set_lightburn_cut_setting_value(root, REFERENCE_CUT_INDEX, "doOutput", "0")
        set_lightburn_cut_setting_value(root, SOLDER_POINTS_CUT_INDEX, "hide", "0")
        set_lightburn_cut_setting_value(root, SOLDER_POINTS_CUT_INDEX, "doOutput", "0")

    for shape_node in list(root.findall("Shape")):
        root.remove(shape_node)
    notes = root.find("Notes")
    if notes is None:
        ET.SubElement(root, "Notes", {"ShowOnLoad": "0", "Notes": ""})
    return root


def path_to_lightburn_vertlist(points: list[tuple[float, float]]) -> str:
    chunks: list[str] = []
    for x, y in points:
        chunks.append(
            f"V{round(x, 6)} {round(y, 6)}"
            f"c0x{round(x, 6)}c0y{round(y, 6)}"
            f"c1x{round(x, 6)}c1y{round(y, 6)}"
        )
    return "".join(chunks)


def path_to_lightburn_primlist(vertex_count: int, closed: bool) -> str:
    if closed:
        return "LineClosed"
    return "".join(f"L{index} {index + 1}" for index in range(vertex_count - 1))


def append_lightburn_path(parent: ET.Element, points: list[tuple[float, float]], cut_index: int, closed: bool) -> None:
    if closed and len(points) >= 2 and distance(points[0], points[-1]) <= 1e-6:
        points = points[:-1]
    if len(points) < 2:
        return

    shape = ET.SubElement(
        parent,
        "Shape",
        {
            "Type": "Path",
            "CutIndex": str(cut_index),
            "VertID": str((len(points) * 2) - 1),
            "PrimID": "5",
        },
    )
    ET.SubElement(shape, "XForm").text = "1 0 0 1 0 0"
    ET.SubElement(shape, "VertList").text = path_to_lightburn_vertlist(points)
    ET.SubElement(shape, "PrimList").text = path_to_lightburn_primlist(len(points), closed)


def append_lightburn_group(parent: ET.Element, cut_index: int = 0) -> ET.Element:
    group = ET.SubElement(parent, "Shape", {"Type": "Group", "CutIndex": str(cut_index)})
    ET.SubElement(group, "XForm").text = "1 0 0 1 0 0"
    return ET.SubElement(group, "Children")


def append_lightburn_fill_region(
    parent: ET.Element,
    region: FillRegion,
    export_bbox_mm: tuple[float, float, float, float],
    mirror_mode: str,
    margin_mm: float,
    cut_index: int,
) -> None:
    region_children = append_lightburn_group(parent, cut_index=cut_index)
    exterior = to_lbrn_coords(region.exterior_svg_mm, export_bbox_mm, mirror_mode, margin_mm)
    append_lightburn_path(region_children, exterior, cut_index, True)
    for hole in region.holes_svg_mm:
        hole_points = to_lbrn_coords(hole, export_bbox_mm, mirror_mode, margin_mm)
        append_lightburn_path(region_children, hole_points, cut_index, True)


def write_lbrn2(output_path: Path, geometry: PreparedGeometry, config: ConverterConfig) -> None:
    root = get_lightburn_root(config.template_lbrn2, geometry.detected_mode)

    export_bbox = geometry.canvas_bbox_svg_mm
    project_children = append_lightburn_group(root)
    solder_pad_paths = [
        to_lbrn_coords(path, export_bbox, config.mirror_mode, config.lbrn_margin_mm)
        for path in build_solder_pad_paths(geometry.solder_pads)
    ]
    solder_pad_regions = build_solder_pad_fill_regions(geometry.solder_pads)
    copper_paths = [
        (to_lbrn_coords(path_points, export_bbox, config.mirror_mode, config.lbrn_margin_mm), closed)
        for path_points, closed in build_copper_trace_paths(geometry.copper, geometry.copper_trace_regions_svg_mm)
    ]
    hole_paths = [
        to_lbrn_coords(path, export_bbox, config.mirror_mode, config.lbrn_margin_mm)
        for path in geometry.hole_cut_paths_svg_mm
    ]
    manual_trace_paths = [
        to_lbrn_coords(path, export_bbox, config.mirror_mode, config.lbrn_margin_mm)
        for path in geometry.manual_copper_traces_svg_mm
        if len(path) >= 3
    ]
    canvas_path = to_lbrn_coords(rectangle_from_bbox(export_bbox), export_bbox, config.mirror_mode, config.lbrn_margin_mm)
    outline_path = (
        to_lbrn_coords(geometry.outline.points_svg_mm, export_bbox, config.mirror_mode, config.lbrn_margin_mm)
        if geometry.outline is not None
        else None
    )

    tool_children = append_lightburn_group(append_lightburn_group(project_children))

    append_lightburn_path(project_children, canvas_path, REFERENCE_CUT_INDEX, True)
    if outline_path is not None:
        append_lightburn_path(project_children, outline_path, REFERENCE_CUT_INDEX, True)
    if geometry.detected_mode != "pcb":
        for points, closed in copper_paths:
            append_lightburn_path(project_children, points, REFERENCE_CUT_INDEX, closed)

    if geometry.detected_mode == "pcb":
        for region in geometry.scan_fill_regions_svg_mm:
            append_lightburn_fill_region(
                project_children,
                region,
                export_bbox,
                config.mirror_mode,
                config.lbrn_margin_mm,
                COPPER_CUT_INDEX,
            )
        for points in hole_paths:
            append_lightburn_path(tool_children, points, HOLE_GUIDE_CUT_INDEX, True)
        for points in hole_paths:
            append_lightburn_path(project_children, points, HOLE_CUT_INDEX, True)
        for region in solder_pad_regions:
            append_lightburn_fill_region(
                project_children,
                region,
                export_bbox,
                config.mirror_mode,
                config.lbrn_margin_mm,
                SOLDER_POINTS_CUT_INDEX,
            )
        for points in solder_pad_paths:
            append_lightburn_path(project_children, points, SOLDER_POINTS_CUT_INDEX, True)
        for points, closed in copper_paths:
            append_lightburn_path(project_children, points, REFERENCE_CUT_INDEX, closed)
        for points in manual_trace_paths:
            append_lightburn_path(project_children, points, REFERENCE_CUT_INDEX, True)
        if outline_path is not None:
            append_lightburn_path(project_children, outline_path, OUTLINE_CHECK_CUT_INDEX, True)
            append_lightburn_path(project_children, outline_path, BOARD_CUT_INDEX, True)
    else:
        for points, closed in copper_paths:
            append_lightburn_path(project_children, points, COPPER_CUT_INDEX, closed)
        for points in manual_trace_paths:
            append_lightburn_path(project_children, points, COPPER_CUT_INDEX, True)

    ET.indent(root, space="    ")
    tree = ET.ElementTree(root)
    tree.write(output_path, encoding="UTF-8", xml_declaration=True)


def points_to_svg_path(points: list[tuple[float, float]], closed: bool) -> str:
    if not points:
        return ""
    commands = [f"M {points[0][0]:.6f} {points[0][1]:.6f}"]
    commands.extend(f"L {x:.6f} {y:.6f}" for x, y in points[1:])
    if closed:
        commands.append("Z")
    return " ".join(commands)


def convert(svg_path: Path, output_dir: Path, basename: str | None, config: ConverterConfig) -> tuple[Path, Path, str]:
    geometry = classify_geometry(svg_path, config)
    geometry = apply_target_dimensions(geometry, config.target_width_mm, config.target_height_mm)
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = basename or svg_path.stem
    dxf_path = output_dir / f"{stem}.dxf"
    lbrn2_path = output_dir / f"{stem}.lbrn2"
    write_dxf(dxf_path, geometry, config)
    write_lbrn2(lbrn2_path, geometry, config)
    return dxf_path, lbrn2_path, geometry.detected_mode


def build_config(args: argparse.Namespace) -> ConverterConfig:
    return ConverterConfig(
        processing_mode=args.processing_mode,
        mirror_mode=args.mirror_mode,
        unit_mode=args.unit_mode,
        curve_step_mm=args.curve_step_mm,
        hole_pad_max_mm=args.hole_pad_max_mm,
        hole_min_mm=args.hole_min_mm,
        hole_max_aspect_ratio=args.hole_max_aspect_ratio,
        hole_min_circularity=args.hole_min_circularity,
        hole_diameter_mm=args.hole_diameter_mm,
        copper_fill_enabled=not args.disable_copper_fill,
        copper_empty_mode=args.copper_empty_mode,
        copper_clearance_mm=args.copper_clearance_mm,
        hatch_min_area_mm2=args.hatch_min_area_mm2,
        lbrn_margin_mm=args.lbrn_margin_mm,
        template_lbrn2=args.template_lbrn2,
        target_width_mm=args.target_width_mm,
        target_height_mm=args.target_height_mm,
    )


def launch_gui() -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("LightBurn PCB Converter")
    root.geometry("1240x840")
    root.resizable(True, True)

    input_var = tk.StringVar()
    output_var = tk.StringVar()
    target_width_var = tk.StringVar()
    target_height_var = tk.StringVar()
    draw_trace_mode_var = tk.BooleanVar(value=False)
    shape_draw_mode_var = tk.StringVar(value="none")
    snap_trace_var = tk.BooleanVar(value=True)
    snap_grid_mm_var = tk.StringVar(value="0.25")
    status_var = tk.StringVar(value="Choose an SVG and output folder.")
    preview_status_var = tk.StringVar(value="Preview idle.")
    preview_job_id: str | None = None
    manual_copper_traces: list[list[tuple[float, float]]] = []
    active_manual_trace: list[tuple[float, float]] = []
    selected_manual_trace_index: int | None = None
    hover_snap_point_mm: tuple[float, float] | None = None
    shape_preview_trace: list[tuple[float, float]] = []
    shape_drag_state: dict[str, object | None] = {
        "active": False,
        "center_mm": None,
    }
    space_pan_active = False
    middle_pan_active = False
    selection_drag_active = False
    selection_drag_start: tuple[float, float] | None = None
    selection_box_item_id: int | None = None
    undo_stack: list[tuple[list[list[tuple[float, float]]], list[tuple[float, float]]]] = []
    redo_stack: list[tuple[list[list[tuple[float, float]]], list[tuple[float, float]]]] = []
    preview_cache: dict[str, object | None] = {
        "svg_path": None,
        "raw_geometry": None,
        "geometry": None,
        "config_key": None,
        "config": None,
    }
    preview_render_context: dict[str, float] = {
        "min_x": 0.0,
        "min_y": 0.0,
        "span_x": 1.0,
        "span_y": 1.0,
        "scale": 1.0,
        "offset_x": 0.0,
        "offset_y": 0.0,
        "padding": 20.0,
    }
    preview_view_state = {
        "output": {"zoom": 1.0, "pan_x": 0.0, "pan_y": 0.0, "drag_last": None},
    }
    
    # Tool mode for interactive editing
    edit_tool_mode: str | None = None  # None, "cut", "join", etc.

    def browse_input() -> None:
        path = filedialog.askopenfilename(filetypes=[("SVG files", "*.svg")])
        if path:
            input_var.set(path)
            if not output_var.get():
                output_var.set(str(Path(path).with_name("converted")))
            schedule_preview_update()

    def browse_output() -> None:
        path = filedialog.askdirectory()
        if path:
            output_var.set(path)

    def parse_required_float(raw: str, field_name: str) -> float:
        try:
            return float(raw)
        except ValueError as exc:
            raise ValueError(f"{field_name} must be a number.") from exc

    def parse_optional_float(raw: str) -> float | None:
        value = raw.strip()
        if not value:
            return None
        try:
            return float(value)
        except ValueError:
            return None

    def get_target_dimensions(strict: bool) -> tuple[float | None, float | None]:
        width_raw = target_width_var.get().strip()
        height_raw = target_height_var.get().strip()
        width = parse_optional_float(width_raw)
        height = parse_optional_float(height_raw)
        if strict:
            if width_raw and width is None:
                raise ValueError("Target width must be a valid number.")
            if height_raw and height is None:
                raise ValueError("Target height must be a valid number.")
            if width is not None and width <= 0.0:
                raise ValueError("Target width must be > 0.")
            if height is not None and height <= 0.0:
                raise ValueError("Target height must be > 0.")
        return (width, height)

    def build_gui_config(strict: bool) -> ConverterConfig:
        target_width_mm, target_height_mm = get_target_dimensions(strict)
        return ConverterConfig(
            processing_mode="auto",
            mirror_mode="none",
            hole_diameter_mm=0.9,
            copper_fill_enabled=True,
            copper_empty_mode="hatch",
            copper_clearance_mm=0.0,
            template_lbrn2=None,
            target_width_mm=target_width_mm,
            target_height_mm=target_height_mm,
        )

    def clear_canvas(canvas: tk.Canvas, bg: str, label: str) -> None:
        canvas.delete("all")
        canvas.configure(background=bg)
        canvas.create_text(14, 14, text=label, anchor="nw", fill="#666666", font=("TkDefaultFont", 10, "bold"))

    def transform_to_canvas(
        points: list[tuple[float, float]],
        bbox_mm: tuple[float, float, float, float],
        width_px: int,
        height_px: int,
        zoom: float,
        pan_x: float,
        pan_y: float,
        padding_px: int = 20,
    ) -> list[tuple[float, float]]:
        min_x, min_y, max_x, max_y = bbox_mm
        span_x = max(max_x - min_x, 1e-9)
        span_y = max(max_y - min_y, 1e-9)
        fit_scale = min((width_px - 2 * padding_px) / span_x, (height_px - 2 * padding_px) / span_y)
        scale = fit_scale * max(zoom, 0.1)
        offset_x = padding_px + ((width_px - 2 * padding_px) - span_x * scale) / 2.0 + pan_x
        offset_y = padding_px + ((height_px - 2 * padding_px) - span_y * scale) / 2.0 + pan_y

        preview_render_context["min_x"] = min_x
        preview_render_context["min_y"] = min_y
        preview_render_context["span_x"] = span_x
        preview_render_context["span_y"] = span_y
        preview_render_context["scale"] = scale
        preview_render_context["offset_x"] = offset_x
        preview_render_context["offset_y"] = offset_y
        preview_render_context["padding"] = float(padding_px)

        transformed: list[tuple[float, float]] = []
        for x, y in points:
            px = offset_x + (x - min_x) * scale
            py = offset_y + (y - min_y) * scale
            transformed.append((px, py))
        return transformed

    def canvas_to_mm(x_px: float, y_px: float) -> tuple[float, float]:
        scale = max(float(preview_render_context["scale"]), 1e-9)
        min_x = float(preview_render_context["min_x"])
        min_y = float(preview_render_context["min_y"])
        offset_x = float(preview_render_context["offset_x"])
        offset_y = float(preview_render_context["offset_y"])
        x_mm = min_x + ((x_px - offset_x) / scale)
        y_mm = min_y + ((y_px - offset_y) / scale)
        return (x_mm, y_mm)

    def parse_snap_grid_mm() -> float:
        parsed = parse_optional_float(snap_grid_mm_var.get())
        if parsed is None or parsed <= 0.0:
            return 0.25
        return parsed

    def maybe_snap_point(point_mm: tuple[float, float]) -> tuple[float, float]:
        if not snap_trace_var.get():
            return point_mm
        grid = parse_snap_grid_mm()
        if grid <= 1e-9:
            return point_mm
        return (round(point_mm[0] / grid) * grid, round(point_mm[1] / grid) * grid)

    def close_trace_loop(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
        cleaned = dedupe_points(points)
        if len(cleaned) < 3:
            return []
        if distance(cleaned[0], cleaned[-1]) > 1e-6:
            cleaned.append(cleaned[0])
        return cleaned

    def normalize_manual_traces(traces: list[list[tuple[float, float]]]) -> list[list[tuple[float, float]]]:
        normalized: list[list[tuple[float, float]]] = []
        for trace in traces:
            closed = close_trace_loop(trace)
            if closed:
                normalized.append(closed)
        return normalized

    def event_has_alt_modifier(event) -> bool:
        # Tk uses Mod1 for Alt. On Windows this is typically bit 0x0008.
        return bool(int(getattr(event, "state", 0)) & 0x0008)

    def build_circle_trace(center_mm: tuple[float, float], edge_mm: tuple[float, float], segments: int = 64) -> list[tuple[float, float]]:
        dx = edge_mm[0] - center_mm[0]
        dy = edge_mm[1] - center_mm[1]
        radius = math.hypot(dx, dy)
        if radius <= 1e-9:
            return []
        points: list[tuple[float, float]] = []
        for index in range(segments):
            angle = (2.0 * math.pi * index) / segments
            points.append((
                center_mm[0] + radius * math.cos(angle),
                center_mm[1] + radius * math.sin(angle),
            ))
        return close_trace_loop(points)

    def build_rectangle_trace(center_mm: tuple[float, float], corner_mm: tuple[float, float]) -> list[tuple[float, float]]:
        half_w = abs(corner_mm[0] - center_mm[0])
        half_h = abs(corner_mm[1] - center_mm[1])
        if half_w <= 1e-9 or half_h <= 1e-9:
            return []
        points = [
            (center_mm[0] - half_w, center_mm[1] - half_h),
            (center_mm[0] + half_w, center_mm[1] - half_h),
            (center_mm[0] + half_w, center_mm[1] + half_h),
            (center_mm[0] - half_w, center_mm[1] + half_h),
        ]
        return close_trace_loop(points)

    def build_shape_trace(center_mm: tuple[float, float], drag_point_mm: tuple[float, float]) -> list[tuple[float, float]]:
        mode = shape_draw_mode_var.get().strip().lower()
        if mode == "circle":
            return build_circle_trace(center_mm, drag_point_mm)
        if mode == "rect":
            return build_rectangle_trace(center_mm, drag_point_mm)
        return []

    def snapshot_trace_state() -> tuple[list[list[tuple[float, float]]], list[tuple[float, float]]]:
        return ([list(trace) for trace in manual_copper_traces], list(active_manual_trace))

    def restore_trace_state(state: tuple[list[list[tuple[float, float]]], list[tuple[float, float]]]) -> None:
        nonlocal selected_manual_trace_index
        traces_state, active_state = state
        manual_copper_traces.clear()
        manual_copper_traces.extend(normalize_manual_traces([list(trace) for trace in traces_state]))
        active_manual_trace.clear()
        active_manual_trace.extend(list(active_state))
        if selected_manual_trace_index is not None and selected_manual_trace_index >= len(manual_copper_traces):
            selected_manual_trace_index = None

    def push_undo_state() -> None:
        undo_stack.append(snapshot_trace_state())
        if len(undo_stack) > 200:
            del undo_stack[0]
        redo_stack.clear()

    def draw_mm_grid(
        canvas: tk.Canvas,
        bbox_mm: tuple[float, float, float, float],
        width_px: int,
        height_px: int,
        zoom: float,
        pan_x: float,
        pan_y: float,
    ) -> None:
        min_x, min_y, max_x, max_y = bbox_mm
        span_x = max(max_x - min_x, 1e-9)
        span_y = max(max_y - min_y, 1e-9)
        fit_scale = min((width_px - 40) / span_x, (height_px - 40) / span_y)
        px_per_mm = fit_scale * max(zoom, 0.1)

        if px_per_mm >= 40.0:
            spacing_mm = 1.0
        elif px_per_mm >= 20.0:
            spacing_mm = 2.0
        elif px_per_mm >= 10.0:
            spacing_mm = 5.0
        else:
            spacing_mm = 10.0

        x_mm = math.floor(min_x / spacing_mm) * spacing_mm
        while x_mm <= max_x:
            line = transform_to_canvas(
                [(x_mm, min_y), (x_mm, max_y)],
                bbox_mm,
                width_px,
                height_px,
                zoom,
                pan_x,
                pan_y,
            )
            if len(line) == 2:
                canvas.create_line(*line[0], *line[1], fill="#f0f0f0", width=1)
            x_mm += spacing_mm

        y_mm = math.floor(min_y / spacing_mm) * spacing_mm
        while y_mm <= max_y:
            line = transform_to_canvas(
                [(min_x, y_mm), (max_x, y_mm)],
                bbox_mm,
                width_px,
                height_px,
                zoom,
                pan_x,
                pan_y,
            )
            if len(line) == 2:
                canvas.create_line(*line[0], *line[1], fill="#f0f0f0", width=1)
            y_mm += spacing_mm

    def draw_polyline(
        canvas: tk.Canvas,
        points: list[tuple[float, float]],
        *,
        fill: str,
        outline: str,
        width: float,
        closed: bool,
    ) -> None:
        if len(points) < 2:
            return
        draw_points = points
        if closed and len(points) >= 3:
            draw_points = points + [points[0]]
        flat = [coord for pt in draw_points for coord in pt]
        # Use polygon for filled closed shapes with 3+ points, line for everything else
        if closed and len(draw_points) >= 3 and fill:
            try:
                canvas.create_polygon(*flat, fill=fill, outline=outline, width=width)
            except tk.TclError:
                # Fallback to line if polygon creation fails
                canvas.create_line(*flat, fill=outline, width=width, capstyle="round", joinstyle="round")
        else:
            canvas.create_line(*flat, fill=outline, width=width, capstyle="round", joinstyle="round")

    def normalized_rect(start: tuple[float, float], end: tuple[float, float]) -> tuple[float, float, float, float]:
        x1, y1 = start
        x2, y2 = end
        return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))

    def path_bbox_intersects_rect(points: list[tuple[float, float]], rect: tuple[float, float, float, float]) -> bool:
        if len(points) < 1:
            return False
        path_min_x, path_min_y, path_max_x, path_max_y = bbox(points)
        rect_min_x, rect_min_y, rect_max_x, rect_max_y = rect
        return not (
            path_max_x < rect_min_x
            or path_min_x > rect_max_x
            or path_max_y < rect_min_y
            or path_min_y > rect_max_y
        )

    def path_bbox_within_rect(points: list[tuple[float, float]], rect: tuple[float, float, float, float]) -> bool:
        if len(points) < 1:
            return False
        path_min_x, path_min_y, path_max_x, path_max_y = bbox(points)
        rect_min_x, rect_min_y, rect_max_x, rect_max_y = rect
        return (
            rect_min_x <= path_min_x <= rect_max_x
            and rect_min_y <= path_min_y <= rect_max_y
            and rect_min_x <= path_max_x <= rect_max_x
            and rect_min_y <= path_max_y <= rect_max_y
        )

    # Track selected path(s) and current layer for editing
    selected_path_id: int | None = None
    selected_path_ids: set[int] = set()  # Multi-select support
    current_edit_layer: str = "copper"  # copper, solder, outline, holes
    all_preview_paths: list[dict] = []  # Store path metadata for selection
    layer_visibility_vars: dict[str, tk.BooleanVar] = {}
    layer_name_labels: dict[str, str] = {
        "outline": "Outline",
        "holes": "Holes",
        "copper": "Copper",
        "solder": "Solder",
        "manual_trace": "Manual Copper",
        "active_trace": "Active Trace",
        "shape_preview": "Shape Preview",
    }
    editable_paths: dict[int, list[tuple[float, float]]] = {}  # Editable geometry paths

    def ensure_layer_visibility_var(layer: str) -> tk.BooleanVar:
        var = layer_visibility_vars.get(layer)
        if var is None:
            var = tk.BooleanVar(value=True)
            layer_visibility_vars[layer] = var
        return var

    def is_layer_visible(layer: str) -> bool:
        return bool(ensure_layer_visibility_var(layer).get())

    def set_all_layers_visible(value: bool) -> None:
        for var in layer_visibility_vars.values():
            var.set(value)
        redraw_cached_preview()

    def refresh_layer_panel() -> None:
        try:
            _ = layer_checks_frame
        except NameError:
            return
        for child in layer_checks_frame.winfo_children():
            child.destroy()

        discovered_layers = sorted({str(info.get("layer", "")) for info in all_preview_paths if info.get("layer")})
        if not discovered_layers:
            ttk.Label(layer_checks_frame, text="No layers in preview").pack(anchor="w", pady=(2, 2))
            return

        for layer in discovered_layers:
            var = ensure_layer_visibility_var(layer)
            label = layer_name_labels.get(layer, layer.replace("_", " ").title())
            ttk.Checkbutton(
                layer_checks_frame,
                text=label,
                variable=var,
                command=redraw_cached_preview,
            ).pack(anchor="w", pady=1)

    def collect_output_preview_shapes(geometry: PreparedGeometry, config: ConverterConfig) -> list[tuple[list[tuple[float, float]], float, bool, str, str]]:
        nonlocal all_preview_paths
        export_bbox = geometry.canvas_bbox_svg_mm
        all_preview_paths = []  # Reset path tracking

        preview_shapes: list[tuple[list[tuple[float, float]], float, bool, str, str]] = []

        # Show all DXF layers as simple paths (NO mirroring in preview)
        # Format: (points, line_width, closed, fill_color, outline_color)
        path_id = 0
        
        if geometry.outline is not None:
            all_preview_paths.append({
                "id": path_id,
                "points": geometry.outline.points_svg_mm,
                "closed": True,
                "layer": "outline",
                "kind": "outline",
                "color": "#ff0000",
                "stroke_width_mm": max(float(geometry.outline.stroke_width_mm or 0.0), 0.2),
            })
            if is_layer_visible("outline"):
                preview_shapes.append((geometry.outline.points_svg_mm, 3.0, True, "", "#ff0000"))
            path_id += 1

        for hole_path in geometry.hole_cut_paths_svg_mm:
            all_preview_paths.append({
                "id": path_id,
                "points": hole_path,
                "closed": True,
                "layer": "holes",
                "kind": "hole_cut",
                "color": "#0000ff",
                "stroke_width_mm": 0.2,
            })
            if is_layer_visible("holes"):
                preview_shapes.append((hole_path, 2.0, True, "", "#0000ff"))
            path_id += 1

        # Show copper trace shapes (individual traces) as green lines
        for trace_shape in geometry.copper_trace_shapes:
            if len(trace_shape.points_svg_mm) >= 2:
                all_preview_paths.append({
                    "id": path_id,
                    "points": trace_shape.points_svg_mm,
                    "closed": bool(trace_shape.closed),
                    "layer": "copper",
                    "kind": "copper_shape",
                    "color": "#00aa00",
                    "stroke_width_mm": max(float(trace_shape.stroke_width_mm or 0.0), 0.2),
                })
                if is_layer_visible("copper"):
                    preview_shapes.append((trace_shape.points_svg_mm, 2.0, bool(trace_shape.closed), "", "#00aa00"))
                path_id += 1

        # Show copper trace regions (merged/unified traces) as filled green areas
        for region in geometry.copper_trace_regions_svg_mm:
            all_preview_paths.append({
                "id": path_id,
                "points": region.exterior_svg_mm,
                "closed": True,
                "layer": "copper",
                "kind": "copper_region_exterior",
                "color": "#00aa00",
                "stroke_width_mm": 0.2,
            })
            if is_layer_visible("copper"):
                preview_shapes.append((region.exterior_svg_mm, 2.0, True, "", "#00aa00"))
            path_id += 1
            for hole in region.holes_svg_mm:
                all_preview_paths.append({
                    "id": path_id,
                    "points": hole,
                    "closed": True,
                    "layer": "copper",
                    "kind": "copper_region_hole",
                    "color": "#00aa00",
                    "stroke_width_mm": 0.2,
                })
                if is_layer_visible("copper"):
                    preview_shapes.append((hole, 2.0, True, "", "#00aa00"))
                path_id += 1

        for pad in geometry.solder_pads:
            if pad.closed and len(pad.points_svg_mm) >= 3:
                all_preview_paths.append({
                    "id": path_id,
                    "points": pad.points_svg_mm,
                    "closed": True,
                    "layer": "solder",
                    "kind": "solder_pad",
                    "color": "#ffaa00",
                    "stroke_width_mm": max(float(pad.stroke_width_mm or 0.0), 0.2),
                })
                if is_layer_visible("solder"):
                    preview_shapes.append((pad.points_svg_mm, 2.0, True, "", "#ffaa00"))
                path_id += 1

        for index, trace in enumerate(geometry.manual_copper_traces_svg_mm):
            if len(trace) >= 2:
                highlight = selected_path_id == path_id
                all_preview_paths.append({
                    "id": path_id,
                    "points": trace,
                    "closed": True,
                    "layer": "manual_trace",
                    "kind": "manual_trace",
                    "color": "#2b8cff",
                    "manual_index": index,
                    "stroke_width_mm": 0.2,
                })
                color = "#ff9f1a" if highlight or selected_manual_trace_index == index else "#2b8cff"
                if is_layer_visible("manual_trace"):
                    preview_shapes.append((trace, 3.0 if highlight else 2.0, True, "", color))
                path_id += 1

        if len(active_manual_trace) >= 2:
            all_preview_paths.append({
                "id": path_id,
                "points": active_manual_trace,
                "closed": False,
                "layer": "active_trace",
                "kind": "active_trace",
                "color": "#00b894",
                "stroke_width_mm": 0.2,
            })
            if is_layer_visible("active_trace"):
                preview_shapes.append((active_manual_trace, 2.0, False, "", "#00b894"))
            path_id += 1

        if len(shape_preview_trace) >= 3:
            all_preview_paths.append({
                "id": path_id,
                "points": shape_preview_trace,
                "closed": True,
                "layer": "shape_preview",
                "kind": "shape_preview",
                "color": "#8e44ad",
                "stroke_width_mm": 0.2,
            })
            if is_layer_visible("shape_preview"):
                preview_shapes.append((shape_preview_trace, 2.0, True, "", "#8e44ad"))
            path_id += 1
        
        # Highlight selected path(s)
        if selected_path_id is not None:
            for path_info in all_preview_paths:
                if path_info["id"] == selected_path_id:
                    preview_shapes.append((path_info["points"], 4.0, bool(path_info.get("closed", True)), "", "#ffff00"))
        
        # Highlight multi-selected paths
        for path_id in selected_path_ids:
            for path_info in all_preview_paths:
                if path_info["id"] == path_id:
                    preview_shapes.append((path_info["points"], 4.5, bool(path_info.get("closed", True)), "", "#00ffff"))

        refresh_layer_panel()

        return preview_shapes

    def clear_selection_box(canvas: tk.Canvas) -> None:
        nonlocal selection_box_item_id
        if selection_box_item_id is not None:
            canvas.delete(selection_box_item_id)
            selection_box_item_id = None

    def update_selection_box(canvas: tk.Canvas, start_px: tuple[float, float], end_px: tuple[float, float]) -> None:
        nonlocal selection_box_item_id
        clear_selection_box(canvas)
        x1, y1, x2, y2 = normalized_rect(start_px, end_px)
        selection_box_item_id = canvas.create_rectangle(
            x1,
            y1,
            x2,
            y2,
            outline="#0078d4",
            width=1,
            dash=(4, 2),
        )

    def select_paths_in_rect(rect_mm: tuple[float, float, float, float]) -> int:
        nonlocal selected_path_id
        selected_path_ids.clear()
        selected_path_id = None

        candidates = [
            info
            for info in all_preview_paths
            if info.get("layer") in {"copper", "manual_trace", "solder", "outline", "holes"}
        ]

        matched_infos: list[dict] = []

        for path_info in candidates:
            points = list(path_info.get("points", []))
            if len(points) < 2:
                continue
            if path_bbox_intersects_rect(points, rect_mm):
                matched_infos.append(path_info)

        if not matched_infos:
            return 0

        copper_matches = [info for info in matched_infos if info.get("layer") in {"copper", "manual_trace"}]
        chosen_infos = copper_matches if copper_matches else matched_infos

        for path_info in chosen_infos:
            selected_path_ids.add(int(path_info["id"]))

        if selected_path_ids:
            selected_path_id = min(selected_path_ids)

        return len(selected_path_ids)

    def render_output_preview(canvas: tk.Canvas, geometry: PreparedGeometry, config: ConverterConfig) -> None:
        width_px = max(canvas.winfo_width(), 100)
        height_px = max(canvas.winfo_height(), 100)
        clear_canvas(canvas, "#f5c3c3", "DXF preview")

        preview_shapes = collect_output_preview_shapes(geometry, config)
        if not preview_shapes:
            canvas.create_text(width_px / 2, height_px / 2, text="No output geometry", fill="#777777", font=("TkDefaultFont", 11))
            return

        all_points = [point for points, _, _, _, _ in preview_shapes for point in points]
        content_bbox = bbox(all_points)
        output_state = preview_view_state["output"]

        draw_mm_grid(
            canvas,
            content_bbox,
            width_px,
            height_px,
            float(output_state["zoom"]),
            float(output_state["pan_x"]),
            float(output_state["pan_y"]),
        )

        for points, line_width, closed, fill_color, outline_color in preview_shapes:
            projected = transform_to_canvas(
                points,
                content_bbox,
                width_px,
                height_px,
                float(output_state["zoom"]),
                float(output_state["pan_x"]),
                float(output_state["pan_y"]),
            )
            draw_polyline(
                canvas,
                projected,
                fill=fill_color,
                outline=outline_color,
                width=line_width,
                closed=closed,
            )

        pcb_width_mm = geometry.canvas_bbox_svg_mm[2] - geometry.canvas_bbox_svg_mm[0]
        pcb_height_mm = geometry.canvas_bbox_svg_mm[3] - geometry.canvas_bbox_svg_mm[1]
        if draw_trace_mode_var.get() and hover_snap_point_mm is not None:
            marker = transform_to_canvas(
                [hover_snap_point_mm],
                content_bbox,
                width_px,
                height_px,
                float(output_state["zoom"]),
                float(output_state["pan_x"]),
                float(output_state["pan_y"]),
            )
            if marker:
                marker_x, marker_y = marker[0]
                canvas.create_oval(marker_x - 4, marker_y - 4, marker_x + 4, marker_y + 4, outline="#00b894", width=2)
                canvas.create_line(marker_x - 8, marker_y, marker_x + 8, marker_y, fill="#00b894", width=1)
                canvas.create_line(marker_x, marker_y - 8, marker_x, marker_y + 8, fill="#00b894", width=1)
                canvas.create_text(
                    marker_x + 10,
                    marker_y - 10,
                    text=f"{hover_snap_point_mm[0]:.3f}, {hover_snap_point_mm[1]:.3f} mm",
                    anchor="sw",
                    fill="#007f63",
                    font=("TkDefaultFont", 8),
                )

        canvas.create_text(
            width_px - 12,
            14,
            text=f"PCB {pcb_width_mm:.3f} x {pcb_height_mm:.3f} mm | zoom {float(output_state['zoom']):.2f}x",
            anchor="ne",
            fill="#444444",
            font=("TkDefaultFont", 9),
        )

    def make_preview_config_key(config: ConverterConfig) -> tuple[object, ...]:
        return (
            config.processing_mode,
            config.mirror_mode,
            config.unit_mode,
            config.curve_step_mm,
            config.hole_pad_max_mm,
            config.hole_min_mm,
            config.hole_max_aspect_ratio,
            config.hole_min_circularity,
            config.hole_diameter_mm,
            config.copper_fill_enabled,
            config.copper_empty_mode,
            config.copper_clearance_mm,
            config.template_lbrn2,
            config.target_width_mm,
            config.target_height_mm,
        )

    def redraw_cached_preview() -> None:
        cached_geometry = preview_cache.get("geometry")
        cached_config = preview_cache.get("config")
        if not isinstance(cached_geometry, PreparedGeometry) or not isinstance(cached_config, ConverterConfig):
            return
        cached_geometry.manual_copper_traces_svg_mm = normalize_manual_traces([list(trace) for trace in manual_copper_traces])
        render_output_preview(dxf_preview_canvas, cached_geometry, cached_config)

    def update_previews() -> None:
        nonlocal preview_job_id
        preview_job_id = None
        svg_text = input_var.get().strip()
        if not svg_text:
            clear_canvas(dxf_preview_canvas, "#ffffff", "Preview")
            preview_status_var.set("Preview: choose an SVG file.")
            return

        svg_path = Path(svg_text).expanduser()
        if not svg_path.is_file():
            clear_canvas(dxf_preview_canvas, "#ffffff", "Preview")
            preview_status_var.set("Preview: invalid SVG path.")
            return

        try:
            root.update_idletasks()
            preview_config = build_gui_config(strict=False)
            config_key = make_preview_config_key(preview_config)
            cached_svg_path = preview_cache.get("svg_path")
            cached_config_key = preview_cache.get("config_key")
            if cached_svg_path == svg_path and cached_config_key == config_key:
                cached_geometry = preview_cache.get("geometry")
                if isinstance(cached_geometry, PreparedGeometry):
                    geometry = cached_geometry
                else:
                    raw_geometry = classify_geometry(svg_path, preview_config)
                    geometry = apply_target_dimensions(raw_geometry, preview_config.target_width_mm, preview_config.target_height_mm)
            else:
                raw_geometry = classify_geometry(svg_path, preview_config)
                geometry = apply_target_dimensions(raw_geometry, preview_config.target_width_mm, preview_config.target_height_mm)
                preview_cache["svg_path"] = svg_path
                preview_cache["config_key"] = config_key
                preview_cache["raw_geometry"] = raw_geometry
                preview_cache["geometry"] = geometry
            geometry.manual_copper_traces_svg_mm = normalize_manual_traces([list(trace) for trace in manual_copper_traces])
            preview_cache["config"] = preview_config
            preview_cache["geometry"] = geometry
            render_output_preview(dxf_preview_canvas, geometry, preview_config)
            width = geometry.canvas_bbox_svg_mm[2] - geometry.canvas_bbox_svg_mm[0]
            height = geometry.canvas_bbox_svg_mm[3] - geometry.canvas_bbox_svg_mm[1]
            preview_status_var.set(f"Preview OK: PCB {width:.3f} x {height:.3f} mm | mode={geometry.detected_mode} | mirror={preview_config.mirror_mode}")
        except Exception as exc:  # noqa: BLE001
            clear_canvas(dxf_preview_canvas, "#ffffff", "Preview")
            preview_status_var.set(f"Preview error: {exc}")

    def schedule_preview_update() -> None:
        nonlocal preview_job_id
        if preview_job_id is not None:
            try:
                root.after_cancel(preview_job_id)
            except ValueError:
                pass
        preview_job_id = root.after(220, update_previews)

    def preview_key_for_canvas(canvas: tk.Canvas) -> str:
        return "output"

    def on_canvas_zoom(canvas: tk.Canvas, delta_steps: int) -> None:
        key = preview_key_for_canvas(canvas)
        state = preview_view_state[key]
        current_zoom = float(state["zoom"])
        zoom_factor = 1.05 ** delta_steps
        state["zoom"] = min(40.0, max(0.1, current_zoom * zoom_factor))
        redraw_cached_preview()

    def on_canvas_drag_start(canvas: tk.Canvas, event) -> None:
        if space_pan_active or middle_pan_active:
            key = preview_key_for_canvas(canvas)
            preview_view_state[key]["drag_last"] = (event.x, event.y)
            return
        if draw_trace_mode_var.get() and event_has_alt_modifier(event):
            shape_mode = shape_draw_mode_var.get().strip().lower()
            if shape_mode in {"circle", "rect"}:
                center_mm = maybe_snap_point(canvas_to_mm(float(event.x), float(event.y)))
                shape_drag_state["active"] = True
                shape_drag_state["center_mm"] = center_mm
                shape_preview_trace.clear()
                return
        if draw_trace_mode_var.get():
            return
        nonlocal selection_drag_active, selection_drag_start
        selection_drag_active = True
        selection_drag_start = (float(event.x), float(event.y))
        clear_selection_box(canvas)

    def on_canvas_drag_move(canvas: tk.Canvas, event) -> None:
        if space_pan_active or middle_pan_active:
            key = preview_key_for_canvas(canvas)
            state = preview_view_state[key]
            drag_last = state.get("drag_last")
            if drag_last is None:
                state["drag_last"] = (event.x, event.y)
                return
            last_x, last_y = drag_last
            state["pan_x"] = float(state["pan_x"]) + (event.x - last_x)
            state["pan_y"] = float(state["pan_y"]) + (event.y - last_y)
            state["drag_last"] = (event.x, event.y)
            redraw_cached_preview()
            return
        if draw_trace_mode_var.get() and bool(shape_drag_state.get("active")):
            center_mm = shape_drag_state.get("center_mm")
            if isinstance(center_mm, tuple) and len(center_mm) == 2:
                drag_point_mm = maybe_snap_point(canvas_to_mm(float(event.x), float(event.y)))
                shape_preview_trace.clear()
                shape_preview_trace.extend(build_shape_trace(center_mm, drag_point_mm))
                redraw_cached_preview()
            return
        if draw_trace_mode_var.get():
            return
        if selection_drag_active and selection_drag_start is not None:
            start_x, start_y = selection_drag_start
            if math.hypot(float(event.x) - start_x, float(event.y) - start_y) >= 4.0:
                update_selection_box(canvas, selection_drag_start, (float(event.x), float(event.y)))
            return
        return

    def on_canvas_drag_end(canvas: tk.Canvas, _event) -> None:
        if space_pan_active or middle_pan_active:
            key = preview_key_for_canvas(canvas)
            preview_view_state[key]["drag_last"] = None
            return
        nonlocal selected_manual_trace_index
        nonlocal selection_drag_active, selection_drag_start
        if draw_trace_mode_var.get() and bool(shape_drag_state.get("active")):
            shape_drag_state["active"] = False
            shape_drag_state["center_mm"] = None
            closed_shape = close_trace_loop(list(shape_preview_trace))
            if closed_shape:
                push_undo_state()
                manual_copper_traces.append(closed_shape)
                selected_manual_trace_index = len(manual_copper_traces) - 1
            shape_preview_trace.clear()
            redraw_cached_preview()
            return
        if selection_drag_active and selection_drag_start is not None:
            start_px = selection_drag_start
            end_px = (float(_event.x), float(_event.y)) if _event is not None else start_px
            moved_distance = math.hypot(end_px[0] - start_px[0], end_px[1] - start_px[1])
            clear_selection_box(canvas)
            selection_drag_active = False
            selection_drag_start = None
            if moved_distance < 4.0:
                click_result = on_canvas_select_trace(_event)
                if click_result == "break":
                    return
            else:
                rect_mm = normalized_rect(canvas_to_mm(start_px[0], start_px[1]), canvas_to_mm(end_px[0], end_px[1]))
                selected_count = select_paths_in_rect(rect_mm)
                if selected_count == 0:
                    status_var.set("No paths inside selection box")
                else:
                    status_var.set(f"Selected {selected_count} path(s) in box")
                redraw_cached_preview()
            return
        key = preview_key_for_canvas(canvas)
        preview_view_state[key]["drag_last"] = None

    def on_canvas_add_trace_point(event) -> None:
        if space_pan_active or middle_pan_active:
            return
        if not draw_trace_mode_var.get():
            return
        if event_has_alt_modifier(event):
            return
        nonlocal selected_manual_trace_index
        push_undo_state()
        point_mm = maybe_snap_point(canvas_to_mm(float(event.x), float(event.y)))
        active_manual_trace.append(point_mm)
        selected_manual_trace_index = None
        redraw_cached_preview()

    def on_canvas_finish_trace(_event) -> None:
        if not draw_trace_mode_var.get():
            return
        nonlocal selected_manual_trace_index
        closed_trace = close_trace_loop(list(active_manual_trace))
        if not closed_trace:
            active_manual_trace.clear()
            redraw_cached_preview()
            return
        push_undo_state()
        manual_copper_traces.append(closed_trace)
        selected_manual_trace_index = len(manual_copper_traces) - 1
        active_manual_trace.clear()
        redraw_cached_preview()

    def undo_trace_edit() -> None:
        if not undo_stack:
            return
        redo_stack.append(snapshot_trace_state())
        restore_trace_state(undo_stack.pop())
        redraw_cached_preview()

    def redo_trace_edit() -> None:
        if not redo_stack:
            return
        undo_stack.append(snapshot_trace_state())
        restore_trace_state(redo_stack.pop())
        redraw_cached_preview()

    def point_to_segment_distance_mm(point: tuple[float, float], start: tuple[float, float], end: tuple[float, float]) -> float:
        px, py = point
        x1, y1 = start
        x2, y2 = end
        dx = x2 - x1
        dy = y2 - y1
        if abs(dx) <= 1e-12 and abs(dy) <= 1e-12:
            return math.hypot(px - x1, py - y1)
        t = ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)
        t = max(0.0, min(1.0, t))
        proj_x = x1 + t * dx
        proj_y = y1 + t * dy
        return math.hypot(px - proj_x, py - proj_y)

    def select_trace_near_point(point_mm: tuple[float, float], max_distance_px: float = 12.0) -> bool:
        nonlocal selected_manual_trace_index
        scale = max(float(preview_render_context["scale"]), 1e-9)
        max_distance_mm = max_distance_px / scale
        best_index: int | None = None
        best_distance = float("inf")
        for trace_index, trace in enumerate(manual_copper_traces):
            if len(trace) < 2:
                continue
            for point_index in range(len(trace) - 1):
                dist = point_to_segment_distance_mm(point_mm, trace[point_index], trace[point_index + 1])
                if dist < best_distance:
                    best_distance = dist
                    best_index = trace_index
        if best_index is not None and best_distance <= max_distance_mm:
            selected_manual_trace_index = best_index
            redraw_cached_preview()
            return True
        selected_manual_trace_index = None
        redraw_cached_preview()
        return False

    def delete_selected_trace() -> None:
        nonlocal selected_manual_trace_index
        if selected_manual_trace_index is None:
            return
        if selected_manual_trace_index < 0 or selected_manual_trace_index >= len(manual_copper_traces):
            selected_manual_trace_index = None
            redraw_cached_preview()
            return
        push_undo_state()
        del manual_copper_traces[selected_manual_trace_index]
        if selected_manual_trace_index >= len(manual_copper_traces):
            selected_manual_trace_index = len(manual_copper_traces) - 1 if manual_copper_traces else None
        redraw_cached_preview()

    def get_trace_sidecar_path() -> Path | None:
        svg_text = input_var.get().strip()
        if not svg_text:
            return None
        svg_path = Path(svg_text).expanduser()
        if not svg_path.exists():
            return None
        return svg_path.with_suffix(".manual_traces.json")

    def save_manual_traces() -> None:
        sidecar = get_trace_sidecar_path()
        if sidecar is None:
            messagebox.showerror("Save traces", "Choose a valid SVG first.")
            return
        payload = {
            "version": 1,
            "manual_copper_traces_svg_mm": normalize_manual_traces(manual_copper_traces),
        }
        sidecar.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        status_var.set(f"Saved manual traces: {sidecar.name}")

    def load_manual_traces() -> None:
        nonlocal selected_manual_trace_index
        sidecar = get_trace_sidecar_path()
        if sidecar is None:
            messagebox.showerror("Load traces", "Choose a valid SVG first.")
            return
        if not sidecar.is_file():
            messagebox.showerror("Load traces", f"Trace sidecar not found: {sidecar.name}")
            return
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        raw_traces = data.get("manual_copper_traces_svg_mm", [])
        loaded: list[list[tuple[float, float]]] = []
        for trace in raw_traces:
            if not isinstance(trace, list):
                continue
            cleaned_trace: list[tuple[float, float]] = []
            for point in trace:
                if not isinstance(point, list | tuple) or len(point) != 2:
                    continue
                try:
                    cleaned_trace.append((float(point[0]), float(point[1])))
                except (TypeError, ValueError):
                    continue
            closed_trace = close_trace_loop(cleaned_trace)
            if closed_trace:
                loaded.append(closed_trace)
        push_undo_state()
        active_manual_trace.clear()
        manual_copper_traces.clear()
        manual_copper_traces.extend(normalize_manual_traces(loaded))
        selected_manual_trace_index = len(manual_copper_traces) - 1 if manual_copper_traces else None
        redraw_cached_preview()
        status_var.set(f"Loaded {len(loaded)} manual traces from {sidecar.name}")

    def on_canvas_motion(event) -> None:
        nonlocal hover_snap_point_mm
        if not draw_trace_mode_var.get():
            if hover_snap_point_mm is not None:
                hover_snap_point_mm = None
                redraw_cached_preview()
            return
        snapped = maybe_snap_point(canvas_to_mm(float(event.x), float(event.y)))
        if hover_snap_point_mm is None or distance(hover_snap_point_mm, snapped) > 1e-6:
            hover_snap_point_mm = snapped
            redraw_cached_preview()

    def on_canvas_select_trace(event):
        nonlocal selected_path_id, current_edit_layer, edit_tool_mode
        if space_pan_active or middle_pan_active:
            return None
        if draw_trace_mode_var.get():
            return None
        point_mm = canvas_to_mm(float(event.x), float(event.y))
        
        # Handle cut tool mode
        if edit_tool_mode == "cut" and selected_path_id is not None:
            cut_path_at_point(selected_path_id, point_mm)
            edit_tool_mode = None
            return "break"
        
        # Find closest path
        min_distance = float("inf")
        closest_path_id = None
        closest_layer = None
        
        for path_info in all_preview_paths:
            points = path_info["points"]
            if len(points) < 2:
                continue
            for i in range(len(points) - 1):
                dist = point_to_segment_distance_mm(point_mm, points[i], points[i + 1])
                if dist < min_distance:
                    min_distance = dist
                    closest_path_id = path_info["id"]
                    closest_layer = path_info["layer"]
        
        select_tolerance_mm = max(4.0 / max(float(preview_render_context["scale"]), 1e-9), 0.08)
        if closest_path_id is not None and min_distance <= select_tolerance_mm:
            if (event.state & 0x1) and closest_layer not in {"copper", "manual_trace"}:
                status_var.set("Shift multi-select is only for copper/manual copper paths")
                return "break"
            # Check if shift+click for multi-select
            if event.state & 0x1:
                if closest_path_id in selected_path_ids:
                    selected_path_ids.discard(closest_path_id)
                    status_var.set(f"Deselected ID {closest_path_id} | Selected: {len(selected_path_ids)}")
                else:
                    selected_path_ids.add(closest_path_id)
                    status_var.set(f"Added ID {closest_path_id} | Total: {len(selected_path_ids)}")
            else:
                selected_path_id = closest_path_id
                current_edit_layer = closest_layer
                selected_path_ids.clear()
                status_var.set(f"Selected: {closest_layer} (ID: {closest_path_id}) | {min_distance:.3f}mm")
            redraw_cached_preview()
        else:
            selected_path_id = None
            selected_path_ids.clear()
            status_var.set("No path selected")
            redraw_cached_preview()
        
        return "break"

    def on_canvas_left_press(event) -> None:
        on_canvas_drag_start(dxf_preview_canvas, event)

    def on_canvas_left_motion(event) -> None:
        on_canvas_drag_move(dxf_preview_canvas, event)

    def on_canvas_left_release(event) -> None:
        on_canvas_drag_end(dxf_preview_canvas, event)

    def reset_canvas_view(canvas: tk.Canvas) -> None:
        key = preview_key_for_canvas(canvas)
        preview_view_state[key]["zoom"] = 1.0
        preview_view_state[key]["pan_x"] = 0.0
        preview_view_state[key]["pan_y"] = 0.0
        preview_view_state[key]["drag_last"] = None
        redraw_cached_preview()

    def on_space_press(_event) -> None:
        nonlocal space_pan_active
        space_pan_active = True
        dxf_preview_canvas.configure(cursor="fleur")

    def on_space_release(_event) -> None:
        nonlocal space_pan_active
        space_pan_active = False
        preview_view_state["output"]["drag_last"] = None
        dxf_preview_canvas.configure(cursor="")

    def on_middle_press(event) -> None:
        nonlocal middle_pan_active
        middle_pan_active = True
        dxf_preview_canvas.configure(cursor="fleur")
        on_canvas_drag_start(dxf_preview_canvas, event)

    def on_middle_move(event) -> None:
        if not middle_pan_active:
            return
        on_canvas_drag_move(dxf_preview_canvas, event)

    def on_middle_release(event) -> None:
        nonlocal middle_pan_active
        on_canvas_drag_end(dxf_preview_canvas, event)
        middle_pan_active = False
        if not space_pan_active:
            dxf_preview_canvas.configure(cursor="")

    def run_conversion() -> None:
        try:
            svg_path = Path(input_var.get()).expanduser()
            output_dir = Path(output_var.get()).expanduser()
            if not svg_path.is_file():
                raise ValueError("Pick a valid SVG file first.")
            if not output_var.get():
                raise ValueError("Pick an output folder.")

            config = build_gui_config(strict=True)
            geometry = classify_geometry(svg_path, config)
            geometry = apply_target_dimensions(geometry, config.target_width_mm, config.target_height_mm)
            geometry.manual_copper_traces_svg_mm = normalize_manual_traces([list(trace) for trace in manual_copper_traces])
            output_dir.mkdir(parents=True, exist_ok=True)
            stem = svg_path.stem
            dxf_path = output_dir / f"{stem}.dxf"
            lbrn2_path = output_dir / f"{stem}.lbrn2"
            write_dxf(dxf_path, geometry, config)
            write_lbrn2(lbrn2_path, geometry, config)
            detected_mode = geometry.detected_mode
            status_var.set(f"Created {dxf_path.name} and {lbrn2_path.name} using {detected_mode} mode")
            messagebox.showinfo(
                "Conversion complete",
                (
                    f"Mode: {detected_mode}\n"
                    f"DXF: {dxf_path}\n"
                    f"LightBurn: {lbrn2_path}\n"
                ),
            )
        except Exception as exc:  # noqa: BLE001
            status_var.set(str(exc))
            messagebox.showerror("Conversion failed", str(exc))

    frame = ttk.Frame(root, padding=16)
    frame.pack(fill="both", expand=True)

    ttk.Label(frame, text="Input SVG").grid(row=0, column=0, sticky="w", pady=4)
    input_entry = ttk.Entry(frame, textvariable=input_var, width=72)
    input_entry.grid(row=0, column=1, sticky="ew", pady=4)
    ttk.Button(frame, text="Browse", command=browse_input).grid(row=0, column=2, padx=(8, 0), pady=4)

    ttk.Label(frame, text="Output Folder").grid(row=1, column=0, sticky="w", pady=4)
    ttk.Entry(frame, textvariable=output_var, width=72).grid(row=1, column=1, sticky="ew", pady=4)
    ttk.Button(frame, text="Browse", command=browse_output).grid(row=1, column=2, padx=(8, 0), pady=4)

    dimension_row = ttk.Frame(frame)
    dimension_row.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(4, 6))
    ttk.Label(dimension_row, text="Custom Output Width (mm)").pack(side="left")
    ttk.Entry(dimension_row, textvariable=target_width_var, width=12).pack(side="left", padx=(6, 12))
    ttk.Label(dimension_row, text="Custom Output Height (mm)").pack(side="left")
    ttk.Entry(dimension_row, textvariable=target_height_var, width=12).pack(side="left", padx=(6, 0))

    previews = ttk.Frame(frame)
    previews.grid(row=3, column=0, columnspan=3, sticky="nsew", pady=(6, 6))
    previews.rowconfigure(1, weight=1)
    previews.columnconfigure(0, weight=1)
    previews.columnconfigure(1, weight=0)

    ttk.Label(previews, text="DXF Preview").grid(row=0, column=0, sticky="w", padx=(0, 6), pady=(0, 4))

    preview_right = ttk.Frame(previews, padding=8)
    preview_right.grid(row=1, column=0, sticky="nsew")
    preview_right.rowconfigure(0, weight=1)
    preview_right.columnconfigure(0, weight=1)

    layer_panel = ttk.LabelFrame(previews, text="Layers", padding=8)
    layer_panel.grid(row=1, column=1, sticky="ns", padx=(6, 0))
    ttk.Button(layer_panel, text="All On", command=lambda: set_all_layers_visible(True)).pack(fill="x", pady=(0, 4))
    ttk.Button(layer_panel, text="All Off", command=lambda: set_all_layers_visible(False)).pack(fill="x", pady=(0, 6))
    layer_checks_frame = ttk.Frame(layer_panel)
    layer_checks_frame.pack(fill="both", expand=True)

    dxf_preview_canvas = tk.Canvas(preview_right, width=1120, height=420, background="#ffffff", highlightthickness=1, highlightbackground="#d0d0d0")
    dxf_preview_canvas.grid(row=0, column=0, sticky="nsew")

    dxf_preview_canvas.bind("<MouseWheel>", lambda event, c=dxf_preview_canvas: on_canvas_zoom(c, int(event.delta / 120) if event.delta else 0))
    dxf_preview_canvas.bind("<Button-4>", lambda _event, c=dxf_preview_canvas: on_canvas_zoom(c, 1))
    dxf_preview_canvas.bind("<Button-5>", lambda _event, c=dxf_preview_canvas: on_canvas_zoom(c, -1))
    dxf_preview_canvas.bind("<ButtonPress-1>", on_canvas_left_press)
    dxf_preview_canvas.bind("<B1-Motion>", on_canvas_left_motion)
    dxf_preview_canvas.bind("<ButtonRelease-1>", on_canvas_left_release)
    dxf_preview_canvas.bind("<Double-Button-1>", lambda _event, c=dxf_preview_canvas: reset_canvas_view(c))
    dxf_preview_canvas.bind("<Button-3>", on_canvas_finish_trace, add="+")
    dxf_preview_canvas.bind("<Control-Button-1>", on_canvas_select_trace)
    dxf_preview_canvas.bind("<Alt-ButtonPress-1>", lambda event, c=dxf_preview_canvas: on_canvas_drag_start(c, event), add="+")
    dxf_preview_canvas.bind("<Alt-B1-Motion>", lambda event, c=dxf_preview_canvas: on_canvas_drag_move(c, event), add="+")
    dxf_preview_canvas.bind("<Alt-ButtonRelease-1>", lambda event, c=dxf_preview_canvas: on_canvas_drag_end(c, event), add="+")
    dxf_preview_canvas.bind("<ButtonPress-2>", on_middle_press)
    dxf_preview_canvas.bind("<B2-Motion>", on_middle_move)
    dxf_preview_canvas.bind("<ButtonRelease-2>", on_middle_release)
    dxf_preview_canvas.bind("<Motion>", on_canvas_motion)

    ttk.Label(frame, textvariable=preview_status_var).grid(row=4, column=0, columnspan=3, sticky="w", pady=(4, 2))

    def set_edit_layer(layer: str) -> None:
        nonlocal current_edit_layer
        current_edit_layer = layer
        status_var.set(f"Edit layer: {layer}")
    
    def find_path_by_id(path_id: int) -> dict | None:
        """Find path info by ID from all_preview_paths"""
        for path_info in all_preview_paths:
            if path_info["id"] == path_id:
                return path_info
        return None
    
    def cut_path_at_point(path_id: int, point_mm: tuple[float, float]) -> bool:
        """Cut selected path at clicked point, creating two segments"""
        path_info = find_path_by_id(path_id)
        if not path_info:
            status_var.set("Path not found")
            return False
        
        points = list(path_info["points"])
        if len(points) < 2:
            status_var.set("Cannot cut: path too short")
            return False
        
        # Find closest segment
        min_dist = float("inf")
        closest_seg_idx = -1
        closest_t = 0.0
        
        for i in range(len(points) - 1):
            p1, p2 = points[i], points[i + 1]
            # Find closest point on segment
            dx = p2[0] - p1[0]
            dy = p2[1] - p1[1]
            if abs(dx) <= 1e-12 and abs(dy) <= 1e-12:
                dist = distance(point_mm, p1)
                if dist < min_dist:
                    min_dist = dist
                    closest_seg_idx = i
                    closest_t = 0.5
            else:
                t = ((point_mm[0] - p1[0]) * dx + (point_mm[1] - p1[1]) * dy) / (dx * dx + dy * dy)
                t = max(0.0, min(1.0, t))
                proj = (p1[0] + t * dx, p1[1] + t * dy)
                dist = distance(point_mm, proj)
                if dist < min_dist:
                    min_dist = dist
                    closest_seg_idx = i
                    closest_t = t
        
        if closest_seg_idx < 0 or min_dist > 0.5:
            status_var.set(f"No segment within 0.5mm (closest: {min_dist:.3f}mm)")
            return False
        
        # Insert cut point if not at endpoint
        if 0.01 < closest_t < 0.99:
            p1 = points[closest_seg_idx]
            p2 = points[closest_seg_idx + 1]
            cut_point = (p1[0] + closest_t * (p2[0] - p1[0]), p1[1] + closest_t * (p2[1] - p1[1]))
            points.insert(closest_seg_idx + 1, cut_point)
        
        # Create two new paths
        segment1 = points[:closest_seg_idx + 2]
        segment2 = points[closest_seg_idx + 1:]
        
        if len(segment1) >= 2 and len(segment2) >= 2:
            # Add new paths
            path_id_new1 = max((p["id"] for p in all_preview_paths), default=0) + 1
            path_id_new2 = path_id_new1 + 1
            
            all_preview_paths.append({"id": path_id_new1, "points": segment1, "layer": path_info["layer"], "color": path_info["color"]})
            all_preview_paths.append({"id": path_id_new2, "points": segment2, "layer": path_info["layer"], "color": path_info["color"]})
            
            # Remove original
            all_preview_paths[:] = [p for p in all_preview_paths if p["id"] != path_id]
            
            selected_path_ids.clear()
            status_var.set(f"Cut path at {min_dist:.3f}mm | Created segments {path_id_new1}, {path_id_new2}")
            redraw_cached_preview()
            return True
        
        status_var.set("Segments too short after cut")
        return False
    
    def join_paths(path_id1: int, path_id2: int) -> bool:
        """Join two paths by connecting nearest endpoints"""
        path_info1 = find_path_by_id(path_id1)
        path_info2 = find_path_by_id(path_id2)
        
        if not path_info1 or not path_info2:
            status_var.set("One or both paths not found")
            return False
        
        points1 = list(path_info1["points"])
        points2 = list(path_info2["points"])
        
        if len(points1) < 2 or len(points2) < 2:
            status_var.set("Paths too short to join")
            return False
        
        # Find closest endpoints
        endpoints = [
            ("start1", points1[0], 0, True),
            ("end1", points1[-1], 0, False),
            ("start2", points2[0], 1, True),
            ("end2", points2[-1], 1, False),
        ]
        
        min_dist = float("inf")
        best_config = None
        
        for i, (name_a, pt_a, idx_a, is_start_a) in enumerate(endpoints):
            for j, (name_b, pt_b, idx_b, is_start_b) in enumerate(endpoints):
                if idx_a == idx_b:
                    continue
                dist = distance(pt_a, pt_b)
                if dist < min_dist:
                    min_dist = dist
                    best_config = (idx_a, is_start_a, idx_b, is_start_b, pt_a, pt_b)
        
        if best_config is None or min_dist > 2.0:
            status_var.set(f"Endpoints too far apart: {min_dist:.3f}mm (max 2.0mm)")
            return False
        
        idx_a, is_start_a, idx_b, is_start_b, pt_a, pt_b = best_config
        
        # Create joined path
        if idx_a == 0:
            seg_a = points1
        else:
            seg_a = points2
        
        if idx_b == 0:
            seg_b = points2
        else:
            seg_b = points1
        
        # Orient segments to connect
        if not is_start_a:
            seg_a = seg_a[::-1]
        if is_start_b:
            seg_b = seg_b[::-1]
        
        joined = seg_a + seg_b
        
        # Add bridge point if gap exists
        if min_dist > 0.01:
            joined.insert(len(seg_a), pt_a)
        
        path_id_new = max((p["id"] for p in all_preview_paths), default=0) + 1
        all_preview_paths.append({"id": path_id_new, "points": joined, "layer": path_info1["layer"], "color": path_info1["color"]})
        all_preview_paths[:] = [p for p in all_preview_paths if p["id"] not in (path_id1, path_id2)]
        
        selected_path_ids.clear()
        status_var.set(f"Joined paths (gap: {min_dist:.3f}mm) | New ID: {path_id_new}")
        redraw_cached_preview()
        return True
    
    def split_points_at_cut(points: list[tuple[float, float]], cut_point: tuple[float, float]) -> tuple[list[tuple[float, float]], list[tuple[float, float]]] | None:
        working_points = dedupe_points(list(points))
        if len(working_points) < 2:
            return None
        if distance(working_points[0], working_points[-1]) <= 1e-6:
            working_points = working_points[:-1]
        if len(working_points) < 2:
            return None

        min_dist = float("inf")
        cut_index = -1
        cut_t = 0.0
        for index in range(len(working_points) - 1):
            start_point = working_points[index]
            end_point = working_points[index + 1]
            dx = end_point[0] - start_point[0]
            dy = end_point[1] - start_point[1]
            if abs(dx) <= 1e-12 and abs(dy) <= 1e-12:
                continue
            t = ((cut_point[0] - start_point[0]) * dx + (cut_point[1] - start_point[1]) * dy) / (dx * dx + dy * dy)
            t = max(0.0, min(1.0, t))
            proj = (start_point[0] + t * dx, start_point[1] + t * dy)
            dist = distance(proj, cut_point)
            if dist < min_dist:
                min_dist = dist
                cut_index = index
                cut_t = t

        if cut_index < 0:
            return None

        projected_cut = cut_point
        if 0.01 < cut_t < 0.99:
            start_point = working_points[cut_index]
            end_point = working_points[cut_index + 1]
            projected_cut = (
                start_point[0] + cut_t * (end_point[0] - start_point[0]),
                start_point[1] + cut_t * (end_point[1] - start_point[1]),
            )
            working_points.insert(cut_index + 1, projected_cut)
        elif distance(working_points[cut_index], cut_point) <= distance(working_points[cut_index + 1], cut_point):
            projected_cut = working_points[cut_index]
        else:
            projected_cut = working_points[cut_index + 1]

        prefix = working_points[: cut_index + 2]
        suffix = working_points[cut_index + 1 :]
        if len(prefix) < 2 or len(suffix) < 2:
            return None
        if distance(prefix[-1], projected_cut) > 1e-6:
            prefix = prefix + [projected_cut]
        if distance(suffix[0], projected_cut) > 1e-6:
            suffix = [projected_cut] + suffix
        return (dedupe_points(prefix), dedupe_points(suffix))

    def merge_two_selected_paths(path_info_a: dict, path_info_b: dict) -> list[tuple[float, float]] | None:
        points_a = list(path_info_a.get("points", []))
        points_b = list(path_info_b.get("points", []))
        if len(points_a) < 2 or len(points_b) < 2:
            return None

        line_a = points_to_linestring(points_a, bool(path_info_a.get("closed", False)))
        line_b = points_to_linestring(points_b, bool(path_info_b.get("closed", False)))
        if line_a is None or line_b is None:
            return None

        intersection = line_a.intersection(line_b)
        cut_point: tuple[float, float] | None = None

        if intersection.is_empty:
            return None
        if intersection.geom_type == "Point":
            cut_point = (float(intersection.x), float(intersection.y))
        elif intersection.geom_type == "MultiPoint":
            point_candidates = list(intersection.geoms)
            if point_candidates:
                best_point = max(point_candidates, key=lambda candidate: candidate.distance(Point(line_a.centroid.x, line_a.centroid.y)) + candidate.distance(Point(line_b.centroid.x, line_b.centroid.y)))
                cut_point = (float(best_point.x), float(best_point.y))
        elif intersection.geom_type in {"LineString", "MultiLineString"}:
            representative = intersection.representative_point()
            cut_point = (float(representative.x), float(representative.y))
        elif intersection.geom_type == "GeometryCollection":
            for geometry_part in intersection.geoms:
                if geometry_part.geom_type == "Point":
                    cut_point = (float(geometry_part.x), float(geometry_part.y))
                    break

        if cut_point is None:
            return None

        split_a = split_points_at_cut(points_a, cut_point)
        split_b = split_points_at_cut(points_b, cut_point)
        if split_a is None or split_b is None:
            return None

        candidates_a = list(split_a)
        candidates_b = list(split_b)

        best_candidate: tuple[list[tuple[float, float]], list[tuple[float, float]]] | None = None
        best_distance = float("inf")
        for candidate_a in candidates_a:
            free_end_a = candidate_a[0] if distance(candidate_a[-1], cut_point) <= 1e-6 else candidate_a[-1]
            oriented_a = candidate_a if distance(candidate_a[-1], cut_point) <= 1e-6 else list(reversed(candidate_a))
            for candidate_b in candidates_b:
                free_end_b = candidate_b[0] if distance(candidate_b[-1], cut_point) <= 1e-6 else candidate_b[-1]
                oriented_b = candidate_b if distance(candidate_b[0], cut_point) <= 1e-6 else list(reversed(candidate_b))
                join_distance = distance(free_end_a, free_end_b)
                if join_distance < best_distance:
                    best_distance = join_distance
                    best_candidate = (oriented_a, oriented_b)

        if best_candidate is None:
            return None

        first_segment, second_segment = best_candidate
        merged_points = dedupe_points(first_segment + second_segment[1:])
        if len(merged_points) < 2:
            return None
        return merged_points

    def union_selected_paths() -> bool:
        """Merge selected copper paths by cutting the crossing and stitching the closest ends."""
        nonlocal selected_path_id
        if len(selected_path_ids) < 2:
            status_var.set("Select 2+ copper paths to merge")
            return False

        selected_infos: list[dict] = []
        for path_id in sorted(selected_path_ids):
            info = find_path_by_id(path_id)
            if info is None:
                continue
            if info.get("layer") not in {"copper", "manual_trace"}:
                continue
            selected_infos.append(info)

        if len(selected_infos) < 2:
            status_var.set("Select at least 2 copper/manual paths")
            return False

        push_undo_state()

        merged_points = list(selected_infos[0].get("points", []))
        merged_info = selected_infos[0]
        for next_info in selected_infos[1:]:
            merged = merge_two_selected_paths(merged_info, next_info)
            if merged is None:
                path_a = list(merged_info.get("points", []))
                path_b = list(next_info.get("points", []))
                if len(path_a) >= 2 and len(path_b) >= 2:
                    end_pairs = [
                        (path_a[0], False, path_b[0], True),
                        (path_a[0], False, path_b[-1], False),
                        (path_a[-1], True, path_b[0], True),
                        (path_a[-1], True, path_b[-1], False),
                    ]
                    best_pair = min(end_pairs, key=lambda item: distance(item[0], item[2]))
                    first_point, first_is_end, second_point, second_is_end = best_pair
                    if first_is_end:
                        path_a = list(reversed(path_a))
                    if not second_is_end:
                        path_b = list(reversed(path_b))
                    merged = dedupe_points(path_a + path_b)
            if merged is None or len(merged) < 2:
                status_var.set("Unable to merge selected paths")
                return False
            merged_info = {
                "points": merged,
                "layer": "manual_trace",
                "closed": False,
            }
            merged_points = merged

        manual_copper_traces.clear()
        manual_copper_traces.append(close_trace_loop(merged_points) or merged_points)

        selected_path_id = None
        selected_path_ids.clear()
        redraw_cached_preview()
        status_var.set("Merged selected copper paths")
        return True

    def duplicate_selected_to_copper() -> None:
        target_ids = sorted(selected_path_ids) if selected_path_ids else ([selected_path_id] if selected_path_id is not None else [])
        if not target_ids:
            status_var.set("Select at least one path to duplicate")
            return

        appended = 0
        push_undo_state()
        for path_id in target_ids:
            info = find_path_by_id(path_id)
            if info is None:
                continue
            closed = close_trace_loop(list(info.get("points", [])))
            if not closed:
                continue
            manual_copper_traces.append(closed)
            appended += 1

        if appended == 0:
            status_var.set("No valid closed path was duplicated")
            return
        status_var.set(f"Duplicated {appended} path(s) into manual copper layer")
        redraw_cached_preview()

    def duplicate_all_solder_to_copper() -> None:
        solder_infos = [info for info in all_preview_paths if info.get("layer") == "solder"]
        if not solder_infos:
            status_var.set("No solder pad paths found in current preview")
            return

        push_undo_state()
        appended = 0
        for info in solder_infos:
            closed = close_trace_loop(list(info.get("points", [])))
            if not closed:
                continue
            manual_copper_traces.append(closed)
            appended += 1

        if appended == 0:
            status_var.set("No valid solder pad paths could be duplicated")
            return
        status_var.set(f"Duplicated all solder pads: {appended} path(s) into manual copper layer")
        redraw_cached_preview()
    
    def clear_selection() -> None:
        """Clear all selections"""
        nonlocal selected_path_id
        selected_path_id = None
        selected_path_ids.clear()
        status_var.set("Selection cleared")
        redraw_cached_preview()

    trace_tools_row = ttk.Frame(frame)
    trace_tools_row.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(6, 0))
    ttk.Button(trace_tools_row, text="Convert", command=run_conversion).pack(side="left")
    ttk.Checkbutton(trace_tools_row, text="Draw trace", variable=draw_trace_mode_var).pack(side="left", padx=(12, 0))
    ttk.Label(trace_tools_row, text="Shape").pack(side="left", padx=(8, 0))
    ttk.Combobox(
        trace_tools_row,
        width=12,
        textvariable=shape_draw_mode_var,
        values=("none", "circle", "rect"),
        state="readonly",
    ).pack(side="left", padx=(4, 0))
    ttk.Label(trace_tools_row, text="Alt+Left Drag = size shape").pack(side="left", padx=(10, 0))
    ttk.Button(trace_tools_row, text="Finish trace", command=lambda: on_canvas_finish_trace(None)).pack(side="left", padx=(8, 0))
    ttk.Button(trace_tools_row, text="Undo", command=undo_trace_edit).pack(side="left", padx=(6, 0))
    ttk.Button(trace_tools_row, text="Redo", command=redo_trace_edit).pack(side="left", padx=(6, 0))
    ttk.Button(trace_tools_row, text="Duplicate to Copper", command=duplicate_selected_to_copper).pack(side="left", padx=(6, 0))
    ttk.Button(trace_tools_row, text="All Solder -> Copper", command=duplicate_all_solder_to_copper).pack(side="left", padx=(6, 0))
    ttk.Button(trace_tools_row, text="Save traces", command=save_manual_traces).pack(side="left", padx=(6, 0))
    ttk.Button(trace_tools_row, text="Load traces", command=load_manual_traces).pack(side="left", padx=(6, 0))

    action_row = ttk.Frame(frame)
    action_row.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(6, 0))
    ttk.Label(action_row, text="Edit Layer:").pack(side="left")
    ttk.Button(action_row, text="Copper", command=lambda: set_edit_layer("copper")).pack(side="left", padx=(6, 0))
    ttk.Button(action_row, text="Solder", command=lambda: set_edit_layer("solder")).pack(side="left", padx=(3, 0))
    ttk.Button(action_row, text="Outline", command=lambda: set_edit_layer("outline")).pack(side="left", padx=(3, 0))
    ttk.Separator(action_row, orient="vertical").pack(side="left", padx=(10, 10), fill="y")
    
    def start_cut_tool() -> None:
        nonlocal edit_tool_mode
        if selected_path_id is None:
            status_var.set("Select path first")
            return
        edit_tool_mode = "cut"
        status_var.set(f"Cut mode: Click on path {selected_path_id}")
    
    def start_join_tool() -> None:
        if len(selected_path_ids) != 2:
            status_var.set("Select 2 paths to join")
            return
        ids = list(selected_path_ids)
        join_paths(ids[0], ids[1])
    
    ttk.Button(action_row, text="Cut", command=start_cut_tool).pack(side="left", padx=(3, 0))
    ttk.Button(action_row, text="Join", command=start_join_tool).pack(side="left", padx=(3, 0))
    ttk.Button(action_row, text="Merge Copper Paths", command=union_selected_paths).pack(side="left", padx=(3, 0))
    ttk.Button(action_row, text="Clear", command=clear_selection).pack(side="left", padx=(3, 0))

    ttk.Label(action_row, textvariable=status_var).pack(side="left", padx=(12, 0))

    def on_control_changed(*_args) -> None:
        schedule_preview_update()

    for variable in (
        input_var,
        target_width_var,
        target_height_var,
        snap_trace_var,
        snap_grid_mm_var,
    ):
        variable.trace_add("write", on_control_changed)

    root.bind("<Control-z>", lambda _event: undo_trace_edit())
    root.bind("<Control-y>", lambda _event: redo_trace_edit())
    root.bind("<Delete>", lambda _event: delete_selected_trace())
    root.bind("<KeyPress-space>", on_space_press)
    root.bind("<KeyRelease-space>", on_space_release)

    dxf_preview_canvas.bind("<Configure>", lambda _event: schedule_preview_update())

    frame.columnconfigure(1, weight=1)
    frame.rowconfigure(3, weight=1)
    schedule_preview_update()
    root.mainloop()
    return 0


def main() -> int:
    args = parse_args()
    if len(sys.argv) == 1:
        return launch_gui()

    if not args.input or not args.output_dir:
        print("--input and --output-dir are required in CLI mode.", file=sys.stderr)
        return 2

    try:
        config = build_config(args)
        dxf_path, lbrn2_path, detected_mode = convert(args.input.expanduser(), args.output_dir.expanduser(), args.basename, config)
        print(f"DXF: {dxf_path}")
        print(f"LightBurn: {lbrn2_path}")
        print(f"Mode: {detected_mode}")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
