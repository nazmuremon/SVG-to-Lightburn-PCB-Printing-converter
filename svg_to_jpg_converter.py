"""
SVG to JPG Converter with exact PCB board cropping.

This version intentionally avoids OpenCV and NumPy so it works on Windows
without the NumPy 1.x/2.x binary mismatch error.

Features:
- Converts SVG to JPG with color inversion
- Supports exact crop using PCB outline bbox in mm
- Can vertically flip raster to match DXF/LightBurn vector coordinates
- Falls back to Pillow-based content detection when an exact bbox is not supplied
"""

import argparse
import io
import math
import os
from pathlib import Path
from typing import Optional, Tuple

import cairosvg
from PIL import Image, ImageOps


FIXED_DPI = 3000


class SVGToJPGConverter:
    """Convert SVG to JPG with board detection and color inversion."""

    def __init__(self, dpi: int = FIXED_DPI, quality: int = 95):
        # DPI is fixed to match the tested workflow.
        self.dpi = FIXED_DPI
        self.quality = quality

    @staticmethod
    def _bbox_to_xywh(bbox: Optional[Tuple[int, int, int, int]]) -> Optional[Tuple[int, int, int, int]]:
        if bbox is None:
            return None
        left, top, right, bottom = bbox
        if right <= left or bottom <= top:
            return None
        return left, top, right - left, bottom - top

    def _non_white_bbox(self, image: Image.Image, threshold: int = 250) -> Optional[Tuple[int, int, int, int]]:
        """Return bounds of non-white pixels using Pillow only."""
        gray = image.convert("L")
        # White/background -> 0, content -> 255, then getbbox().
        mask = gray.point(lambda p: 255 if p < threshold else 0, mode="L")
        return self._bbox_to_xywh(mask.getbbox())

    def detect_board_outline(self, image: Image.Image, remove_canvas: bool = True) -> Tuple[int, int, int, int]:
        """Pillow fallback board/content bbox detection."""
        bbox = self._non_white_bbox(image)
        if bbox is None:
            return 0, 0, image.width, image.height

        x, y, w, h = bbox
        margin = 1
        x = max(0, x - margin)
        y = max(0, y - margin)
        w = min(image.width - x, w + 2 * margin)
        h = min(image.height - y, h + 2 * margin)
        return x, y, w, h

    def remove_canvas(self, image: Image.Image, alpha_image: Optional[Image.Image] = None) -> Tuple[Image.Image, Tuple[int, int, int, int]]:
        """
        Remove canvas/background and keep only the true outer design bounds.
        Uses alpha bounds first, then falls back to non-white pixel bounds.
        """
        print("  - Removing canvas using Pillow content bounds...")

        if alpha_image is not None:
            alpha_xywh = self._bbox_to_xywh(alpha_image.getbbox())
            if alpha_xywh is not None:
                x, y, w, h = alpha_xywh
                alpha_area_ratio = (w * h) / float(image.width * image.height)
                if alpha_area_ratio < 0.98:
                    print(f"  - Alpha bounds: x={x}, y={y}, w={w}, h={h}")
                    return image, (x, y, w, h)
                print("  - Alpha covers full image; using pixel-content bounds...")

        fallback = self._non_white_bbox(image)
        if fallback is None:
            return image, (0, 0, image.width, image.height)

        x, y, w, h = fallback
        print(f"  - Fallback bounds: x={x}, y={y}, w={w}, h={h}")
        return image, (x, y, w, h)

    def invert_colors(self, image: Image.Image) -> Image.Image:
        if image.mode == "RGBA":
            r, g, b, a = image.split()
            rgb_image = Image.merge("RGB", (r, g, b))
            inverted = ImageOps.invert(rgb_image)
            r, g, b = inverted.split()
            return Image.merge("RGBA", (r, g, b, a))
        return ImageOps.invert(image.convert("RGB"))

    def _mm_bbox_to_pixels(
        self,
        bbox_mm: Tuple[float, float, float, float],
        full_canvas_bbox_mm: Tuple[float, float, float, float],
        image_size: Tuple[int, int],
    ) -> Tuple[int, int, int, int]:
        min_x, min_y, max_x, max_y = bbox_mm
        cmin_x, cmin_y, cmax_x, cmax_y = full_canvas_bbox_mm
        full_w = max(cmax_x - cmin_x, 1e-9)
        full_h = max(cmax_y - cmin_y, 1e-9)
        img_w, img_h = image_size

        left = int(math.floor(((min_x - cmin_x) / full_w) * img_w))
        top = int(math.floor(((min_y - cmin_y) / full_h) * img_h))
        right = int(math.ceil(((max_x - cmin_x) / full_w) * img_w))
        bottom = int(math.ceil(((max_y - cmin_y) / full_h) * img_h))

        left = max(0, min(img_w, left))
        top = max(0, min(img_h, top))
        right = max(left + 1, min(img_w, right))
        bottom = max(top + 1, min(img_h, bottom))
        return left, top, right, bottom

    def svg_to_jpg(
        self,
        svg_path: str,
        output_path: str,
        auto_crop: bool = True,
        invert_colors: bool = True,
        remove_canvas: bool = True,
        aggressive_crop: bool = True,
        crop_bbox_mm: Optional[Tuple[float, float, float, float]] = None,
        full_canvas_bbox_mm: Optional[Tuple[float, float, float, float]] = None,
        flip_vertical: bool = False,
    ) -> str:
        if not os.path.exists(svg_path):
            raise FileNotFoundError(f"SVG file not found: {svg_path}")
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)

        print(f"Converting {svg_path}...")
        print("  - Rendering SVG...")
        png_bytes = io.BytesIO()
        cairosvg.svg2png(url=svg_path, write_to=png_bytes, dpi=self.dpi)
        png_bytes.seek(0)

        image_rgba = Image.open(png_bytes).convert("RGBA")
        print(f"  - Initial image size: {image_rgba.size}")
        alpha_image = image_rgba.getchannel("A")
        image = image_rgba.convert("RGB")

        if crop_bbox_mm is not None and full_canvas_bbox_mm is not None:
            crop_box = self._mm_bbox_to_pixels(crop_bbox_mm, full_canvas_bbox_mm, image.size)
            print(
                "  - Exact crop from PCB outline bbox (mm): "
                f"bbox={tuple(round(v, 6) for v in crop_bbox_mm)} -> pixels={crop_box}"
            )
            image = image.crop(crop_box)
            print(f"  - Cropped size from exact bbox: {image.size}")
        elif remove_canvas and auto_crop:
            print("  - Removing canvas (auto-detecting board boundaries)...")
            image, (x, y, w, h) = self.remove_canvas(image, alpha_image=alpha_image)
            image = image.crop((x, y, x + w, y + h))
            print(f"  - After canvas removal: {image.size} (exact PCB dimensions)")
        elif auto_crop:
            print("  - Detecting board outline...")
            x, y, w, h = self.detect_board_outline(image, remove_canvas=remove_canvas)
            if (x, y, w, h) != (0, 0, image.width, image.height):
                print(f"  - Board outline detected: x={x}, y={y}, w={w}, h={h}")
                image = image.crop((x, y, x + w, y + h))
                print(f"  - Cropped size: {image.size} (exact PCB dimensions)")

        if flip_vertical:
            print("  - Flipping image vertically to match DXF/LightBurn vector orientation...")
            image = ImageOps.flip(image)

        if invert_colors:
            print("  - Inverting colors...")
            image = self.invert_colors(image).convert("RGB")
        else:
            image = image.convert("RGB")

        print(f"  - Saving to {output_path}...")
        image.save(output_path, format="JPEG", quality=self.quality, optimize=True)
        print(f"  - Final output dimensions: {image.size} (exact PCB)")
        print("Conversion complete!")
        print(f"  Output: {output_path}")
        print(f"  Final size: {image.size}")
        return output_path


# Standalone CLI kept for testing the JPG stage directly.
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Convert SVG to JPG without OpenCV/NumPy.")
    parser.add_argument("input", type=Path, help="Input SVG")
    parser.add_argument("output", type=Path, help="Output JPG")
    parser.add_argument("--no-invert", action="store_true")
    parser.add_argument("--no-crop", action="store_true")
    parser.add_argument("--flip-vertical", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    conv = SVGToJPGConverter()
    conv.svg_to_jpg(
        str(args.input),
        str(args.output),
        auto_crop=not args.no_crop,
        invert_colors=not args.no_invert,
        remove_canvas=True,
        flip_vertical=args.flip_vertical,
    )


if __name__ == "__main__":
    main()
