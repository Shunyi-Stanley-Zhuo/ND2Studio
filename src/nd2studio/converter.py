"""Conversion engine for ND2, OME-TIFF, and calibrated PNG previews."""

from __future__ import annotations

import dataclasses
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable

import limnd2
import numpy as np
import tifffile
from limnd2 import attributes, base, experiment, lite_variant, textinfo

from .models import (
    ConvertOptions,
    ConvertResult,
    MicroscopyMeta,
    TargetFormat,
    ZProjection,
    rgb_to_ome_color,
)
from .preview import draw_scale_bar, render_pseudocolor_rgb, render_single_channel_rgb
from .reader import (
    MicroscopySource,
    clone_experiment_without_loop,
    date_str_to_jdn,
)


def inspect_file(src_path: str | Path) -> MicroscopyMeta:
    """Read dimensions and microscopy metadata without decoding pixel arrays."""
    with MicroscopySource(src_path) as src:
        return src.meta


def parse_points_arg(spec: str, total: int) -> list[int]:
    """Parse 1-based point specification like '1', '2-16', or '1,3,5-8' into 0-based indices."""
    indices: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_s, end_s = part.split("-", 1)
            start, end = int(start_s), int(end_s)
            if not (1 <= start <= end <= total):
                raise ValueError(f"Point range out of bounds (1..{total}): {part}")
            indices.extend(range(start - 1, end))
        else:
            val = int(part)
            if not (1 <= val <= total):
                raise ValueError(f"Point index out of bounds (1..{total}): {val}")
            indices.append(val - 1)
    return list(dict.fromkeys(indices))


def _sanitize_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", name).strip()
    return cleaned or "channel"


def _strip_ome_suffix(path: Path) -> str:
    name = path.name
    for suf in (".ome.tiff", ".ome.tif"):
        if name.lower().endswith(suf):
            return name[: -len(suf)]
    return path.stem


def _collapse_z_frame(
    src: MicroscopySource,
    frame_indices: list[int],
    mode: ZProjection,
    cancel_event: threading.Event | None = None,
) -> np.ndarray:
    """Stream frames and compute MIP or Mean Z-projection -> (H, W, C) in source dtype."""
    first = src.read_frame(frame_indices[0])
    if mode == ZProjection.NONE or len(frame_indices) == 1:
        return first

    if mode == ZProjection.MAX:
        acc = first.copy()
        for f_idx in frame_indices[1:]:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Conversion cancelled by user.")
            np.maximum(acc, src.read_frame(f_idx), out=acc)
        return acc

    # ZProjection.MEAN
    acc_f = first.astype(np.float64)
    for f_idx in frame_indices[1:]:
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Conversion cancelled by user.")
        acc_f += src.read_frame(f_idx)
    acc_f /= float(len(frame_indices))
    if np.issubdtype(first.dtype, np.integer):
        info = np.iinfo(first.dtype)
        return np.clip(np.rint(acc_f), info.min, info.max).astype(first.dtype)
    return acc_f.astype(first.dtype)


