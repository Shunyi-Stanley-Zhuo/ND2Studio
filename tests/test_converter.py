"""Automated unit and integration tests for ND2Studio."""

from __future__ import annotations

import os
from pathlib import Path

import limnd2
import nd2
import numpy as np
import pytest
import tifffile
from limnd2 import attributes, base, experiment_factory, metadata_factory
from PIL import Image

from nd2studio import (
    ConvertOptions,
    TargetFormat,
    ZProjection,
    convert_file,
    inspect_file,
)


def _create_synthetic_multipoint_nd2(
    path: Path,
    *,
    n_points: int = 3,
    n_z: int = 4,
    h: int = 64,
    w: int = 64,
) -> np.ndarray:
    """Create a synthetic (P, Z, H, W, 3) uint16 multipoint ND2 file and return its ground-truth array."""
    rng = np.random.default_rng(42)
    gt = rng.integers(50, 3500, size=(n_points, n_z, h, w, 3), dtype=np.uint16)

    planes = [
        metadata_factory.Plane(
            name="FAR RED",
            modality="fluorescence",
            color="#ff00ff",
            excitation_wavelength=640,
            emission_wavelength=670,
        ),
        metadata_factory.Plane(
            name="GREEN",
            modality="fluorescence",
            color="#00ff00",
            excitation_wavelength=488,
            emission_wavelength=525,
        ),
        metadata_factory.Plane(
            name="DAPI",
            modality="fluorescence",
            color="#0000ff",
            excitation_wavelength=405,
            emission_wavelength=450,
        ),
    ]
    pm = metadata_factory.MetadataFactory(planes=planes, pixel_calibration=0.325).createMetadata()

    x_coords = [100.0 * (p + 1) for p in range(n_points)]
    y_coords = [200.0 * (p + 1) for p in range(n_points)]
    fac = experiment_factory.ExperimentFactory(
        m={"count": n_points, "xcoords": x_coords, "ycoords": y_coords} if n_points > 1 else None,
        z={"count": n_z, "step": 0.9},
    )
    exp = fac.createExperiment()

    total_frames = n_points * n_z
    attrs = attributes.ImageAttributes.create(
        height=h,
        width=w,
        component_count=3,
        bits=12,
        sequence_count=total_frames,
    )

    x_arr = np.repeat(np.array(x_coords, dtype="<f8"), n_z)
    y_arr = np.repeat(np.array(y_coords, dtype="<f8"), n_z)
    z_arr = np.tile(np.arange(n_z, dtype="<f8") * 0.9, n_points)
    t_arr = np.arange(total_frames, dtype="<f8") * 100.0

    with limnd2.Nd2Writer(path) as writer:
        writer.imageAttributes = attrs
        writer.pictureMetadata = pm
        writer.experiment = exp
        writer.setChunk(b"CustomData|X!", x_arr.tobytes())
        writer.setChunk(b"CustomData|Y!", y_arr.tobytes())
        writer.setChunk(b"CustomData|Z!", z_arr.tobytes())
        writer.setChunk(b"CustomData|AcqTimesCache!", t_arr.tobytes())
        seq = 0
        for p in range(n_points):
            for z in range(n_z):
                writer.setImage(seq, gt[p, z])
                seq += 1

    return gt


def test_multipoint_nd2_split(tmp_path: Path) -> None:
    src = tmp_path / "sample.nd2"
    gt = _create_synthetic_multipoint_nd2(src, n_points=3, n_z=4)

    meta = inspect_file(src)
    assert meta.n_points == 3
    assert meta.n_z == 4
    assert meta.n_channels == 3
    assert abs(meta.px_cal_um - 0.325) < 1e-6
    assert abs((meta.z_step_um or 0) - 0.9) < 1e-6

    res = convert_file(src, ConvertOptions(target_format=TargetFormat.ND2, split_points=True))
    assert len(res.output_files) == 3
    assert res.output_dir == tmp_path / "sample"

    for p, out_nd2 in enumerate(res.output_files):
        assert out_nd2.name == f"{p + 1:02d}.nd2"
        with nd2.ND2File(out_nd2) as f:
            assert f.sizes == {"Z": 4, "C": 3, "Y": 64, "X": 64}
            vs = f.voxel_size()
            assert abs(vs.x - 0.325) < 1e-6
            assert abs(vs.z - 0.9) < 1e-6
            arr = f.asarray()  # (Z, C, Y, X)
            for z in range(4):
                for c in range(3):
                    assert np.array_equal(arr[z, c], gt[p, z, :, :, c])
        with limnd2.Nd2Reader(out_nd2) as r:
            assert abs(r.pictureMetadata.dXPos - 100.0 * (p + 1)) < 1e-6
            assert abs(r.pictureMetadata.dYPos - 200.0 * (p + 1)) < 1e-6


