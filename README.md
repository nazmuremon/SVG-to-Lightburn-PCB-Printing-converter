# Universal PCB SVG to LightBurn Converter

This software takes one PCB SVG and creates a complete LightBurn `.lbrn2` file.

It combines the tested logic from your three reference projects:

1. `pyoutputdata/simple_pcb_export.py` / `holepad` logic
   Detects PCB board outline, drill holes, and solder pads from the SVG and exports a selected DXF. Copper/solder traces are intentionally not exported as vector cut paths.
2. `svg_to_jpg_converter.py` logic
   Converts the same SVG into a cropped/inverted JPG image. This fixed version does not use OpenCV or NumPy directly, so it avoids the old NumPy 1.x/2.x `_ARRAY_API` error on Windows.
3. `pcb_lbrn_merger.py` logic
   Merges the selected DXF and JPG into one LightBurn XML `.lbrn2` file.

## Output layer mapping

The final LightBurn file uses the same reference-style cut indices/settings:

| Item | LightBurn index | Layer name |
|---|---:|---|
| Embedded JPG | 0 | C00 image |
| Board outline check | 2 | Outline Check |
| Drill holes | 3 | hole |
| Board final cut | 4 | CUT out |
| Solder pads | 7 | Solder PAD |
| Unknown extra geometry | 17 | C17 |

The board outline is duplicated to both Outline Check and CUT out, matching the reference file behavior.

## How to run on Windows without Python

For normal users, use the packaged files in `dist/`:

1. Run `dist/UniversalPCBToLightBurn_Setup.exe`.
2. The setup installs the app to `%LOCALAPPDATA%\UniversalPCBToLightBurn`.
3. It creates a desktop shortcut named `Universal PCB to LightBurn`.
4. Open the shortcut, select your PCB SVG, and click **Convert to LightBurn**.

Portable option:

- `dist/UniversalPCBToLightBurn.exe` can also be copied and run directly.
- Python, pip, and the Python packages do not need to be installed on the target PC.
- This build is for modern 64-bit Windows.

Developer credit is shown in the bottom-right corner of the app:

`Developed by - Nazmur Rahman Emon` with the GitHub link `https://github.com/nazmuremon`.

## Build the EXE again

If you change the source code, double-click `BUILD_EXE.bat`. It rebuilds:

- `dist/UniversalPCBToLightBurn.exe`
- `dist/UniversalPCBToLightBurn_Setup.exe`

The build machine needs Python packages from `requirements.txt` and Graphviz installed at `C:\Program Files\Graphviz\bin`, because the standalone app bundles Cairo DLLs from Graphviz for SVG rendering.

## CLI usage

```bat
python pcb_svg_to_lightburn.py --input "C:\path\to\top layer.svg" --output-dir "C:\path\to\output"
```

Optional size override:

```bat
python pcb_svg_to_lightburn.py --input "board.svg" --output-dir "out" --target-width-mm 40.386 --target-height-mm 48.260
```

## Output files

For input `top layer.svg`, output folder contains:

- `top_layer.lbrn2` - final LightBurn file
- `top_layer.jpg` - generated raster image embedded in LightBurn
- `top_layer_selected.dxf` - selected outline/hole/pad DXF for checking
- `top_layer.report.json` - LightBurn placement and layer report
- `top_layer_pipeline_result.json` - full pipeline report
- `top_layer_intermediate/` - debug files from selected geometry extraction

## Important notes

- Default canvas is 150 mm x 150 mm, so the PCB is centered like the supplied reference LightBurn file.
- The selected DXF and JPG are generated from the same SVG and placed using the same physical size, so direction/orientation stays aligned.
- For difficult files, use the optional Target W/H mm boxes in the GUI to force the final physical board size.

## Fixed NumPy/OpenCV issue

This version removes the `cv2` / `opencv-python` dependency. If an older copy gave `ImportError: numpy.core.multiarray failed to import`, delete the old extracted folder, extract this ZIP again, and use `dist/UniversalPCBToLightBurn_Setup.exe`.