def _write_single_nd2(
    src: MicroscopySource,
    out_file: Path,
    frame_indices: list[int],
    job_exp: experiment.ExperimentLevel | None,
    *,
    p_idx: int,
    do_split: bool,
    z_proj: ZProjection,
    progress_cb: Callable[[int, int, str], None] | None,
    done_offset: int,
    total_work_frames: int,
    cancel_event: threading.Event | None,
) -> None:
    meta = src.meta
    tmp_file = out_file.parent / f".{out_file.name}.tmp"
    if tmp_file.exists():
        tmp_file.unlink()

    base_pm = src.base_pm
    base_ti = src.base_ti or textinfo.ImageTextInfo()
    idx_arr = np.asarray(frame_indices, dtype=np.intp)

    collapsed = z_proj != ZProjection.NONE and len(frame_indices) > 1
    n_out_frames = 1 if collapsed else len(frame_indices)

    x_vals = src.double_arrays["X"][idx_arr] if "X" in src.double_arrays else None
    y_vals = src.double_arrays["Y"][idx_arr] if "Y" in src.double_arrays else None
    z_vals = src.double_arrays["Z"][idx_arr] if "Z" in src.double_arrays else None
    acq_times = src.double_arrays["AcqTimesCache"][idx_arr] if "AcqTimesCache" in src.double_arrays else None

    xpos = float(x_vals[0]) if x_vals is not None and len(x_vals) else base_pm.dXPos
    ypos = float(y_vals[0]) if y_vals is not None and len(y_vals) else base_pm.dYPos
    zpos = float(z_vals[len(z_vals) // 2]) if z_vals is not None and len(z_vals) else base_pm.dZPos
    t_ms = float(acq_times[0]) if acq_times is not None and len(acq_times) else base_pm.dTimeMSec

    jdn = (
        date_str_to_jdn(base_ti.sDate)
        if base_pm.dTimeAbsolute < 0
        else base_pm.dTimeAbsolute
    )
    pt_pm = dataclasses.replace(
        base_pm,
        dTimeAbsolute=jdn,
        dTimeMSec=t_ms,
        dXPos=xpos,
        dYPos=ypos,
        dZPos=zpos,
        bZPosAbsolute=True if z_vals is not None else base_pm.bZPosAbsolute,
        uiRow=0,
        uiCol=0,
    )

    desc = base_ti.sDescription
    if do_split:
        desc = re.sub(r"XY\(\d+\)\s*x\s*", "", desc)
    if collapsed:
        desc = re.sub(r"\s*x\s*Z\(\d+\)", "", desc)

    loc_str = (
        f"Point {p_idx + 1:0{max(2, len(str(meta.n_points)))}d}/{meta.n_points} "
        f"(X={xpos:.2f}, Y={ypos:.2f})"
        if do_split
        else base_ti.sLocation
    )
    pt_ti = textinfo.ImageTextInfo(
        TextInfoItem_0=base_ti.sImageID,
        TextInfoItem_1=base_ti.sType,
        TextInfoItem_2=base_ti.sGroup,
        TextInfoItem_3=base_ti.sSampleID,
        TextInfoItem_4=base_ti.sAuthor,
        TextInfoItem_5=desc,
        TextInfoItem_6=base_ti.sCapturing,
        TextInfoItem_7=base_ti.sSampling,
        TextInfoItem_8=loc_str,
        TextInfoItem_9=base_ti.sDate,
        TextInfoItem_10=base_ti.sConclusion,
        TextInfoItem_11=base_ti.sInfo1,
        TextInfoItem_12=base_ti.sInfo2,
        TextInfoItem_13=meta.objective or base_ti.sOptics,
    )

    calib_chunk = lite_variant.encode_lv(
        {
            "SLxCalibration": {
                "dCalibration": (meta.px_cal_um, lite_variant.ELxLiteVariantType.DOUBLE),
                "dAspect": (1.0, lite_variant.ELxLiteVariantType.DOUBLE),
                "bValid": (meta.px_cal_um > 0, lite_variant.ELxLiteVariantType.BOOL),
                "sObjective": (meta.objective, lite_variant.ELxLiteVariantType.STRING),
            }
        }
    )

    img_attrs = attributes.ImageAttributes.create(
        height=meta.height,
        width=meta.width,
        component_count=meta.n_channels,
        bits=meta.bits_significant,
        sequence_count=n_out_frames,
    )

    try:
        with limnd2.Nd2Writer(tmp_file) as writer:
            writer.imageAttributes = img_attrs
            writer.pictureMetadata = pt_pm
            if job_exp is not None:
                writer.experiment = job_exp
            writer.setChunk(base.ND2_CHUNK_NAME_ImageTextInfoLV, pt_ti.to_lv())
            writer.setChunk(b"ImageCalibrationLV|0!", calib_chunk)
            if src.time_source_cache:
                writer.setChunk(base.ND2_CHUNK_NAME_TimeSourceCache, src.time_source_cache)

            slice_idx = np.asarray([frame_indices[0]], dtype=np.intp) if collapsed else idx_arr
            for k, arr in src.double_arrays.items():
                writer.setChunk(f"CustomData|{k}!".encode("ascii"), arr[slice_idx].tobytes())
            for k, arr in src.uint32_arrays.items():
                writer.setChunk(f"CustomData|{k}!".encode("ascii"), arr[slice_idx].tobytes())
            writer.setChunk(
                base.ND2_CHUNK_NAME_AcqFramesCache,
                np.arange(n_out_frames, dtype="<u4").tobytes(),
            )

            if collapsed:
                proj_frame = _collapse_z_frame(src, frame_indices, z_proj, cancel_event)
                t_val = float(acq_times[0]) if acq_times is not None else -1.0
                writer._chunker.setImage(0, proj_frame, acqtime=t_val)
                if progress_cb is not None:
                    progress_cb(
                        done_offset + len(frame_indices),
                        total_work_frames,
                        f"{out_file.name}: projected ({z_proj.value})",
                    )
            else:
                for seq_i, src_frame in enumerate(frame_indices):
                    if cancel_event is not None and cancel_event.is_set():
                        raise InterruptedError("Conversion cancelled by user.")
                    frame = src.read_frame(src_frame)
                    t_val = float(acq_times[seq_i]) if acq_times is not None else -1.0
                    writer._chunker.setImage(seq_i, frame, acqtime=t_val)
                    if progress_cb is not None:
                        progress_cb(
                            done_offset + seq_i + 1,
                            total_work_frames,
                            f"{out_file.name}: {seq_i + 1}/{len(frame_indices)}",
                        )
    except Exception:
        if tmp_file.exists():
            tmp_file.unlink()
        raise

    os.replace(tmp_file, out_file)


def _ome_metadata_dict(
    meta: MicroscopyMeta,
    *,
    axes: str,
    channels: list,
    include_z_step: bool,
) -> dict:
    md: dict = {
        "axes": axes,
        "Channel": {
            "Name": [ch.name for ch in channels],
            "Color": [rgb_to_ome_color(*ch.rgb) for ch in channels],
        },
    }
    if meta.px_cal_um > 0:
        md["PhysicalSizeX"] = meta.px_cal_um
        md["PhysicalSizeXUnit"] = "µm"
        md["PhysicalSizeY"] = meta.px_cal_um
        md["PhysicalSizeYUnit"] = "µm"
    if include_z_step and meta.z_step_um and meta.z_step_um > 0:
        md["PhysicalSizeZ"] = meta.z_step_um
        md["PhysicalSizeZUnit"] = "µm"
    return md


def _write_single_ome_tiff(
    src: MicroscopySource,
    out_file: Path,
    frame_indices: list[int],
    *,
    ch_indices: list[int],
    z_proj: ZProjection,
    progress_cb: Callable[[int, int, str], None] | None,
    done_offset: int,
    total_work_frames: int,
    cancel_event: threading.Event | None,
) -> None:
    meta = src.meta
    tmp_file = out_file.parent / f".{out_file.name}.tmp"
    if tmp_file.exists():
        tmp_file.unlink()

    channels = [meta.channels[i] for i in ch_indices]
    n_c = len(ch_indices)
    collapsed = z_proj != ZProjection.NONE and len(frame_indices) > 1
    n_z = 1 if collapsed else len(frame_indices)

    if n_z > 1 and n_c > 1:
        axes = "ZCYX"
        shape: tuple[int, ...] = (n_z, n_c, meta.height, meta.width)
    elif n_z > 1:
        axes = "ZYX"
        shape = (n_z, meta.height, meta.width)
    elif n_c > 1:
        axes = "CYX"
        shape = (n_c, meta.height, meta.width)
    else:
        axes = "YX"
        shape = (meta.height, meta.width)

    dtype = np.dtype(meta.dtype_str)
    est_bytes = int(np.prod(shape)) * dtype.itemsize
    need_bigtiff = est_bytes > 3_500_000_000
    ome_md = _ome_metadata_dict(
        meta,
        axes=axes,
        channels=channels,
        include_z_step=(n_z > 1),
    )

    def plane_stream():
        if collapsed:
            proj = _collapse_z_frame(src, frame_indices, z_proj, cancel_event)
            for ch in ch_indices:
                yield proj[:, :, ch]
            if progress_cb is not None:
                progress_cb(
                    done_offset + len(frame_indices),
                    total_work_frames,
                    f"{out_file.name}: projected ({z_proj.value})",
                )
        else:
            for seq_i, src_frame in enumerate(frame_indices):
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Conversion cancelled by user.")
                frame = src.read_frame(src_frame)
                for ch in ch_indices:
                    yield frame[:, :, ch]
                if progress_cb is not None:
                    progress_cb(
                        done_offset + seq_i + 1,
                        total_work_frames,
                        f"{out_file.name}: {seq_i + 1}/{len(frame_indices)}",
                    )

    try:
        with tifffile.TiffWriter(tmp_file, ome=True, bigtiff=need_bigtiff) as tw:
            tw.write(
                plane_stream(),
                shape=shape,
                dtype=dtype,
                photometric="minisblack",
                metadata=ome_md,
            )
    except Exception:
        if tmp_file.exists():
            tmp_file.unlink()
        raise

    os.replace(tmp_file, out_file)


def _write_preview_png(
    src: MicroscopySource,
    out_file: Path,
    frame_indices: list[int],
    *,
    z_proj: ZProjection,
    include_scale_bar: bool,
    save_individual_channels: bool,
    prefix: str,
    cancel_event: threading.Event | None,
) -> list[Path]:
    written: list[Path] = []
    meta = src.meta
    effective_proj = z_proj if z_proj != ZProjection.NONE else ZProjection.MAX
    frame_2d = _collapse_z_frame(src, frame_indices, effective_proj, cancel_event)

    merged_rgb = render_pseudocolor_rgb(frame_2d, meta.channels)
    pil_merged = (
        draw_scale_bar(merged_rgb, meta.px_cal_um)
        if include_scale_bar and meta.px_cal_um > 0
        else draw_scale_bar(merged_rgb, 0.0)
    )
    tmp_merged = out_file.parent / f".{out_file.name}.tmp"
    pil_merged.save(tmp_merged, format="PNG")
    os.replace(tmp_merged, out_file)
    written.append(out_file)

    if save_individual_channels and meta.n_channels > 1:
        for ch_idx, ch_info in enumerate(meta.channels):
            ch_rgb = render_single_channel_rgb(frame_2d[:, :, ch_idx], ch_info.rgb)
            pil_ch = (
                draw_scale_bar(ch_rgb, meta.px_cal_um)
                if include_scale_bar and meta.px_cal_um > 0
                else draw_scale_bar(ch_rgb, 0.0)
            )
            ch_file = out_file.parent / f"{prefix}_C{ch_idx + 1}_{_sanitize_name(ch_info.name)}.png"
            tmp_ch = ch_file.parent / f".{ch_file.name}.tmp"
            pil_ch.save(tmp_ch, format="PNG")
            os.replace(tmp_ch, ch_file)
            written.append(ch_file)

    return written


def convert_file(
    src_path: str | Path,
    options: ConvertOptions,
    *,
    progress_cb: Callable[[int, int, str], None] | None = None,
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> ConvertResult:
    """Convert an ND2 / Nikon BigTIFF / OME-TIFF file according to options."""
    t_start = time.perf_counter()
    path = Path(src_path)

    def emit(msg: str) -> None:
        if log_cb is not None:
            log_cb(msg)

    output_files: list[Path] = []
    skipped_files: list[Path] = []

    with MicroscopySource(path) as src:
        meta = src.meta
        base_stem = _strip_ome_suffix(path)
        do_split = bool(options.split_points and meta.n_points > 1)
        selected_pts = (
            options.points
            if options.points is not None
            else (list(range(meta.n_points)) if do_split else [0])
        )
        pad = max(2, len(str(meta.n_points)))

        # Resolve jobs
        if options.target_format == TargetFormat.ND2:
            if do_split:
                target_dir = options.outdir_override or (path.parent / base_stem)
                target_dir.mkdir(parents=True, exist_ok=True)
                pt_exp = clone_experiment_without_loop(
                    src.full_exp, (experiment.ExperimentLoopType.eEtXYPosLoop,)
                )
                if options.z_projection != ZProjection.NONE:
                    pt_exp = clone_experiment_without_loop(
                        pt_exp, (experiment.ExperimentLoopType.eEtZStackLoop,)
                    )
                jobs = [
                    (p_idx, target_dir / f"{p_idx + 1:0{pad}d}.nd2", src.point_frame_lists[p_idx], pt_exp)
                    for p_idx in selected_pts
                ]
            else:
                target_dir = options.outdir_override or path.parent
                target_dir.mkdir(parents=True, exist_ok=True)
                all_frames = [f for fl in src.point_frame_lists for f in fl]
                exp = src.full_exp
                if options.z_projection != ZProjection.NONE:
                    exp = clone_experiment_without_loop(
                        exp, (experiment.ExperimentLoopType.eEtZStackLoop,)
                    )
                suffix = f"_{options.z_projection.value}" if options.z_projection != ZProjection.NONE else ""
                candidate = target_dir / f"{base_stem}{suffix}.nd2"
                if candidate.resolve() == path.resolve():
                    candidate = target_dir / f"{base_stem}{suffix or '_converted'}.nd2"
                jobs = [(0, candidate, all_frames, exp)]

            total_work = sum(len(fl) for _, _, fl, _ in jobs)
            done = 0
            for p_idx, out_file, frame_list, job_exp in jobs:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Conversion cancelled by user.")
                if out_file.exists() and not options.overwrite:
                    skipped_files.append(out_file)
                    done += len(frame_list)
                    emit(f"[Skip] {out_file.name} already exists")
                    if progress_cb is not None:
                        progress_cb(done, total_work, f"Skipped {out_file.name}")
                    continue

                t_job = time.perf_counter()
                _write_single_nd2(
                    src,
                    out_file,
                    frame_list,
                    job_exp,
                    p_idx=p_idx,
                    do_split=do_split,
                    z_proj=options.z_projection,
                    progress_cb=progress_cb,
                    done_offset=done,
                    total_work_frames=total_work,
                    cancel_event=cancel_event,
                )
                done += len(frame_list)
                output_files.append(out_file)
                sz_mb = out_file.stat().st_size / (1024 * 1024)
                emit(f"[Done] {out_file.name} ({sz_mb:.1f} MiB, {time.perf_counter() - t_job:.1f}s)")

        elif options.target_format == TargetFormat.OME_TIFF:
            proj_tag = f"_{options.z_projection.value}" if options.z_projection != ZProjection.NONE else ""
            if do_split or options.split_channels:
                target_dir = options.outdir_override or (path.parent / f"{base_stem}_ome")
            else:
                target_dir = options.outdir_override or path.parent
            target_dir.mkdir(parents=True, exist_ok=True)

            point_groups = (
                [(p_idx, src.point_frame_lists[p_idx]) for p_idx in selected_pts]
                if do_split
                else [(0, [f for fl in src.point_frame_lists for f in fl])]
            )
            ch_groups = (
                [[i] for i in range(meta.n_channels)]
                if options.split_channels and meta.n_channels > 1
                else [list(range(meta.n_channels))]
            )

            ome_jobs = []
            for p_idx, fl in point_groups:
                for ch_list in ch_groups:
                    if do_split and options.split_channels and meta.n_channels > 1:
                        ch_name = _sanitize_name(meta.channels[ch_list[0]].name)
                        fname = f"{p_idx + 1:0{pad}d}_C{ch_list[0] + 1}_{ch_name}{proj_tag}.ome.tif"
                    elif do_split:
                        fname = f"{p_idx + 1:0{pad}d}{proj_tag}.ome.tif"
                    elif options.split_channels and meta.n_channels > 1:
                        ch_name = _sanitize_name(meta.channels[ch_list[0]].name)
                        fname = f"{base_stem}_C{ch_list[0] + 1}_{ch_name}{proj_tag}.ome.tif"
                    else:
                        fname = f"{base_stem}{proj_tag}.ome.tif"
                    ome_jobs.append((target_dir / fname, fl, ch_list))

            total_work = sum(len(fl) for _, fl, _ in ome_jobs)
            done = 0
            for out_file, fl, ch_list in ome_jobs:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Conversion cancelled by user.")
                if out_file.exists() and not options.overwrite:
                    skipped_files.append(out_file)
                    done += len(fl)
                    emit(f"[Skip] {out_file.name} already exists")
                    if progress_cb is not None:
                        progress_cb(done, total_work, f"Skipped {out_file.name}")
                    continue

                t_job = time.perf_counter()
                _write_single_ome_tiff(
                    src,
                    out_file,
                    fl,
                    ch_indices=ch_list,
                    z_proj=options.z_projection,
                    progress_cb=progress_cb,
                    done_offset=done,
                    total_work_frames=total_work,
                    cancel_event=cancel_event,
                )
                done += len(fl)
                output_files.append(out_file)
                sz_mb = out_file.stat().st_size / (1024 * 1024)
                emit(f"[Done] {out_file.name} ({sz_mb:.1f} MiB, {time.perf_counter() - t_job:.1f}s)")

        else:  # TargetFormat.PREVIEW_PNG
            if do_split:
                target_dir = options.outdir_override or (path.parent / f"{base_stem}_preview")
                point_groups = [(p_idx, src.point_frame_lists[p_idx]) for p_idx in selected_pts]
            else:
                target_dir = options.outdir_override or path.parent
                point_groups = [(0, [f for fl in src.point_frame_lists for f in fl])]
            target_dir.mkdir(parents=True, exist_ok=True)

            total_work = sum(len(fl) for _, fl in point_groups)
            done = 0
            for p_idx, fl in point_groups:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Conversion cancelled by user.")
                prefix = f"{p_idx + 1:0{pad}d}" if do_split else base_stem
                out_file = target_dir / f"{prefix}_merged.png"
                if out_file.exists() and not options.overwrite:
                    skipped_files.append(out_file)
                    done += len(fl)
                    emit(f"[Skip] {out_file.name} already exists")
                    if progress_cb is not None:
                        progress_cb(done, total_work, f"Skipped {out_file.name}")
                    continue

                t_job = time.perf_counter()
                written = _write_preview_png(
                    src,
                    out_file,
                    fl,
                    z_proj=options.z_projection,
                    include_scale_bar=options.include_scale_bar,
                    save_individual_channels=options.save_individual_channels or options.split_channels,
                    prefix=prefix,
                    cancel_event=cancel_event,
                )
                done += len(fl)
                output_files.extend(written)
                if progress_cb is not None:
                    progress_cb(done, total_work, f"Saved {out_file.name}")
                emit(f"[Done] {out_file.name} ({len(written)} PNG file(s), {time.perf_counter() - t_job:.1f}s)")

    return ConvertResult(
        src_path=path,
        output_dir=target_dir,
        output_files=output_files,
        skipped_files=skipped_files,
        elapsed_sec=time.perf_counter() - t_start,
    )
