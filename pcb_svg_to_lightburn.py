#!/usr/bin/env python3
"""
Universal PCB SVG -> LightBurn .lbrn2 converter.

This is the latest merged version:
- no OpenCV / no NumPy dependency
- exact bitmap/vector alignment using PCB outline bbox
- image is flipped to match vector direction
- double-sided mode with bottom mirror option
- duplicated image layers:
  pcb1 -> scanAngle 0
  pcb2 -> scanAngle 90
- solder-pad layer exports one shape only, not duplicated polyline + hatch
"""

from __future__ import annotations

import argparse
import json
import shutil
import traceback
from dataclasses import dataclass
from pathlib import Path

from lightburn_converter import ConverterConfig, detect_unit_scale, determine_canvas_bbox
from pcb_lbrn_merger import build_pcb_lbrn2
from pyoutputdata.simple_pcb_export import export_selected_geometry
from svg_to_jpg_converter import SVGToJPGConverter


@dataclass
class PipelineResult:
    svg: str
    dxf: str
    jpg: str | None
    lbrn2: str
    report_json: str
    selected_json: str | None
    summary: dict


@dataclass
class DoubleSideResult:
    top: PipelineResult
    bottom: PipelineResult
    notes_path: str | None


def safe_stem(path: Path) -> str:
    text = path.stem.strip().replace(" ", "_")
    keep = []
    for ch in text:
        keep.append(ch if ch.isalnum() or ch in ("_", "-", ".") else "_")
    out = "".join(keep).strip("._-")
    return out or "pcb_output"


def _as_bbox_from_selected_json(selected_json: Path | None) -> tuple[float, float, float, float] | None:
    if not selected_json or not selected_json.exists():
        return None
    try:
        selected_data = json.loads(selected_json.read_text(encoding="utf-8"))
        canvas_bbox_pts = selected_data.get("canvas_bbox_mm") or []
        if len(canvas_bbox_pts) >= 2:
            (min_x, min_y), (max_x, max_y) = canvas_bbox_pts[:2]
            return (float(min_x), float(min_y), float(max_x), float(max_y))
    except Exception:
        return None
    return None


