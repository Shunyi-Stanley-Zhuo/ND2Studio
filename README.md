# ND2Studio

[![CI](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/actions/workflows/ci.yml/badge.svg)](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/actions/workflows/ci.yml)
[![Release](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/actions/workflows/release.yml/badge.svg)](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-teal.svg)](LICENSE)

**Free, fast, zero-code desktop studio for Nikon Confocal microscopy (`ND2` ↔ `OME-TIFF` / `BigTIFF` / `PNG`).**

Designed for wet-lab biologists and imaging cores: drag and drop massive 10–30+ GB Nikon `.nd2` or exported Nikon BigTIFF files to convert formats bidirectionally, split multipoint acquisitions, compute Z-projections (`MIP` / `Mean`), inspect microscope metadata, and export publication-ready pseudocolor PNG previews with calibrated scale bars—using streaming I/O so your laptop never runs out of RAM.

---

## Download (No Coding Required)

Grab the latest installer for your system from [**GitHub Releases**](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/releases/latest):

- **macOS (Apple Silicon)**: `ND2Studio-<version>-macOS-arm64.dmg` — drag **ND2Studio.app** to Applications
- **Windows (64-bit)**: `ND2Studio-<version>-Windows-x64-Setup.exe` — double-click to install (adds Desktop, Start Menu, and Right-Click **Send to** shortcuts; no admin rights required)
- **Windows Portable**: `ND2Studio-<version>-Windows-x64-Portable.zip` — unzip and run `ND2Studio.exe`

---

## What It Can Do

| Feature | Details |
|---|---|
| **Bidirectional `ND2 ↔ OME-TIFF`** | Convert Nikon `.nd2` to Fiji/QuPath/Imaris-ready `.ome.tif`, and convert `.ome.tif` or Nikon BigTIFF back into standard `.nd2`. |
| **Multipoint Splitting** | Automatically parses Nikon `ExperimentTiffV1_0` / `ND2` loop trees (`XY x Z x C` or `T x XY x Z x C`) and splits each stage position into `01.nd2`..`NN.nd2` (or `.ome.tif` / `.png`). |
| **Bit-for-Bit & Streaming** | Streams one frame/plane at a time via `limnd2` and `tifffile`—handles 30 GB+ datasets with minimal RAM usage. |
| **Full Metadata Preservation** | Preserves XY pixel calibration (`µm/px`), Z-step size, objective, camera info, channel names, pseudocolor LUTs, excitation/emission wavelengths, per-point XYZ stage coordinates, and timestamps. |
| **Z-Projections (`MIP` / `Mean`)** | Collapse 3D Z-stacks into crisp 2D Max Intensity or Mean Intensity projections in `.nd2`, `.ome.tif`, or `.png`. |
| **Channel Splitting & Scale-Bar PNGs** | Split channels into individual `.ome.tif` or `.png` files, and render additive pseudocolor composite PNGs with calibrated `µm` scale bars. |
| **Live Metadata Inspector** | Click any queued file to view dimensions, pixel calibration, objective, camera, date, and channel color swatches before converting. |
| **Safe Resume** | Writes to `.tmp` files atomically and skips existing outputs by default so interrupted batches resume cleanly. |

---

## Command-Line Interface (CLI)

For batch scripting or HPC/server workflows:

```bash
pip install -r requirements.txt
pip install -e . --no-deps
```

Examples:

```bash
# Inspect file dimensions, pixel size, and channels
nd2studio inspect sample.nd2

# Split a multipoint Nikon BigTIFF into per-point .nd2 files next to the source file
nd2studio convert sample.tif --to nd2

# Convert an .nd2 stack to Max-Projection OME-TIFFs split by point & channel
nd2studio convert sample.nd2 --to ome-tiff --z-proj max --split-channels

# Export merged pseudocolor PNGs with scale bars + individual channel PNGs
nd2studio convert sample.nd2 --to png --z-proj max --scale-bar --channel-pngs
```

Run `nd2studio-gui` to launch the desktop GUI from Python.

---

## Building from Source

### Run Tests Locally

```bash
pip install -r requirements.txt
pip install pytest nd2
pytest -v
```

### Package macOS `.dmg`

```bash
pip install pyinstaller
chmod +x packaging/build_macos_dmg.sh
./packaging/build_macos_dmg.sh 1.0.0
```

### Automated Releases via GitHub Actions

Pushing a version tag (e.g., `git tag v1.0.0 && git push origin v1.0.0`) automatically builds `macOS-arm64.dmg`, `Windows-x64-Setup.exe`, and `Windows-x64-Portable.zip` and attaches them to a new GitHub Release.

---

## Third-Party Licenses & Disclaimer

Built on top of permissive open-source libraries:

- [`Laboratory-Imaging/limnd2`](https://github.com/Laboratory-Imaging/limnd2) — MIT License (Copyright © 2024 Laboratory Imaging s.r.o.)
- [`cgohlke/tifffile`](https://github.com/cgohlke/tifffile) — BSD-3-Clause License
- [`NumPy`](https://numpy.org/) — BSD-3-Clause License
- [`Pillow`](https://python-pillow.org/) — MIT-CMU License
- [`PySide6`](https://doc.qt.io/qtforpython-6/) — LGPL-3.0

Licensed under the [MIT License](LICENSE).

> **Disclaimer**: *Nikon* and *NIS-Elements* are trademarks of Nikon Corporation and/or Laboratory Imaging s.r.o. ND2Studio is an independent open-source project and is not affiliated with or endorsed by Nikon Corporation.
