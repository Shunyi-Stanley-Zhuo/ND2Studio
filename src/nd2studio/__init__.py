"""ND2Studio — Nikon Confocal ND2 & BigTIFF Converter Studio."""

__version__ = "1.0.0"

from .converter import convert_file, inspect_file
from .models import (
    ChannelInfo,
    ConvertOptions,
    ConvertResult,
    MicroscopyMeta,
    SourceFormat,
    TargetFormat,
    ZProjection,
)

__all__ = [
    "__version__",
    "ChannelInfo",
    "ConvertOptions",
    "ConvertResult",
    "MicroscopyMeta",
    "SourceFormat",
    "TargetFormat",
    "ZProjection",
    "convert_file",
    "inspect_file",
]