def convert_svg_to_lightburn(
    svg_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    basename: str | None = None,
    canvas_width_mm: float | None = 150.0,
    canvas_height_mm: float | None = 150.0,
    margin_mm: float = 20.0,
    unit_mode: str = "auto",
    mirror_mode: str = "none",
    target_width_mm: float | None = None,
    target_height_mm: float | None = None,
    hole_diameter_mm: float = 0.9,
    make_jpg: bool = True,
    keep_intermediate: bool = True,
) -> PipelineResult:
    svg_path = Path(svg_path).expanduser().resolve()
    if not svg_path.exists():
        raise FileNotFoundError(f"SVG file not found: {svg_path}")
    if svg_path.suffix.lower() != ".svg":
        raise ValueError("Input must be an SVG file.")

    output_dir = Path(output_dir).expanduser().resolve() if output_dir else svg_path.parent / "lightburn_output"
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = basename or safe_stem(svg_path)

    intermediate_dir = output_dir / f"{stem}_intermediate"
    if intermediate_dir.exists():
        shutil.rmtree(intermediate_dir)
    intermediate_dir.mkdir(parents=True, exist_ok=True)

    config = ConverterConfig(
        processing_mode="pcb",
        mirror_mode=mirror_mode,
        unit_mode=unit_mode,
        curve_step_mm=0.15,
        hole_pad_max_mm=3.0,
        hole_min_mm=0.8,
        hole_max_aspect_ratio=1.4,
        hole_min_circularity=0.72,
        hole_diameter_mm=hole_diameter_mm,
        copper_fill_enabled=False,
        copper_empty_mode="hatch",
        copper_clearance_mm=0.0,
        lbrn_margin_mm=5.0,
        template_lbrn2=None,
        target_width_mm=target_width_mm,
        target_height_mm=target_height_mm,
    )
    selected = export_selected_geometry(svg_path, intermediate_dir, basename=stem, config=config)
    dxf_path = Path(selected["dxf"])
    selected_json = Path(selected["json"]) if selected.get("json") else None

    jpg_path: Path | None = None
    if make_jpg:
        crop_bbox_mm = _as_bbox_from_selected_json(selected_json)
        full_canvas_bbox_mm: tuple[float, float, float, float] | None = None
        try:
            scale_x, scale_y, _unit_source = detect_unit_scale(svg_path, unit_mode)
            scalar_scale = (scale_x + scale_y) / 2.0
            fallback_bbox = crop_bbox_mm or (0.0, 0.0, 1.0, 1.0)
            full_canvas_bbox_mm = determine_canvas_bbox(svg_path, scalar_scale, fallback_bbox)
        except Exception:
            full_canvas_bbox_mm = None

        jpg_path = output_dir / f"{stem}.jpg"
        jpg_converter = SVGToJPGConverter(quality=95)
        jpg_converter.svg_to_jpg(
            str(svg_path),
            str(jpg_path),
            auto_crop=True,
            invert_colors=True,
            remove_canvas=True,
            aggressive_crop=True,
            crop_bbox_mm=crop_bbox_mm,
            full_canvas_bbox_mm=full_canvas_bbox_mm,
            flip_vertical=True,
        )

    lbrn_path = output_dir / f"{stem}.lbrn2"
    report = build_pcb_lbrn2(
        dxf_path=dxf_path,
        image_path=jpg_path,
        output_path=lbrn_path,
        canvas_width_mm=canvas_width_mm,
        canvas_height_mm=canvas_height_mm,
        margin_mm=margin_mm,
        units_mode="auto",
        scale=1.0,
        flatten_distance=0.15,
        preserve_direction=True,
        duplicate_image_layers=True,
    )

    final_dxf = output_dir / f"{stem}_selected.dxf"
    if dxf_path.resolve() != final_dxf.resolve():
        shutil.copy2(dxf_path, final_dxf)

    if not keep_intermediate:
        shutil.rmtree(intermediate_dir, ignore_errors=True)
        selected_json = None

    result = PipelineResult(
        svg=str(svg_path),
        dxf=str(final_dxf),
        jpg=str(jpg_path) if jpg_path else None,
        lbrn2=str(lbrn_path),
        report_json=str(lbrn_path.with_suffix(".report.json")),
        selected_json=str(selected_json) if selected_json else None,
        summary={
            "selected_geometry": selected.get("summary", {}),
            "physical_size_mm": report.get("physical_size_mm"),
            "canvas_size_mm": report.get("canvas_size_mm"),
            "placement_mm": report.get("placement_mm"),
            "layer_mapping": report.get("layer_mapping"),
            "mirror_mode": mirror_mode,
        },
    )
    (output_dir / f"{stem}_pipeline_result.json").write_text(json.dumps(result.__dict__, indent=2), encoding="utf-8")
    return result


