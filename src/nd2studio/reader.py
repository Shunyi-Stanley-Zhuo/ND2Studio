"""Unified streaming microscopy reader for ND2, Nikon BigTIFF, and OME-TIFF/TIFF."""

from __future__ import annotations

import dataclasses
import datetime
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import limnd2
import numpy as np
import tifffile
from limnd2 import base, experiment, experiment_factory, metadata_factory, metadata_tiff, textinfo

from .models import (
    ChannelInfo,
    MicroscopyMeta,
    SourceFormat,
    nikon_color_to_rgb,
    ome_color_to_rgb,
)

TAG_NIKON_CUSTOM_DATA = 65330
TAG_NIKON_PICTURE_METADATA = 65331
TAG_MAX_SAMPLE_VALUE = 281

DOUBLE_CUSTOM_KEYS = (
    "X",
    "Y",
    "Z",
    "Z1",
    "Z2",
    "AcqTimesCache",
    "AcqTimes2Cache",
    "CameraTemp1",
    "Camera_ExposureTime1",
)
UINT32_CUSTOM_KEYS = ("PFS_OFFSET", "PFS_STATUS")


def parse_tag_directory(raw: bytes) -> dict[str, bytes]:
    """Parse Nikon's custom TIFF tag directory (Tag 65330)."""
    if len(raw) < 4:
        raise ValueError("Invalid Tag 65330 data length.")
    n_items = struct.unpack("<I", raw[:4])[0]
    pos = 4
    entries: dict[str, bytes] = {}
    for _ in range(n_items):
        name_len = struct.unpack("<I", raw[pos : pos + 4])[0]
        pos += 4
        name = raw[pos : pos + name_len * 2].decode("utf-16-le")
        pos += name_len * 2
        size, offset = struct.unpack("<II", raw[pos : pos + 8])
        pos += 8
        entries[name] = raw[offset : offset + size]
    return entries


