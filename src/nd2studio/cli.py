"""Command-line interface for ND2Studio."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .converter import convert_file, inspect_file, parse_points_arg
from .models import ConvertOptions, TargetFormat, ZProjection


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="nd2studio",
        description="Nikon Confocal ND2 <-> OME-TIFF & BigTIFF multipoint converter.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_insp = sub.add_parser("inspect", help="Inspect microscopy metadata of a file")
    p_insp.add_argument("file", type=Path, help="Input .nd2 or .tif/.ome.tif file")

    p_conv = sub.add_parser("convert", help="Convert microscopy file(s)")
    p_conv.add_argument("files", nargs="+", type=Path, help="Input file(s)")
    p_conv.add_argument(
        "--to",
        choices=("nd2", "ome-tiff", "png"),
        default="nd2",
        help="Target output format (default: nd2)",
    )
    p_conv.add_argument(
        "--split-points",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Split XY multipoints into separate files (default: enabled)",
    )
    p_conv.add_argument(
        "--split-channels",
        action="store_true",
        help="Export each channel separately (for ome-tiff and png)",
    )
    p_conv.add_argument(
        "--z-proj",
        choices=("none", "max", "mean"),
        default="none",
        help="Z-stack projection mode (default: none)",
    )
    p_conv.add_argument(
        "--scale-bar",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Draw calibrated scale bar on PNG previews (default: enabled)",
    )
    p_conv.add_argument(
        "--channel-pngs",
        action="store_true",
        help="Also save individual channel PNGs when --to png",
    )
    p_conv.add_argument("--overwrite", action="store_true", help="Overwrite existing output files")
    p_conv.add_argument("--points", type=str, default=None, help="1-based point selection (e.g. 1-4)")
    p_conv.add_argument("--outdir", type=Path, default=None, help="Custom output folder override")

    args = parser.parse_args(argv)

    if args.command == "inspect":
        meta = inspect_file(args.file)
        print(f"File:       {meta.src_path}")
        print(f"Format:     {meta.source_format.value}")
        print(f"Dimensions: {meta.summary_text}")
        print(f"Pixel Size: {meta.px_cal_um:.4f} µm/px" if meta.px_cal_um > 0 else "Pixel Size: N/A")
        if meta.z_step_um:
            print(f"Z Step:     {meta.z_step_um:g} µm")
        if meta.objective:
            print(f"Objective:  {meta.objective}")
        if meta.camera:
            print(f"Camera:     {meta.camera}")
        if meta.acq_date:
            print(f"Date:       {meta.acq_date}")
        print("Channels:")
        for ch in meta.channels:
            wl = ""
            if ch.ex_nm or ch.em_nm:
                wl = f" (Ex {ch.ex_nm or '?':g} nm / Em {ch.em_nm or '?':g} nm)"
            print(f"  [{ch.index + 1}] {ch.name} RGB={ch.rgb}{wl}")
        return 0

    for src in args.files:
        meta = inspect_file(src)
        pts = parse_points_arg(args.points, meta.n_points) if args.points else None
        opts = ConvertOptions(
            target_format=TargetFormat(args.to),
            split_points=args.split_points,
            split_channels=args.split_channels,
            z_projection=ZProjection(args.z_proj),
            include_scale_bar=args.scale_bar,
            save_individual_channels=args.channel_pngs,
            overwrite=args.overwrite,
            outdir_override=args.outdir,
            points=pts,
        )
        print(f"Converting {src.name} ({meta.summary_text}) -> {opts.target_format.value}")
        res = convert_file(src, opts, log_cb=lambda m: print(m, flush=True))
        print(
            f"Finished in {res.elapsed_sec:.1f}s -> {res.output_dir} "
            f"(written={len(res.output_files)}, skipped={len(res.skipped_files)})"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
