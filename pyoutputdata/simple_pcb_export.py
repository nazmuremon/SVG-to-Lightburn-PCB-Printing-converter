from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import ezdxf

from lightburn_converter import (
    BOARD_CUT_INDEX,
    DXF_HOLE_CUT_LAYER,
    DXF_SOLDER_POINTS_LAYER,
    HOLE_CUT_INDEX,
    SOLDER_POINTS_CUT_INDEX,
    ConverterConfig,
    PreparedGeometry,
    add_closed_polyline,
    add_hatch_region,
    append_lightburn_fill_region,
    append_lightburn_group,
    append_lightburn_path,
    apply_target_dimensions,
    build_solder_pad_fill_regions,
    build_solder_pad_paths,
    classify_geometry,
    get_lightburn_root,
    to_dxf_coords,
    to_lbrn_coords,
)


DXF_BOARD_OUTLINE_LAYER = "BOARD_OUTLINE"


def _round_point(point: tuple[float, float], digits: int = 6) -> list[float]:
    return [round(float(point[0]), digits), round(float(point[1]), digits)]


def _round_path(points: list[tuple[float, float]], digits: int = 6) -> list[list[float]]:
    return [_round_point(point, digits) for point in points]


def selected_geometry_data(geometry: PreparedGeometry) -> dict[str, Any]:
    """Return only board outline, drill holes, and one solder-pad shape per pad in SVG-mm space."""
    outline_paths = []
    if geometry.outline is not None:
        outline_paths.append(_round_path(geometry.outline.points_svg_mm))

    # Keep only ONE solder-pad representation. The older version exported
    # both closed polyline pad paths and hatch/fill pad regions, so the
    # SOLDER_PADS layer looked duplicated in LightBurn.
    #
    # Fill regions are the canonical solder-pad shape here because they keep
    # full closed pad geometry and any internal holes.
    solder_pad_regions = [
        {
            "exterior": _round_path(region.exterior_svg_mm),
            "holes": [_round_path(hole) for hole in region.holes_svg_mm],
        }
        for region in build_solder_pad_fill_regions(geometry.solder_pads)
    ]

    return {
        "units": "mm",
        "detected_mode": geometry.detected_mode,
        "canvas_bbox_mm": _round_path(
            [
                (geometry.canvas_bbox_svg_mm[0], geometry.canvas_bbox_svg_mm[1]),
                (geometry.canvas_bbox_svg_mm[2], geometry.canvas_bbox_svg_mm[3]),
            ]
        ),
        "board_outline": outline_paths,
        "hole_centers": [_round_point(point) for point in geometry.hole_centers_svg_mm],
        "hole_cut_paths": [_round_path(path) for path in geometry.hole_cut_paths_svg_mm],
        "solder_pad_paths": [],
        "solder_pad_regions": solder_pad_regions,
        "counts": {
            "board_outline": len(outline_paths),
            "holes": len(geometry.hole_cut_paths_svg_mm),
            "solder_pad_paths": 0,
            "solder_pad_regions": len(solder_pad_regions),
            "solder_pads_total": len(solder_pad_regions),
        },
    }


def write_selected_dxf(output_path: Path, geometry: PreparedGeometry, config: ConverterConfig) -> None:
    """Write a DXF containing only board outline, holes, and solder pads."""
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.MM
    doc.header["$INSUNITS"] = ezdxf.units.MM
    doc.header["$MEASUREMENT"] = 1

    for name, color in (
        (DXF_BOARD_OUTLINE_LAYER, 2),
        (DXF_HOLE_CUT_LAYER, 3),
        (DXF_SOLDER_POINTS_LAYER, 6),
    ):
        if name not in doc.layers:
            doc.layers.new(name, dxfattribs={"color": color})

    msp = doc.modelspace()
    export_bbox = geometry.canvas_bbox_svg_mm

    if geometry.outline is not None:
        points = to_dxf_coords(geometry.outline.points_svg_mm, export_bbox, config.mirror_mode)
        add_closed_polyline(msp, points, DXF_BOARD_OUTLINE_LAYER)

    for hole_path in geometry.hole_cut_paths_svg_mm:
        points = to_dxf_coords(hole_path, export_bbox, config.mirror_mode)
        add_closed_polyline(msp, points, DXF_HOLE_CUT_LAYER)

    for region in build_solder_pad_fill_regions(geometry.solder_pads):
        exterior = to_dxf_coords(region.exterior_svg_mm, export_bbox, config.mirror_mode)
        holes = [to_dxf_coords(hole, export_bbox, config.mirror_mode) for hole in region.holes_svg_mm]
        add_hatch_region(msp, exterior, holes, DXF_SOLDER_POINTS_LAYER)

    width = export_bbox[2] - export_bbox[0]
    height = export_bbox[3] - export_bbox[1]
    doc.header["$EXTMIN"] = (0.0, 0.0, 0.0)
    doc.header["$EXTMAX"] = (width, height, 0.0)
    doc.saveas(output_path)