def date_str_to_jdn(date_str: str) -> float:
    """Convert Nikon TextInfo date string to Julian Day Number."""
    cleaned = " ".join(date_str.strip().split())
    for fmt in ("%m/%d/%Y %I:%M:%S %p", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.datetime.strptime(cleaned, fmt)
            a = (14 - dt.month) // 12
            y = dt.year + 4800 - a
            m = dt.month + 12 * a - 3
            jdn_int = (
                dt.day
                + (153 * m + 2) // 5
                + 365 * y
                + y // 4
                - y // 100
                + y // 400
                - 32045
            )
            frac_day = (dt.hour - 12) / 24.0 + dt.minute / 1440.0 + dt.second / 86400.0
            return jdn_int + frac_day
        except ValueError:
            continue
    return -1.0


def clone_experiment_without_loop(
    node: experiment.ExperimentLevel | None,
    drop_types: tuple[experiment.ExperimentLoopType, ...],
) -> experiment.ExperimentLevel | None:
    """Clone an ExperimentLevel chain, removing any loop whose eType is in drop_types."""
    if node is None:
        return None
    next_cloned: list[experiment.ExperimentLevel] | None = None
    if node.ppNextLevelEx:
        children = []
        for child in node.ppNextLevelEx:
            c = clone_experiment_without_loop(child, drop_types)
            if c is not None:
                children.append(c)
        next_cloned = children or None

    if node.eType in drop_types:
        return next_cloned[0] if next_cloned else None

    return dataclasses.replace(
        node,
        uiNextLevelCount=len(next_cloned) if next_cloned else 0,
        ppNextLevelEx=next_cloned,
    )


def analyze_experiment_loops(
    full_exp: experiment.ExperimentLevel | None,
    total_frames: int,
) -> tuple[int, int, int, float | None, list[list[int]]]:
    """Walk ExperimentLevel chain -> (n_points, n_z, n_t, z_step_um, point_frame_lists)."""
    xy_idx_in_chain: int | None = None
    loop_counts: list[int] = []
    z_count = 1
    t_count = 1
    z_step: float | None = None

    cur = full_exp
    while cur is not None:
        if cur.eType == experiment.ExperimentLoopType.eEtXYPosLoop:
            xy_idx_in_chain = len(loop_counts)
            cnt = int(getattr(cur.uLoopPars, "uiCount", 1) or 1)
            loop_counts.append(cnt)
        elif cur.eType == experiment.ExperimentLoopType.eEtZStackLoop:
            cnt = int(getattr(cur.uLoopPars, "uiCount", 1) or 1)
            z_count = cnt
            step = getattr(cur.uLoopPars, "dZStep", None)
            if step is not None and float(step) > 0:
                z_step = float(step)
            loop_counts.append(cnt)
        elif cur.eType in (
            experiment.ExperimentLoopType.eEtTimeLoop,
            experiment.ExperimentLoopType.eEtNETimeLoop,
        ):
            cnt = int(getattr(cur.uLoopPars, "uiCount", 1) or 1)
            t_count *= cnt
            loop_counts.append(cnt)
        cur = cur.ppNextLevelEx[0] if cur.ppNextLevelEx else None

    if xy_idx_in_chain is not None and loop_counts[xy_idx_in_chain] > 1:
        n_points = loop_counts[xy_idx_in_chain]
        outer_prod = 1
        for c in loop_counts[:xy_idx_in_chain]:
            outer_prod *= c
        inner_prod = 1
        for c in loop_counts[xy_idx_in_chain + 1 :]:
            inner_prod *= c

        if outer_prod * n_points * inner_prod == total_frames:
            point_frames = [
                [
                    (o * n_points + p) * inner_prod + i
                    for o in range(outer_prod)
                    for i in range(inner_prod)
                ]
                for p in range(n_points)
            ]
            return n_points, z_count, t_count, z_step, point_frames

        if total_frames % n_points == 0:
            fpp = total_frames // n_points
            point_frames = [list(range(p * fpp, (p + 1) * fpp)) for p in range(n_points)]
            return n_points, z_count, t_count, z_step, point_frames

    return 1, z_count, t_count, z_step, [list(range(total_frames))]


def _extract_channels_from_pm(pm) -> list[ChannelInfo]:
    channels: list[ChannelInfo] = []
    for idx, pl in enumerate(pm.sPicturePlanes.sPlaneNew):
        ex_nm: float | None = None
        em_nm: float | None = None
        try:
            flt = pl.pFilterPath.m_pFilter[0]
            ex_pts = flt.m_ExcitationSpectrum.pPoint
            em_pts = flt.m_EmissionSpectrum.pPoint
            if ex_pts and ex_pts[0].dWavelength > 0:
                ex_nm = float(ex_pts[0].dWavelength)
            if em_pts and em_pts[0].dWavelength > 0:
                em_nm = float(em_pts[0].dWavelength)
        except Exception:
            pass
        channels.append(
            ChannelInfo(
                index=idx,
                name=pl.sDescription or f"Channel {idx + 1}",
                rgb=nikon_color_to_rgb(pl.uiColor),
                ex_nm=ex_nm,
                em_nm=em_nm,
            )
        )
    return channels


def _extract_camera_and_objective(pm, ti) -> tuple[str, str]:
    objective = (ti.sOptics or "").strip() if ti else ""
    camera = ""
    try:
        ss = pm.sPicturePlanes.sSampleSetting[0]
        if not objective:
            objective = (ss.pObjectiveSetting.wsObjectiveName or "").strip()
        camera = (ss.pCameraSetting.CameraUserName or ss.pCameraSetting.CameraUniqueName or "").strip()
    except Exception:
        pass
    return objective, camera


def _build_summary(
    n_points: int,
    n_z: int,
    n_t: int,
    n_ch: int,
    fpp: int,
    width: int,
    height: int,
    bits: int,
) -> str:
    parts = []
    if n_t > 1:
        parts.append(f"{n_t} T")
    if n_points > 1:
        parts.append(f"{n_points} Points")
    if n_z > 1:
        parts.append(f"{n_z} Z")
    elif fpp > 1 and n_points == 1 and n_t == 1:
        parts.append(f"{fpp} Frames")
    parts.append(f"{n_ch} Ch")
    return f"{' x '.join(parts)} ({width}x{height}, {bits}-bit)"


def _parse_ome_xml(ome_xml: str | None) -> dict:
    info: dict = {
        "px_cal_um": 0.0,
        "z_step_um": None,
        "objective": "",
        "acq_date": "",
        "channels": [],
    }
    if not ome_xml:
        return info
    try:
        root = ET.fromstring(ome_xml)
    except ET.ParseError:
        return info

    def _strip(tag: str) -> str:
        return tag.split("}", 1)[-1]

    for elem in root.iter():
        tname = _strip(elem.tag)
        if tname == "Pixels":
            for attr in ("PhysicalSizeX", "PhysicalSizeY"):
                val = elem.attrib.get(attr)
                if val and info["px_cal_um"] <= 0:
                    try:
                        info["px_cal_um"] = float(val)
                    except ValueError:
                        pass
            zval = elem.attrib.get("PhysicalSizeZ")
            if zval:
                try:
                    zf = float(zval)
                    if zf > 0:
                        info["z_step_um"] = zf
                except ValueError:
                    pass
        elif tname == "Channel":
            idx = len(info["channels"])
            name = elem.attrib.get("Name") or f"Channel {idx + 1}"
            color_str = elem.attrib.get("Color")
            rgb = (255, 255, 255)
            if color_str is not None:
                try:
                    rgb = ome_color_to_rgb(int(color_str))
                except ValueError:
                    pass
            ex_nm = None
            em_nm = None
            for key, target in (("ExcitationWavelength", "ex"), ("EmissionWavelength", "em")):
                v = elem.attrib.get(key)
                if v:
                    try:
                        vf = float(v)
                        if vf > 0:
                            if target == "ex":
                                ex_nm = vf
                            else:
                                em_nm = vf
                    except ValueError:
                        pass
            info["channels"].append(ChannelInfo(index=idx, name=name, rgb=rgb, ex_nm=ex_nm, em_nm=em_nm))
        elif tname == "Objective" and not info["objective"]:
            info["objective"] = elem.attrib.get("Model") or elem.attrib.get("ID") or ""
        elif tname == "AcquisitionDate" and not info["acq_date"] and elem.text:
            info["acq_date"] = elem.text.strip()
    return info


class MicroscopySource:
    """Uniform streaming reader across .nd2, Nikon BigTIFF, and OME-TIFF/TIFF."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._nd2: limnd2.Nd2Reader | None = None
        self._tif: tifffile.TiffFile | None = None

        self.meta: MicroscopyMeta
        self.point_frame_lists: list[list[int]] = []
        self.base_pm = None
        self.full_exp: experiment.ExperimentLevel | None = None
        self.base_ti: textinfo.ImageTextInfo | None = None
        self.time_source_cache: bytes | None = None
        self.double_arrays: dict[str, np.ndarray] = {}
        self.uint32_arrays: dict[str, np.ndarray] = {}
        self._page_lookup: list[list[int]] = []  # for generic/OME TIFF: frame_idx -> [page_idx_per_ch]
        self._dtype: np.dtype = np.dtype(np.uint16)

    def __enter__(self) -> "MicroscopySource":
        if not self.path.is_file():
            raise FileNotFoundError(f"File not found: {self.path}")
        if self.path.suffix.lower() == ".nd2":
            self._open_nd2()
        else:
            self._open_tiff()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._nd2 is not None:
            self._nd2.finalize()
            self._nd2 = None
        if self._tif is not None:
            self._tif.close()
            self._tif = None

    def _open_nd2(self) -> None:
        r = limnd2.Nd2Reader(self.path)
        self._nd2 = r
        attrs = r.imageAttributes
        pm = r.pictureMetadata
        exp = r.experiment
        ti = r.imageTextInfo

        self.base_pm = pm
        self.full_exp = exp
        self.base_ti = ti
        self._dtype = np.dtype(attrs.dtype)

        n_ch = int(attrs.uiComp)
        total_frames = int(attrs.uiSequenceCount)
        n_points, n_z, n_t, z_step, pt_lists = analyze_experiment_loops(exp, total_frames)
        self.point_frame_lists = pt_lists

        for k in DOUBLE_CUSTOM_KEYS:
            raw = r.chunk(f"CustomData|{k}!".encode("ascii"))
            if raw and len(raw) == total_frames * 8:
                self.double_arrays[k] = np.frombuffer(raw, dtype="<f8").copy()
        for k in UINT32_CUSTOM_KEYS:
            raw = r.chunk(f"CustomData|{k}!".encode("ascii"))
            if raw and len(raw) == total_frames * 4:
                self.uint32_arrays[k] = np.frombuffer(raw, dtype="<u4").copy()
        self.time_source_cache = r.chunk(base.ND2_CHUNK_NAME_TimeSourceCache)

        channels = _extract_channels_from_pm(pm)
        px_cal = float(pm.sPicturePlanes.sPlaneNew[0].dObjCalibration1to1) if pm.sPicturePlanes.sPlaneNew else 0.0
        if px_cal <= 0:
            px_cal = float(r.imageDataCalibration[3] or 0.0)
        objective, camera = _extract_camera_and_objective(pm, ti)
        acq_date = ti.sDate if ti else ""
        fpp = total_frames // n_points if n_points else total_frames

        self.meta = MicroscopyMeta(
            src_path=self.path,
            source_format=SourceFormat.ND2,
            file_size=self.path.stat().st_size,
            width=int(attrs.uiWidth),
            height=int(attrs.uiHeight),
            dtype_str=str(self._dtype),
            bits_significant=int(attrs.uiBpcSignificant or self._dtype.itemsize * 8),
            n_pages=total_frames * n_ch,
            n_channels=n_ch,
            n_points=n_points,
            n_z=n_z,
            n_t=n_t,
            frames_per_point=fpp,
            total_frames=total_frames,
            px_cal_um=px_cal,
            z_step_um=z_step,
            objective=objective,
            camera=camera,
            acq_date=acq_date,
            channels=channels,
            summary_text=_build_summary(
                n_points, n_z, n_t, n_ch, fpp, int(attrs.uiWidth), int(attrs.uiHeight),
                int(attrs.uiBpcSignificant or self._dtype.itemsize * 8),
            ),
        )

    def _open_tiff(self) -> None:
        tif = tifffile.TiffFile(self.path)
        self._tif = tif
        if not tif.pages:
            raise ValueError("TIFF file contains no image pages.")
        last_tags = tif.pages[-1].tags
        if TAG_NIKON_CUSTOM_DATA in last_tags and TAG_NIKON_PICTURE_METADATA in last_tags:
            self._init_nikon_tiff(tif)
        else:
            self._init_generic_or_ome_tiff(tif)

    def _init_nikon_tiff(self, tif: tifffile.TiffFile) -> None:
        last_tags = tif.pages[-1].tags
        d65330 = parse_tag_directory(bytes(last_tags[TAG_NIKON_CUSTOM_DATA].value))
        base_pm = metadata_tiff.picture_metadata_from_tiff_tag(
            bytes(last_tags[TAG_NIKON_PICTURE_METADATA].value)
        )
        if base_pm is None:
            raise ValueError("Failed to decode Nikon PictureMetadata (Tag 65331).")

        full_exp = (
            experiment.ExperimentLevel.from_lv(d65330["ExperimentTiffV1_0"])
            if "ExperimentTiffV1_0" in d65330
            else None
        )
        base_ti = (
            textinfo.ImageTextInfo.from_lv(d65330["TextInfoTiffV1_0"])
            if "TextInfoTiffV1_0" in d65330
            else textinfo.ImageTextInfo()
        )
        self.base_pm = base_pm
        self.full_exp = full_exp
        self.base_ti = base_ti
        self.time_source_cache = d65330.get("TimeSourceCache")

        page0 = tif.pages[0]
        self._dtype = np.dtype(page0.dtype)
        height, width = page0.shape[:2]
        n_pages = len(tif.pages)
        bits = self._detect_tiff_bits(page0)

        n_ch = int(base_pm.sPicturePlanes.uiCount)
        if n_ch <= 0 or n_pages % n_ch != 0:
            raise ValueError(f"IFD count ({n_pages}) is not divisible by channels ({n_ch}).")
        total_frames = n_pages // n_ch

        n_points, n_z, n_t, z_step, pt_lists = analyze_experiment_loops(full_exp, total_frames)
        self.point_frame_lists = pt_lists

        for k in DOUBLE_CUSTOM_KEYS:
            if k in d65330 and len(d65330[k]) == total_frames * 8:
                self.double_arrays[k] = np.frombuffer(d65330[k], dtype="<f8").copy()
        for k in UINT32_CUSTOM_KEYS:
            if k in d65330 and len(d65330[k]) == total_frames * 4:
                self.uint32_arrays[k] = np.frombuffer(d65330[k], dtype="<u4").copy()

        channels = _extract_channels_from_pm(base_pm)
        px_cal = float(base_pm.sPicturePlanes.sPlaneNew[0].dObjCalibration1to1) if base_pm.sPicturePlanes.sPlaneNew else 0.0
        objective, camera = _extract_camera_and_objective(base_pm, base_ti)
        fpp = total_frames // n_points if n_points else total_frames

        self.meta = MicroscopyMeta(
            src_path=self.path,
            source_format=SourceFormat.NIKON_TIFF,
            file_size=self.path.stat().st_size,
            width=width,
            height=height,
            dtype_str=str(self._dtype),
            bits_significant=bits,
            n_pages=n_pages,
            n_channels=n_ch,
            n_points=n_points,
            n_z=n_z,
            n_t=n_t,
            frames_per_point=fpp,
            total_frames=total_frames,
            px_cal_um=px_cal,
            z_step_um=z_step,
            objective=objective,
            camera=camera,
            acq_date=base_ti.sDate,
            channels=channels,
            summary_text=_build_summary(n_points, n_z, n_t, n_ch, fpp, width, height, bits),
        )

    def _init_generic_or_ome_tiff(self, tif: tifffile.TiffFile) -> None:
        series = tif.series[0]
        axes = series.axes
        shape = series.shape
        self._dtype = np.dtype(series.dtype)
        pages = series.pages

        # Resolve Y, X, C, Z, T from series.axes
        dim = dict(zip(axes, shape))
        height = int(dim.get("Y", tif.pages[0].shape[0]))
        width = int(dim.get("X", tif.pages[0].shape[1]))
        n_ch = int(dim.get("C", dim.get("S", 1)))
        n_z = int(dim.get("Z", 1))
        n_t = int(dim.get("T", 1))
        total_frames = n_z * n_t

        # Build frame -> [page_idx_per_ch] mapping
        if "S" in axes and axes.endswith("YXS"):
            # Interleaved RGB/multi-sample single page per frame
            self._page_lookup = [[f] for f in range(len(pages))]
        else:
            # Determine page axes (axes without Y, X, S)
            page_axes = [ax for ax in axes if ax not in ("Y", "X", "S")]
            page_shape = [dim[ax] for ax in page_axes]
            self._page_lookup = []
            for t in range(n_t):
                for z in range(n_z):
                    ch_pages = []
                    for c in range(n_ch):
                        coord = {"T": t, "Z": z, "C": c}
                        flat = 0
                        for ax, sz in zip(page_axes, page_shape):
                            flat = flat * sz + coord.get(ax, 0)
                        ch_pages.append(flat)
                    self._page_lookup.append(ch_pages)

        ome_info = _parse_ome_xml(tif.ome_metadata)
        src_fmt = SourceFormat.OME_TIFF if tif.ome_metadata else SourceFormat.TIFF
        channels: list[ChannelInfo] = ome_info["channels"]
        if len(channels) != n_ch:
            channels = [
                channels[i] if i < len(channels) else ChannelInfo(index=i, name=f"Channel {i + 1}")
                for i in range(n_ch)
            ]

        # Build synthetic PictureMetadata & ExperimentLevel so OME-TIFF -> ND2 preserves metadata
        planes = []
        for ch in channels:
            hex_color = f"#{ch.rgb[0]:02x}{ch.rgb[1]:02x}{ch.rgb[2]:02x}"
            planes.append(
                metadata_factory.Plane(
                    name=ch.name,
                    modality="fluorescence",
                    color=hex_color,
                    excitation_wavelength=int(round(ch.ex_nm)) if ch.ex_nm else None,
                    emission_wavelength=int(round(ch.em_nm)) if ch.em_nm else None,
                )
            )
        px_cal = float(ome_info["px_cal_um"] or 0.0)
        mf = metadata_factory.MetadataFactory(
            planes=planes,
            pixel_calibration=px_cal if px_cal > 0 else -1.0,
        )
        self.base_pm = mf.createMetadata()

        z_step = ome_info["z_step_um"]
        exp_kwargs: dict = {}
        if n_t > 1:
            exp_kwargs["t"] = n_t
        if n_z > 1:
            exp_kwargs["z"] = {"count": n_z, "step": float(z_step or 1.0)}
        self.full_exp = experiment_factory.ExperimentFactory(**exp_kwargs).createExperiment() if exp_kwargs else None

        bits = self._detect_tiff_bits(tif.pages[0])
        self.base_ti = textinfo.ImageTextInfo(
            TextInfoItem_5=f"Metadata:\r\nDimensions: λ({n_ch}) x Z({n_z})",
            TextInfoItem_9=ome_info["acq_date"],
            TextInfoItem_13=ome_info["objective"],
        )
        self.point_frame_lists = [list(range(total_frames))]

        self.meta = MicroscopyMeta(
            src_path=self.path,
            source_format=src_fmt,
            file_size=self.path.stat().st_size,
            width=width,
            height=height,
            dtype_str=str(self._dtype),
            bits_significant=bits,
            n_pages=len(tif.pages),
            n_channels=n_ch,
            n_points=1,
            n_z=n_z,
            n_t=n_t,
            frames_per_point=total_frames,
            total_frames=total_frames,
            px_cal_um=px_cal,
            z_step_um=z_step,
            objective=ome_info["objective"],
            camera="",
            acq_date=ome_info["acq_date"],
            channels=channels,
            summary_text=_build_summary(1, n_z, n_t, n_ch, total_frames, width, height, bits),
        )

    @staticmethod
    def _detect_tiff_bits(page0) -> int:
        dtype = page0.dtype
        max_tag = page0.tags.get(TAG_MAX_SAMPLE_VALUE)
        if max_tag is not None:
            val = int(max_tag.value)
            if val > 0 and (val & (val + 1)) == 0:
                bits = val.bit_length()
                if 8 <= bits <= dtype.itemsize * 8:
                    return bits
        return dtype.itemsize * 8

    def read_frame(self, frame_idx: int) -> np.ndarray:
        """Return frame as (H, W, C) ndarray of source dtype."""
        if self._nd2 is not None:
            img = self._nd2.image(frame_idx)
            if img.ndim == 2:
                return img[:, :, np.newaxis]
            return img

        assert self._tif is not None
        if self.meta.source_format == SourceFormat.NIKON_TIFF:
            n_ch = self.meta.n_channels
            buf = np.empty((self.meta.height, self.meta.width, n_ch), dtype=self._dtype)
            base_ifd = frame_idx * n_ch
            for ch in range(n_ch):
                buf[:, :, ch] = self._tif.pages[base_ifd + ch].asarray()
            return buf

        # Generic / OME-TIFF
        series = self._tif.series[0]
        ch_pages = self._page_lookup[frame_idx]
        if len(ch_pages) == 1 and self.meta.n_channels > 1:
            arr = series.pages[ch_pages[0]].asarray()
            return arr
        if len(ch_pages) == 1:
            arr = series.pages[ch_pages[0]].asarray()
            return arr[:, :, np.newaxis] if arr.ndim == 2 else arr
        buf = np.empty((self.meta.height, self.meta.width, self.meta.n_channels), dtype=self._dtype)
        for ch, pg_idx in enumerate(ch_pages):
            buf[:, :, ch] = series.pages[pg_idx].asarray()
        return buf
