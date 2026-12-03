"""Data models and color/coordinate helpers for ND2Studio."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class SourceFormat(str, Enum):
    ND2 = "ND2"
    NIKON_TIFF = "Nikon BigTIFF"
    OME_TIFF = "OME-TIFF"
    TIFF = "TIFF"


class TargetFormat(str, Enum):
    ND2 = "nd2"
    OME_TIFF = "ome-tiff"
    PREVIEW_PNG = "png"


class ZProjection(str, Enum):
    NONE = "none"
    MAX = "max"
    MEAN = "mean"


def nikon_color_to_rgb(ui_color: int) -> tuple[int, int, int]:
    """Convert Nikon COLORREF (0x00BBGGRR) to (R, G, B)."""
    c = int(ui_color) & 0xFFFFFF
    r = c & 0xFF
    g = (c >> 8) & 0xFF
    b = (c >> 16) & 0xFF
    if r == 0 and g == 0 and b == 0:
        return (255, 255, 255)
    return (r, g, b)


def rgb_to_nikon_color(r: int, g: int, b: int) -> int:
    """Convert (R, G, B) to Nikon COLORREF (0x00BBGGRR)."""
    return ((int(b) & 0xFF) << 16) | ((int(g) & 0xFF) << 8) | (int(r) & 0xFF)


def rgb_to_ome_color(r: int, g: int, b: int) -> int:
    """Convert (R, G, B) to signed 32-bit RGBA integer for OME-XML."""
    rgba = ((int(r) & 0xFF) << 24) | ((int(g) & 0xFF) << 16) | ((int(b) & 0xFF) << 8) | 0xFF
    if rgba >= 0x80000000:
        rgba -= 0x100000000
    return rgba


def ome_color_to_rgb(val: int) -> tuple[int, int, int]:
    """Convert signed 32-bit OME RGBA integer to (R, G, B)."""
    u = int(val) & 0xFFFFFFFF
    r = (u >> 24) & 0xFF
    g = (u >> 16) & 0xFF
    b = (u >> 8) & 0xFF
    if r == 0 and g == 0 and b == 0:
        return (255, 255, 255)
    return (r, g, b)


@dataclass
class ChannelInfo:
    index: int
    name: str
    rgb: tuple[int, int, int] = (255, 255, 255)
    ex_nm: float | None = None
    em_nm: float | None = None


@dataclass
class MicroscopyMeta:
    src_path: Path
    source_format: SourceFormat
    file_size: int
    width: int
    height: int
    dtype_str: str
    bits_significant: int
    n_pages: int
    n_channels: int
    n_points: int
    n_z: int
    n_t: int
    frames_per_point: int
    total_frames: int
    px_cal_um: float
    z_step_um: float | None
    objective: str
    camera: str
    acq_date: str
    channels: list[ChannelInfo] = field(default_factory=list)
    summary_text: str = ""


@dataclass
class ConvertOptions:
    target_format: TargetFormat = TargetFormat.ND2
    split_points: bool = True
    split_channels: bool = False
    z_projection: ZProjection = ZProjection.NONE
    include_scale_bar: bool = True
    save_individual_channels: bool = False
    overwrite: bool = False
    outdir_override: Path | None = None
    points: list[int] | None = None


@dataclass
class ConvertResult:
    src_path: Path
    output_dir: Path
    output_files: list[Path]
    skipped_files: list[Path]
    elapsed_sec: float