def write_selected_lbrn2(output_path: Path, geometry: PreparedGeometry, config: ConverterConfig) -> None:
    """Write a LightBurn project containing only board outline, holes, and solder pads."""
    root = get_lightburn_root(config.template_lbrn2, "pcb")
    export_bbox = geometry.canvas_bbox_svg_mm
    project_children = append_lightburn_group(root)

    if geometry.outline is not None:
        outline_path = to_lbrn_coords(
            geometry.outline.points_svg_mm,
            export_bbox,
            config.mirror_mode,
            config.lbrn_margin_mm,
        )
        append_lightburn_path(project_children, outline_path, BOARD_CUT_INDEX, True)

    for hole_path in geometry.hole_cut_paths_svg_mm:
        points = to_lbrn_coords(hole_path, export_bbox, config.mirror_mode, config.lbrn_margin_mm)
        append_lightburn_path(project_children, points, HOLE_CUT_INDEX, True)

    for region in build_solder_pad_fill_regions(geometry.solder_pads):
        append_lightburn_fill_region(
            project_children,
            region,
            export_bbox,
            config.mirror_mode,
            config.lbrn_margin_mm,
            SOLDER_POINTS_CUT_INDEX,
        )

    ET.indent(root, space="    ")
    ET.ElementTree(root).write(output_path, encoding="UTF-8", xml_declaration=True)


def export_selected_geometry(
    svg_path: str | Path,
    output_dir: str | Path,
    basename: str | None = None,
    config: ConverterConfig | None = None,
) -> dict[str, Any]:
    """
    Convert one SVG and export only board outline, holes, and solder pads.

    This function is the easiest entry point to merge into another Python program.
    It returns output paths plus a small geometry summary.
    """
    svg_path = Path(svg_path)
    output_dir = Path(output_dir)
    config = config or ConverterConfig(processing_mode="pcb")

    geometry = classify_geometry(svg_path, config)
    geometry = apply_target_dimensions(geometry, config.target_width_mm, config.target_height_mm)

    if geometry.detected_mode != "pcb":
        raise ValueError("Input was not detected as PCB geometry. Use --processing-mode pcb to force PCB mode.")

    output_dir.mkdir(parents=True, exist_ok=True)
    stem = basename or svg_path.stem
    dxf_path = output_dir / f"{stem}_selected.dxf"
    lbrn2_path = output_dir / f"{stem}_selected.lbrn2"
    json_path = output_dir / f"{stem}_selected.json"

    write_selected_dxf(dxf_path, geometry, config)
    write_selected_lbrn2(lbrn2_path, geometry, config)

    data = selected_geometry_data(geometry)
    json_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    return {
        "dxf": str(dxf_path),
        "lbrn2": str(lbrn2_path),
        "json": str(json_path),
        "summary": data["counts"],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export only PCB board outline, holes, and solder pads from an SVG."
    )
    parser.add_argument("--input", "-i", required=True, type=Path, help="Input SVG file")
    parser.add_argument("--output-dir", "-o", required=True, type=Path, help="Folder for output files")
    parser.add_argument("--basename", help="Optional output filename stem")
    parser.add_argument("--processing-mode", choices=["auto", "pcb"], default="pcb")
    parser.add_argument("--mirror-mode", choices=["none", "x", "y", "both"], default="none")
    parser.add_argument("--unit-mode", choices=["auto", "pt", "px", "mm", "cm", "in"], default="auto")
    parser.add_argument("--curve-step-mm", type=float, default=0.15)
    parser.add_argument("--hole-diameter-mm", type=float, default=0.9)
    parser.add_argument("--hole-pad-max-mm", type=float, default=3.0)
    parser.add_argument("--hole-min-mm", type=float, default=0.8)
    parser.add_argument("--hole-max-aspect-ratio", type=float, default=1.4)
    parser.add_argument("--hole-min-circularity", type=float, default=0.72)
    parser.add_argument("--lbrn-margin-mm", type=float, default=5.0)
    parser.add_argument("--template-lbrn2", type=Path)
    parser.add_argument("--target-width-mm", type=float)
    parser.add_argument("--target-height-mm", type=float)
    return parser.parse_args()


def config_from_args(args: argparse.Namespace) -> ConverterConfig:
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
        copper_fill_enabled=False,
        copper_empty_mode="hatch",
        copper_clearance_mm=0.0,
        lbrn_margin_mm=args.lbrn_margin_mm,
        template_lbrn2=args.template_lbrn2,
        target_width_mm=args.target_width_mm,
        target_height_mm=args.target_height_mm,
    )


def main() -> int:
    args = parse_args()
    result = export_selected_geometry(
        args.input,
        args.output_dir,
        basename=args.basename,
        config=config_from_args(args),
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