def convert_double_sided(
    top_svg_path: str | Path,
    bottom_svg_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    basename: str | None = None,
    canvas_width_mm: float | None = 150.0,
    canvas_height_mm: float | None = 150.0,
    margin_mm: float = 20.0,
    unit_mode: str = "auto",
    bottom_mirror_mode: str = "x",
    target_width_mm: float | None = None,
    target_height_mm: float | None = None,
    hole_diameter_mm: float = 0.9,
    make_jpg: bool = True,
    keep_intermediate: bool = True,
) -> DoubleSideResult:
    top_svg_path = Path(top_svg_path)
    bottom_svg_path = Path(bottom_svg_path)
    output_dir = Path(output_dir).expanduser().resolve() if output_dir else top_svg_path.parent / "lightburn_output"
    output_dir.mkdir(parents=True, exist_ok=True)
    root_name = basename or safe_stem(top_svg_path)

    top_result = convert_svg_to_lightburn(
        top_svg_path,
        output_dir,
        basename=f"{root_name}_top",
        canvas_width_mm=canvas_width_mm,
        canvas_height_mm=canvas_height_mm,
        margin_mm=margin_mm,
        unit_mode=unit_mode,
        mirror_mode="none",
        target_width_mm=target_width_mm,
        target_height_mm=target_height_mm,
        hole_diameter_mm=hole_diameter_mm,
        make_jpg=make_jpg,
        keep_intermediate=keep_intermediate,
    )

    top_size = (top_result.summary.get("physical_size_mm") or {})
    bottom_target_w = target_width_mm if target_width_mm is not None else top_size.get("width")
    bottom_target_h = target_height_mm if target_height_mm is not None else top_size.get("height")

    bottom_result = convert_svg_to_lightburn(
        bottom_svg_path,
        output_dir,
        basename=f"{root_name}_bottom",
        canvas_width_mm=canvas_width_mm,
        canvas_height_mm=canvas_height_mm,
        margin_mm=margin_mm,
        unit_mode=unit_mode,
        mirror_mode=bottom_mirror_mode,
        target_width_mm=bottom_target_w,
        target_height_mm=bottom_target_h,
        hole_diameter_mm=hole_diameter_mm,
        make_jpg=make_jpg,
        keep_intermediate=keep_intermediate,
    )

    notes = {
        "mode": "double_sided",
        "top_svg": str(Path(top_svg_path).resolve()),
        "bottom_svg": str(Path(bottom_svg_path).resolve()),
        "top_lbrn2": top_result.lbrn2,
        "bottom_lbrn2": bottom_result.lbrn2,
        "bottom_mirror_mode": bottom_mirror_mode,
        "alignment_note": "Top is exported normal. Bottom is exported with the selected mirror mode so the physical flip on the laser jig matches.",
        "recommended_alignment": "Use 2 or 3 registration holes and a pin jig. Keep the same LightBurn origin and absolute coordinates for both sides.",
        "image_layers": {
            "pcb1": {"cut_index": 0, "scanAngle": 0},
            "pcb2": {"cut_index": 1, "scanAngle": 90},
        },
        "solder_pad_fix": "SOLDER_PADS exports one shape per pad only; duplicate pad path export removed.",
    }
    notes_path = output_dir / f"{root_name}_double_sided_notes.json"
    notes_path.write_text(json.dumps(notes, indent=2), encoding="utf-8")
    return DoubleSideResult(top=top_result, bottom=bottom_result, notes_path=str(notes_path))


def print_result(result: PipelineResult) -> None:
    print("\nDONE: LightBurn file created")
    print(f"SVG:   {result.svg}")
    print(f"DXF:   {result.dxf}")
    if result.jpg:
        print(f"JPG:   {result.jpg}")
    print(f"LBRN2: {result.lbrn2}")
    print(f"Report:{result.report_json}")
    print("\nSummary:")
    print(json.dumps(result.summary, indent=2))


def print_double_side_result(result: DoubleSideResult) -> None:
    print("\nDONE: Double-sided LightBurn files created")
    print("\nTOP SIDE")
    print_result(result.top)
    print("\nBOTTOM SIDE")
    print_result(result.bottom)
    print(f"\nNotes: {result.notes_path}")


