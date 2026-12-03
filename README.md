<div align="center">

<img src="assets/icon.png" alt="ND2Studio icon" width="96" />

# ND2Studio

**Free, fast, zero-code desktop studio for Nikon Confocal microscopy (`ND2` ↔ `OME-TIFF` / `BigTIFF` / `PNG`).**

[![CI](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/actions/workflows/ci.yml/badge.svg)](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/actions/workflows/ci.yml)
[![Release](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/actions/workflows/release.yml/badge.svg)](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/Shunyi-Stanley-Zhuo/ND2Studio/total?color=0f766e)](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-teal.svg)](LICENSE)

<br />

[![Download for macOS](https://img.shields.io/badge/Download_for_macOS-Apple_Silicon_(.dmg)-111827?style=for-the-badge&logo=apple&logoColor=white)](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/releases/download/v1.0.0/ND2Studio-1.0.0-macOS-arm64.dmg)
[![Download for Windows](https://img.shields.io/badge/Download_for_Windows-64--bit_Setup.exe-0f766e?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/releases/download/v1.0.0/ND2Studio-1.0.0-Windows-x64-Setup.exe)
[![Windows Portable ZIP](https://img.shields.io/badge/Windows_Portable-ZIP_(No_Install)-2563eb?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/releases/download/v1.0.0/ND2Studio-1.0.0-Windows-x64-Portable.zip)

</div>

---

Designed for wet-lab biologists and imaging cores: drag and drop massive 10–30+ GB Nikon `.nd2` or exported Nikon BigTIFF files to convert formats bidirectionally, split multipoint acquisitions, compute Z-projections (`MIP` / `Mean`), inspect microscope metadata, and export publication-ready pseudocolor PNG previews with calibrated scale bars—using streaming I/O so your laptop never runs out of RAM.

---

## Direct Download (v1.0.0 — No Coding Required)

| Platform | Direct Download | Size | How to Install |
|---|---|---|---|
| **macOS (Apple Silicon)** | [**ND2Studio-1.0.0-macOS-arm64.dmg**](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/releases/download/v1.0.0/ND2Studio-1.0.0-macOS-arm64.dmg) | 47.6 MB | Open `.dmg` and drag **ND2Studio.app** to **Applications** |
| **Windows (64-bit Installer)** | [**ND2Studio-1.0.0-Windows-x64-Setup.exe**](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/releases/download/v1.0.0/ND2Studio-1.0.0-Windows-x64-Setup.exe) | 43.1 MB | Double-click to install (adds Desktop, Start Menu & Right-click **Send to** shortcuts; no admin rights needed) |
| **Windows (Portable ZIP)** | [**ND2Studio-1.0.0-Windows-x64-Portable.zip**](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/releases/download/v1.0.0/ND2Studio-1.0.0-Windows-x64-Portable.zip) | 63.8 MB | Unzip anywhere and double-click `ND2Studio.exe` |

> **First-Launch Tip (Unsigned Open-Source App)**
> - **macOS**: If macOS says *"ND2Studio is damaged / cannot be verified"*, run `xattr -cr /Applications/ND2Studio.app` in Terminal (or Right-click → Open).
> - **Windows**: If Windows SmartScreen pops up, click **More info** → **Run anyway**.

All versions and checksums are also listed on [**GitHub Releases**](https://github.com/Shunyi-Stanley-Zhuo/ND2Studio/releases).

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