def test_nd2_ome_tiff_roundtrip(tmp_path: Path) -> None:
    src = tmp_path / "single.nd2"
    gt = _create_synthetic_multipoint_nd2(src, n_points=1, n_z=4)

    # ND2 -> OME-TIFF
    res_ome = convert_file(
        src,
        ConvertOptions(target_format=TargetFormat.OME_TIFF, split_points=False),
    )
    assert len(res_ome.output_files) == 1
    ome_path = res_ome.output_files[0]
    assert ome_path.name == "single.ome.tif"

    ome_meta = inspect_file(ome_path)
    assert ome_meta.n_z == 4
    assert ome_meta.n_channels == 3
    assert abs(ome_meta.px_cal_um - 0.325) < 1e-6
    assert abs((ome_meta.z_step_um or 0) - 0.9) < 1e-6
    assert [c.name for c in ome_meta.channels] == ["FAR RED", "GREEN", "DAPI"]
    assert [c.rgb for c in ome_meta.channels] == [(255, 0, 255), (0, 255, 0), (0, 0, 255)]

    # OME-TIFF -> ND2
    roundtrip_dir = tmp_path / "back"
    res_nd2 = convert_file(
        ome_path,
        ConvertOptions(target_format=TargetFormat.ND2, split_points=False, outdir_override=roundtrip_dir),
    )
    assert len(res_nd2.output_files) == 1
    with nd2.ND2File(res_nd2.output_files[0]) as f:
        assert f.sizes == {"Z": 4, "C": 3, "Y": 64, "X": 64}
        vs = f.voxel_size()
        assert abs(vs.x - 0.325) < 1e-6
        assert abs(vs.z - 0.9) < 1e-6
        arr = f.asarray()
        for z in range(4):
            for c in range(3):
                assert np.array_equal(arr[z, c], gt[0, z, :, :, c])


def test_z_projection_max_and_mean(tmp_path: Path) -> None:
    src = tmp_path / "zstack.nd2"
    gt = _create_synthetic_multipoint_nd2(src, n_points=1, n_z=4)

    res_max = convert_file(
        src,
        ConvertOptions(
            target_format=TargetFormat.OME_TIFF,
            split_points=False,
            z_projection=ZProjection.MAX,
        ),
    )
    with tifffile.TiffFile(res_max.output_files[0]) as tf:
        arr_max = tf.asarray()  # (C, Y, X)
        assert arr_max.shape == (3, 64, 64)
        expected_max = np.max(gt[0], axis=0).transpose(2, 0, 1)
        assert np.array_equal(arr_max, expected_max)

    res_mean = convert_file(
        src,
        ConvertOptions(
            target_format=TargetFormat.ND2,
            split_points=False,
            z_projection=ZProjection.MEAN,
        ),
    )
    with nd2.ND2File(res_mean.output_files[0]) as f:
        arr_mean = f.asarray()  # (C, Y, X)
        assert arr_mean.shape == (3, 64, 64)
        expected_mean = np.rint(np.mean(gt[0].astype(np.float64), axis=0)).astype(np.uint16).transpose(2, 0, 1)
        assert np.array_equal(arr_mean, expected_mean)


def test_split_channels_ome_tiff(tmp_path: Path) -> None:
    src = tmp_path / "split_ch.nd2"
    gt = _create_synthetic_multipoint_nd2(src, n_points=1, n_z=4)

    res = convert_file(
        src,
        ConvertOptions(
            target_format=TargetFormat.OME_TIFF,
            split_points=False,
            split_channels=True,
        ),
    )
    assert len(res.output_files) == 3
    for c, fpath in enumerate(res.output_files):
        with tifffile.TiffFile(fpath) as tf:
            arr = tf.asarray()  # (Z, Y, X)
            assert arr.shape == (4, 64, 64)
            assert np.array_equal(arr, gt[0, :, :, :, c])


def test_preview_png_with_scale_bar_and_channels(tmp_path: Path) -> None:
    src = tmp_path / "preview.nd2"
    _create_synthetic_multipoint_nd2(src, n_points=2, n_z=3, h=256, w=256)

    res = convert_file(
        src,
        ConvertOptions(
            target_format=TargetFormat.PREVIEW_PNG,
            split_points=True,
            include_scale_bar=True,
            save_individual_channels=True,
        ),
    )
    # 2 points * (1 merged + 3 channels) = 8 PNGs
    assert len(res.output_files) == 8
    for p in res.output_files:
        with Image.open(p) as im:
            assert im.size == (256, 256)
            assert im.mode == "RGB"


def test_gui_offscreen_smoke(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from nd2studio.gui import MainWindow

    app = QApplication.instance() or QApplication([])
    src = tmp_path / "gui_test.nd2"
    _create_synthetic_multipoint_nd2(src, n_points=2, n_z=3)

    win = MainWindow()
    meta = inspect_file(src)
    win.add_paths([src])
    win._on_file_inspected(str(src.resolve()), meta, "")
    win.populate_inspector(meta)

    assert win.table.rowCount() == 1
    assert win.list_channels.count() == 3
    assert "2 Points" in win.lbl_insp_dims.text()
    win.close()
    app.processEvents()