def run_gui() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    import webbrowser

    root = tk.Tk()
    root.title("Universal PCB SVG to LightBurn")
    root.geometry("980x720")
    root.minsize(900, 650)

    top_svg_var = tk.StringVar()
    bottom_svg_var = tk.StringVar()
    out_var = tk.StringVar()
    base_var = tk.StringVar()
    canvas_w_var = tk.StringVar(value="150")
    canvas_h_var = tk.StringVar(value="150")
    hole_dia_var = tk.StringVar(value="0.9")
    target_w_var = tk.StringVar(value="")
    target_h_var = tk.StringVar(value="")
    status_var = tk.StringVar(value="Select one PCB SVG or enable double-sided mode.")
    make_jpg_var = tk.BooleanVar(value=True)
    keep_var = tk.BooleanVar(value=True)
    double_side_var = tk.BooleanVar(value=False)
    bottom_mirror_var = tk.StringVar(value="x")

    def browse_top_svg() -> None:
        p = filedialog.askopenfilename(filetypes=[("SVG files", "*.svg"), ("All files", "*.*")])
        if not p:
            return
        top_svg_var.set(p)
        if not out_var.get().strip():
            out_var.set(str(Path(p).parent / "lightburn_output"))
        if not base_var.get().strip():
            base_var.set(safe_stem(Path(p)))

    def browse_bottom_svg() -> None:
        p = filedialog.askopenfilename(filetypes=[("SVG files", "*.svg"), ("All files", "*.*")])
        if p:
            bottom_svg_var.set(p)

    def browse_out() -> None:
        p = filedialog.askdirectory()
        if p:
            out_var.set(p)

    def as_float_or_none(value: str) -> float | None:
        value = value.strip()
        if not value:
            return None
        return float(value)

    def do_convert() -> None:
        try:
            if not top_svg_var.get().strip():
                raise ValueError("Please select the top/input SVG file first.")
            status_var.set("Working... please wait")
            root.update_idletasks()

            if double_side_var.get():
                if not bottom_svg_var.get().strip():
                    raise ValueError("Double-sided mode is enabled. Please select the bottom SVG too.")
                result = convert_double_sided(
                    top_svg_var.get().strip(),
                    bottom_svg_var.get().strip(),
                    out_var.get().strip() or None,
                    basename=base_var.get().strip() or None,
                    canvas_width_mm=as_float_or_none(canvas_w_var.get()),
                    canvas_height_mm=as_float_or_none(canvas_h_var.get()),
                    target_width_mm=as_float_or_none(target_w_var.get()),
                    target_height_mm=as_float_or_none(target_h_var.get()),
                    hole_diameter_mm=float(hole_dia_var.get().strip() or "0.9"),
                    make_jpg=bool(make_jpg_var.get()),
                    keep_intermediate=bool(keep_var.get()),
                    bottom_mirror_mode=bottom_mirror_var.get().strip() or "x",
                )
                status_var.set(f"Done: {result.top.lbrn2} and {result.bottom.lbrn2}")
                messagebox.showinfo(
                    "Done",
                    "Double-sided LightBurn files created successfully.\n\n"
                    f"TOP LBRN2:\n{result.top.lbrn2}\n\n"
                    f"BOTTOM LBRN2:\n{result.bottom.lbrn2}\n\n"
                    f"Mirror mode for bottom: {bottom_mirror_var.get().strip() or 'x'}",
                )
            else:
                result = convert_svg_to_lightburn(
                    top_svg_var.get().strip(),
                    out_var.get().strip() or None,
                    basename=base_var.get().strip() or None,
                    canvas_width_mm=as_float_or_none(canvas_w_var.get()),
                    canvas_height_mm=as_float_or_none(canvas_h_var.get()),
                    target_width_mm=as_float_or_none(target_w_var.get()),
                    target_height_mm=as_float_or_none(target_h_var.get()),
                    hole_diameter_mm=float(hole_dia_var.get().strip() or "0.9"),
                    make_jpg=bool(make_jpg_var.get()),
                    keep_intermediate=bool(keep_var.get()),
                )
                status_var.set(f"Done: {result.lbrn2}")
                messagebox.showinfo(
                    "Done",
                    "LightBurn file created successfully.\n\n"
                    f"LBRN2:\n{result.lbrn2}\n\n"
                    f"DXF:\n{result.dxf}\n\n"
                    f"JPG:\n{result.jpg or 'Not created'}",
                )
        except Exception as exc:
            status_var.set("Error")
            messagebox.showerror("Conversion error", f"{exc}\n\n{traceback.format_exc()}")

    def open_github(_event: object | None = None) -> None:
        webbrowser.open_new_tab("https://github.com/nazmuremon")

    pad = {"padx": 10, "pady": 6}
    ttk.Label(root, text="Top / Single-side SVG").grid(row=0, column=0, sticky="w", **pad)
    ttk.Entry(root, textvariable=top_svg_var, width=82).grid(row=0, column=1, sticky="ew", **pad)
    ttk.Button(root, text="Browse", command=browse_top_svg).grid(row=0, column=2, **pad)

    ttk.Checkbutton(root, text="Enable double-sided mode", variable=double_side_var).grid(row=1, column=0, sticky="w", padx=10, pady=2)
    ttk.Label(root, text="Bottom SVG").grid(row=2, column=0, sticky="w", **pad)
    ttk.Entry(root, textvariable=bottom_svg_var, width=82).grid(row=2, column=1, sticky="ew", **pad)
    ttk.Button(root, text="Browse", command=browse_bottom_svg).grid(row=2, column=2, **pad)

    ttk.Label(root, text="Output folder").grid(row=3, column=0, sticky="w", **pad)
    ttk.Entry(root, textvariable=out_var, width=82).grid(row=3, column=1, sticky="ew", **pad)
    ttk.Button(root, text="Browse", command=browse_out).grid(row=3, column=2, **pad)

    ttk.Label(root, text="Output base name").grid(row=4, column=0, sticky="w", **pad)
    ttk.Entry(root, textvariable=base_var, width=32).grid(row=4, column=1, sticky="w", **pad)

    frame = ttk.LabelFrame(root, text="LightBurn placement")
    frame.grid(row=5, column=0, columnspan=3, sticky="ew", padx=10, pady=8)
    ttk.Label(frame, text="Canvas W mm").grid(row=0, column=0, sticky="w", **pad)
    ttk.Entry(frame, textvariable=canvas_w_var, width=12).grid(row=0, column=1, sticky="w", **pad)
    ttk.Label(frame, text="Canvas H mm").grid(row=0, column=2, sticky="w", **pad)
    ttk.Entry(frame, textvariable=canvas_h_var, width=12).grid(row=0, column=3, sticky="w", **pad)
    ttk.Label(frame, text="Bottom mirror mode").grid(row=0, column=4, sticky="w", **pad)
    ttk.Combobox(frame, textvariable=bottom_mirror_var, values=["x", "y", "both", "none"], width=10, state="readonly").grid(row=0, column=5, sticky="w", **pad)
    ttk.Label(frame, text="For a left-right physical flip, use x.").grid(row=0, column=6, sticky="w", **pad)

    detect_frame = ttk.LabelFrame(root, text="PCB detection")
    detect_frame.grid(row=6, column=0, columnspan=3, sticky="ew", padx=10, pady=8)
    ttk.Label(detect_frame, text="Hole dia mm").grid(row=0, column=0, sticky="w", **pad)
    ttk.Entry(detect_frame, textvariable=hole_dia_var, width=12).grid(row=0, column=1, sticky="w", **pad)
    ttk.Label(detect_frame, text="Target W mm optional").grid(row=0, column=2, sticky="w", **pad)
    ttk.Entry(detect_frame, textvariable=target_w_var, width=12).grid(row=0, column=3, sticky="w", **pad)
    ttk.Label(detect_frame, text="Target H mm optional").grid(row=0, column=4, sticky="w", **pad)
    ttk.Entry(detect_frame, textvariable=target_h_var, width=12).grid(row=0, column=5, sticky="w", **pad)

    opt_frame = ttk.Frame(root)
    opt_frame.grid(row=7, column=0, columnspan=3, sticky="ew", padx=10, pady=4)
    ttk.Checkbutton(opt_frame, text="Create and embed JPG", variable=make_jpg_var).pack(side="left", padx=(0, 18))
    ttk.Checkbutton(opt_frame, text="Keep intermediate files", variable=keep_var).pack(side="left")

    ttk.Button(root, text="Convert to LightBurn", command=do_convert).grid(row=8, column=1, sticky="w", padx=10, pady=12)
    ttk.Label(root, textvariable=status_var, foreground="gray").grid(row=9, column=0, columnspan=3, sticky="w", padx=10, pady=6)

    help_text = (
        "Output layers/settings:\n"
        "- Image layer pcb1: index 0, scanAngle 0\n"
        "- Image layer pcb2: index 1, scanAngle 90\n"
        "- Board outline duplicated to Outline Check index 2 and CUT out index 4\n"
        "- Drill holes: hole index 3\n"
        "- Solder pads: Solder PAD index 7, one shape per pad only\n\n"
        "Single-side mode creates one .lbrn2. Double-sided mode creates matched top and bottom .lbrn2 files."
    )
    ttk.Label(root, text=help_text, justify="left").grid(row=10, column=0, columnspan=3, sticky="nw", padx=10, pady=8)

    footer = ttk.Frame(root)
    footer.grid(row=11, column=0, columnspan=3, sticky="se", padx=10, pady=(0, 10))

    github_logo = tk.Canvas(footer, width=22, height=22, highlightthickness=0, cursor="hand2")
    github_logo.create_oval(2, 2, 20, 20, fill="#111111", outline="#111111")
    github_logo.create_text(11, 11, text="GH", fill="white", font=("Segoe UI", 7, "bold"))
    github_logo.pack(side="left", padx=(0, 6))
    github_logo.bind("<Button-1>", open_github)

    ttk.Label(footer, text="Developed by - Nazmur Rahman Emon").pack(side="left")
    github_link = ttk.Label(
        footer,
        text="https://github.com/nazmuremon",
        foreground="#0969da",
        cursor="hand2",
        font=("Segoe UI", 9, "underline"),
    )
    github_link.pack(side="left", padx=(8, 0))
    github_link.bind("<Button-1>", open_github)

    root.columnconfigure(1, weight=1)
    root.rowconfigure(10, weight=1)
    root.mainloop()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Convert PCB SVG files directly to reference-style LightBurn .lbrn2 files.")
    parser.add_argument("--gui", action="store_true", help="Open the GUI")
    parser.add_argument("--input", "-i", type=Path, help="Input/top PCB SVG")
    parser.add_argument("--bottom-input", type=Path, help="Optional bottom PCB SVG for double-sided mode")
    parser.add_argument("--output-dir", "-o", type=Path, help="Output folder")
    parser.add_argument("--basename", "-b", help="Output file stem")
    parser.add_argument("--canvas-width-mm", type=float, default=150.0)
    parser.add_argument("--canvas-height-mm", type=float, default=150.0)
    parser.add_argument("--hole-diameter-mm", type=float, default=0.9)
    parser.add_argument("--target-width-mm", type=float)
    parser.add_argument("--target-height-mm", type=float)
    parser.add_argument("--bottom-mirror-mode", choices=["none", "x", "y", "both"], default="x", help="Mirror mode for the bottom side in double-sided mode")
    parser.add_argument("--no-jpg", action="store_true", help="Do not create/embed JPG")
    parser.add_argument("--cleanup", action="store_true", help="Remove intermediate folder after conversion")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.gui or not args.input:
        run_gui()
        return 0

    if args.bottom_input:
        result = convert_double_sided(
            args.input,
            args.bottom_input,
            args.output_dir,
            basename=args.basename,
            canvas_width_mm=args.canvas_width_mm,
            canvas_height_mm=args.canvas_height_mm,
            target_width_mm=args.target_width_mm,
            target_height_mm=args.target_height_mm,
            hole_diameter_mm=args.hole_diameter_mm,
            make_jpg=not args.no_jpg,
            keep_intermediate=not args.cleanup,
            bottom_mirror_mode=args.bottom_mirror_mode,
        )
        print_double_side_result(result)
        return 0

    result = convert_svg_to_lightburn(
        args.input,
        args.output_dir,
        basename=args.basename,
        canvas_width_mm=args.canvas_width_mm,
        canvas_height_mm=args.canvas_height_mm,
        target_width_mm=args.target_width_mm,
        target_height_mm=args.target_height_mm,
        hole_diameter_mm=args.hole_diameter_mm,
        make_jpg=not args.no_jpg,
        keep_intermediate=not args.cleanup,
    )
    print_result(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
