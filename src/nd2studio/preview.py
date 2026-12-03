"""Pseudocolor fluorescence compositing and calibrated scale-bar rendering."""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .models import ChannelInfo

_NICE_BAR_UM = (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000)


def _stretch_channel(plane: np.ndarray, low_pct: float, high_pct: float) -> np.ndarray:
    arr = plane.astype(np.float32, copy=False)
    lo = float(np.percentile(arr, low_pct))
    hi = float(np.percentile(arr, high_pct))
    if hi <= lo:
        hi = float(arr.max())
        lo = float(arr.min())
    if hi <= lo:
        return np.zeros(arr.shape, dtype=np.float32)
    norm = (arr - lo) / (hi - lo)
    return np.clip(norm, 0.0, 1.0)


def render_single_channel_rgb(
    plane_hw: np.ndarray,
    rgb: tuple[int, int, int],
    *,
    low_pct: float = 0.2,
    high_pct: float = 99.8,
) -> np.ndarray:
    """Render a single 2D channel plane as a pseudocolor uint8 RGB image."""
    norm = _stretch_channel(plane_hw, low_pct, high_pct)
    out = np.empty((*plane_hw.shape[:2], 3), dtype=np.uint8)
    for k, c_val in enumerate(rgb):
        out[:, :, k] = np.clip(norm * float(c_val), 0, 255).astype(np.uint8)
    return out


def render_pseudocolor_rgb(
    frame_hwc: np.ndarray,
    channels: list[ChannelInfo],
    *,
    low_pct: float = 0.2,
    high_pct: float = 99.8,
) -> np.ndarray:
    """Composite an (H, W, C) fluorescence frame into an additive uint8 RGB image."""
    h, w, c = frame_hwc.shape
    acc = np.zeros((h, w, 3), dtype=np.float32)
    for ch in range(c):
        rgb = channels[ch].rgb if ch < len(channels) else (255, 255, 255)
        norm = _stretch_channel(frame_hwc[:, :, ch], low_pct, high_pct)
        acc[:, :, 0] += norm * float(rgb[0])
        acc[:, :, 1] += norm * float(rgb[1])
        acc[:, :, 2] += norm * float(rgb[2])
    return np.clip(acc, 0.0, 255.0).astype(np.uint8)


def _load_font(px_size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for candidate in (
        "arial.ttf",
        "DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        try:
            return ImageFont.truetype(candidate, px_size)
        except Exception:
            continue
    return ImageFont.load_default()


def choose_scale_bar_um(width_px: int, px_cal_um: float) -> tuple[float, int] | None:
    """Pick a clean round scale-bar length in µm targeting ~12–18% of image width."""
    if px_cal_um <= 0 or width_px <= 0:
        return None
    target_um = width_px * 0.15 * px_cal_um
    best_um = min(_NICE_BAR_UM, key=lambda v: abs(v - target_um))
    bar_px = max(20, int(round(best_um / px_cal_um)))
    if bar_px > width_px * 0.45:
        return None
    return float(best_um), bar_px


def draw_scale_bar(rgb_img: np.ndarray, px_cal_um: float) -> Image.Image:
    """Draw a crisp white calibrated scale bar in the bottom-right corner."""
    pil_img = Image.fromarray(rgb_img, mode="RGB")
    chosen = choose_scale_bar_um(pil_img.width, px_cal_um)
    if chosen is None:
        return pil_img

    bar_um, bar_px = chosen
    label = f"{int(bar_um)} µm" if bar_um >= 1 and float(bar_um).is_integer() else f"{bar_um:g} µm"

    draw = ImageDraw.Draw(pil_img)
    margin = max(16, int(round(pil_img.width * 0.03)))
    bar_h = max(6, int(round(pil_img.height * 0.006)))
    font_size = max(16, int(round(pil_img.height * 0.022)))
    font = _load_font(font_size)

    x2 = pil_img.width - margin
    x1 = x2 - bar_px
    y2 = pil_img.height - margin
    y1 = y2 - bar_h

    # Subtle dark outline behind white bar for contrast over bright cells
    pad_outline = max(2, bar_h // 4)
    draw.rectangle(
        [x1 - pad_outline, y1 - pad_outline, x2 + pad_outline, y2 + pad_outline],
        fill=(0, 0, 0),
    )
    draw.rectangle([x1, y1, x2, y2], fill=(255, 255, 255))

    cx = (x1 + x2) // 2
    ty = y1 - max(6, font_size // 3)
    for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1), (0, 2)):
        draw.text((cx + dx, ty + dy), label, fill=(0, 0, 0), font=font, anchor="mb")
    draw.text((cx, ty), label, fill=(255, 255, 255), font=font, anchor="mb")
    return pil_img
