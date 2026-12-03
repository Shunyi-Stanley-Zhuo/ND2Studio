"""Modern PySide6 drag-and-drop desktop GUI for ND2Studio."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .converter import convert_file, inspect_file
from .models import ConvertOptions, ConvertResult, MicroscopyMeta, TargetFormat, ZProjection

SUPPORTED_EXTS = {".nd2", ".tif", ".tiff"}


def _asset_path(name: str) -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "assets" / name
        if candidate.is_file():
            return candidate
    return Path(__file__).resolve().parents[2] / "assets" / name


def _format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{size:.2f} {unit}" if unit in ("GB", "TB") else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


def _open_folder(folder: Path) -> None:
    if not folder.exists():
        return
    if sys.platform == "win32":
        os.startfile(str(folder))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


def _collect_paths(raw_paths: list[str]) -> list[Path]:
    collected: list[Path] = []
    for p_str in raw_paths:
        p = Path(p_str)
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS and not p.name.startswith("._"):
            collected.append(p.resolve())
        elif p.is_dir():
            for child in sorted(p.rglob("*")):
                if (
                    child.is_file()
                    and child.suffix.lower() in SUPPORTED_EXTS
                    and not child.name.startswith("._")
                ):
                    collected.append(child.resolve())
    return list(dict.fromkeys(collected))


class InspectWorker(QObject):
    inspected = Signal(str, object, str)
    finished = Signal()

    def __init__(self, keys: list[str]) -> None:
        super().__init__()
        self.keys = keys

    def run(self) -> None:
        for key in self.keys:
            try:
                meta = inspect_file(key)
                self.inspected.emit(key, meta, "")
            except Exception as exc:
                self.inspected.emit(key, None, str(exc))
        self.finished.emit()


class ConvertWorker(QObject):
    file_status = Signal(str, str)
    progress = Signal(int, int, str)
    log_msg = Signal(str)
    file_done = Signal(str, object)
    all_done = Signal(bool, bool)

    def __init__(
        self,
        keys: list[str],
        options: ConvertOptions,
        cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self.keys = keys
        self.options = options
        self.cancel_event = cancel_event

    def run(self) -> None:
        total_files = len(self.keys)
        cancelled = False
        had_error = False

        for idx, key in enumerate(self.keys):
            if self.cancel_event.is_set():
                cancelled = True
                break

            path = Path(key)
            self.file_status.emit(key, "Converting...")
            self.log_msg.emit(f"=== [{idx + 1}/{total_files}] {path.name} ===")

            def on_prog(done: int, total: int, detail: str, file_idx: int = idx) -> None:
                pct_file = int(round((done / total) * 100)) if total > 0 else 0
                pct_total = int(
                    round(((file_idx + (done / total if total > 0 else 1.0)) / total_files) * 100)
                )
                self.progress.emit(pct_file, pct_total, f"[{file_idx + 1}/{total_files}] {detail}")

            try:
                res = convert_file(
                    path,
                    self.options,
                    progress_cb=on_prog,
                    log_cb=self.log_msg.emit,
                    cancel_event=self.cancel_event,
                )
                self.file_done.emit(key, res)
            except InterruptedError:
                cancelled = True
                self.file_status.emit(key, "Stopped")
                break
            except Exception as exc:
                had_error = True
                self.file_status.emit(key, "Error")
                self.log_msg.emit(f"[Error] {path.name}: {exc}")

        self.all_done.emit(cancelled, had_error)


class MainWindow(QMainWindow):
    def __init__(self, initial_files: list[str] | None = None) -> None:
        super().__init__()
        self.setWindowTitle("ND2Studio — Nikon Confocal Converter")
        self.resize(1120, 740)
        self.setMinimumSize(880, 560)
        self.setAcceptDrops(True)

        icon_png = _asset_path("icon.png")
        if icon_png.is_file():
            self.setWindowIcon(QIcon(str(icon_png)))

        self.items: dict[str, dict] = {}
        self.last_output_dir: Path | None = None
        self.cancel_event = threading.Event()
        self.is_running = False
        self._active_threads: list[QThread] = []

        self._build_ui()
        self._apply_theme()
        self._on_format_changed()

        if initial_files:
            paths = _collect_paths(initial_files)
            if paths:
                self.add_paths(paths)

    def _apply_theme(self) -> None:
        self.setStyleSheet(
            """
            QGroupBox {
                font-weight: 600;
                border: 1px solid #d0d7de;
                border-radius: 6px;
                margin-top: 10px;
                padding-top: 10px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 4px;
            }
            QPushButton#primaryBtn {
                background-color: #0f766e;
                color: white;
                font-weight: 600;
                border-radius: 5px;
                padding: 6px 16px;
            }
            QPushButton#primaryBtn:hover {
                background-color: #115e59;
            }
            QPushButton#primaryBtn:disabled {
                background-color: #94a3b8;
            }
            """
        )

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(8)

        # Top Toolbar
        toolbar = QHBoxLayout()
        self.btn_add_files = QPushButton("Add Files...")
        self.btn_add_files.clicked.connect(self._on_add_files)
        self.btn_add_dir = QPushButton("Add Folder...")
        self.btn_add_dir.clicked.connect(self._on_add_folder)
        self.btn_remove = QPushButton("Remove")
        self.btn_remove.clicked.connect(self._on_remove_selected)
        self.btn_clear = QPushButton("Clear")
        self.btn_clear.clicked.connect(self._on_clear_all)

        hint_lbl = QLabel("Tip: Drag & drop .nd2 / .tif / .ome.tif files or folders anywhere")
        hint_lbl.setStyleSheet("color: #64748b;")

        toolbar.addWidget(self.btn_add_files)
        toolbar.addWidget(self.btn_add_dir)
        toolbar.addWidget(self.btn_remove)
        toolbar.addWidget(self.btn_clear)
        toolbar.addStretch(1)
        toolbar.addWidget(hint_lbl)
        root_layout.addLayout(toolbar)

        # Main Splitter (Left workspace + Right Metadata Inspector)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        root_layout.addWidget(splitter, stretch=1)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 6, 0)
        left_layout.setSpacing(8)

        # Queue Table
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["File Name", "Format", "Size", "Dimensions", "Status"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        left_layout.addWidget(self.table, stretch=2)

        # Conversion Settings
        opt_box = QGroupBox("Conversion Settings")
        opt_layout = QVBoxLayout(opt_box)
        opt_layout.setSpacing(6)

        row_top = QHBoxLayout()
        row_top.addWidget(QLabel("Target Format:"))
        self.combo_format = QComboBox()
        self.combo_format.addItem("Nikon ND2 (.nd2)", TargetFormat.ND2)
        self.combo_format.addItem("OME-TIFF (.ome.tif)", TargetFormat.OME_TIFF)
        self.combo_format.addItem("Preview PNG (.png)", TargetFormat.PREVIEW_PNG)
        self.combo_format.currentIndexChanged.connect(self._on_format_changed)
        row_top.addWidget(self.combo_format)

        row_top.addSpacing(16)
        row_top.addWidget(QLabel("Z-Projection:"))
        self.combo_zproj = QComboBox()
        self.combo_zproj.addItem("Keep Z-Stack", ZProjection.NONE)
        self.combo_zproj.addItem("Max Intensity (MIP)", ZProjection.MAX)
        self.combo_zproj.addItem("Mean Intensity", ZProjection.MEAN)
        row_top.addWidget(self.combo_zproj)
        row_top.addStretch(1)
        opt_layout.addLayout(row_top)

        row_chk = QHBoxLayout()
        self.chk_split_points = QCheckBox("Split XY multipoints")
        self.chk_split_points.setChecked(True)
        self.chk_split_channels = QCheckBox("Split channels")
        self.chk_scale_bar = QCheckBox("Draw scale bar")
        self.chk_scale_bar.setChecked(True)
        self.chk_overwrite = QCheckBox("Overwrite existing")
        row_chk.addWidget(self.chk_split_points)
        row_chk.addWidget(self.chk_split_channels)
        row_chk.addWidget(self.chk_scale_bar)
        row_chk.addWidget(self.chk_overwrite)
        row_chk.addStretch(1)
        opt_layout.addLayout(row_chk)

        row_out = QHBoxLayout()
        self.chk_same_dir = QCheckBox("Save output next to source file")
        self.chk_same_dir.setChecked(True)
        self.chk_same_dir.toggled.connect(self._on_same_dir_toggled)
        self.edit_outdir = QLineEdit()
        self.edit_outdir.setPlaceholderText("Custom output folder...")
        self.edit_outdir.setEnabled(False)
        self.btn_browse_out = QPushButton("Browse...")
        self.btn_browse_out.setEnabled(False)
        self.btn_browse_out.clicked.connect(self._on_browse_outdir)
        row_out.addWidget(self.chk_same_dir)
        row_out.addWidget(self.edit_outdir, stretch=1)
        row_out.addWidget(self.btn_browse_out)
        opt_layout.addLayout(row_out)

        left_layout.addWidget(opt_box)

        # Progress & Log
        prog_box = QGroupBox("Progress")
        prog_layout = QVBoxLayout(prog_box)
        self.lbl_status = QLabel("Ready. Add files to inspect metadata or start converting.")
        prog_layout.addWidget(self.lbl_status)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel("Current:"))
        self.prog_file = QProgressBar()
        r1.addWidget(self.prog_file)
        prog_layout.addLayout(r1)

        r2 = QHBoxLayout()
        r2.addWidget(QLabel("Overall:"))
        self.prog_total = QProgressBar()
        r2.addWidget(self.prog_total)
        prog_layout.addLayout(r2)
        left_layout.addWidget(prog_box)

        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumBlockCount(1000)
        self.log_edit.setPlaceholderText("Conversion logs will appear here...")
        left_layout.addWidget(self.log_edit, stretch=1)

        splitter.addWidget(left_widget)

        # Right pane: Live Metadata Inspector
        insp_box = QGroupBox("Metadata Inspector")
        insp_box.setMinimumWidth(280)
        insp_layout = QVBoxLayout(insp_box)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self.lbl_insp_format = QLabel("-")
        self.lbl_insp_dims = QLabel("-")
        self.lbl_insp_px = QLabel("-")
        self.lbl_insp_zstep = QLabel("-")
        self.lbl_insp_obj = QLabel("-")
        self.lbl_insp_cam = QLabel("-")
        self.lbl_insp_date = QLabel("-")
        for lbl in (
            self.lbl_insp_format,
            self.lbl_insp_dims,
            self.lbl_insp_px,
            self.lbl_insp_zstep,
            self.lbl_insp_obj,
            self.lbl_insp_cam,
            self.lbl_insp_date,
        ):
            lbl.setWordWrap(True)

        form.addRow("Format:", self.lbl_insp_format)
        form.addRow("Dimensions:", self.lbl_insp_dims)
        form.addRow("Pixel Size:", self.lbl_insp_px)
        form.addRow("Z Step:", self.lbl_insp_zstep)
        form.addRow("Objective:", self.lbl_insp_obj)
        form.addRow("Camera:", self.lbl_insp_cam)
        form.addRow("Date:", self.lbl_insp_date)
        insp_layout.addLayout(form)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        insp_layout.addWidget(sep)

        insp_layout.addWidget(QLabel("Channels:"))
        self.list_channels = QListWidget()
        insp_layout.addWidget(self.list_channels, stretch=1)

        splitter.addWidget(insp_box)
        splitter.setSizes([800, 300])

        # Bottom Action Bar (always pinned outside splitter)
        bottom = QHBoxLayout()
        self.btn_start = QPushButton("Start Conversion")
        self.btn_start.setObjectName("primaryBtn")
        self.btn_start.clicked.connect(self._on_start)

        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._on_stop)

        self.btn_open_out = QPushButton("Open Output Folder")
        self.btn_open_out.setEnabled(False)
        self.btn_open_out.clicked.connect(self._on_open_output)

        bottom.addWidget(self.btn_start)
        bottom.addWidget(self.btn_stop)
        bottom.addStretch(1)
        bottom.addWidget(self.btn_open_out)
        root_layout.addLayout(bottom)

    # Drag & Drop
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        paths = _collect_paths(urls)
        if paths:
            self.add_paths(paths)

    def _on_add_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select Microscopy Files",
            "",
            "Nikon ND2 / TIFF (*.nd2 *.tif *.tiff);;All Files (*)",
        )
        if files:
            self.add_paths(_collect_paths(files))

    def _on_add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Folder")
        if folder:
            self.add_paths(_collect_paths([folder]))

    def add_paths(self, paths: list[Path]) -> None:
        new_keys: list[str] = []
        for p in paths:
            key = str(p)
            if key in self.items:
                continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            name_item = QTableWidgetItem(p.name)
            name_item.setData(Qt.ItemDataRole.UserRole, key)
            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, QTableWidgetItem("..."))
            self.table.setItem(row, 2, QTableWidgetItem(_format_size(p.stat().st_size)))
            self.table.setItem(row, 3, QTableWidgetItem("Inspecting..."))
            self.table.setItem(row, 4, QTableWidgetItem("Queued"))

            self.items[key] = {"path": p, "meta": None, "output_dir": p.parent}
            new_keys.append(key)

        if new_keys:
            if self.table.currentRow() < 0:
                self.table.selectRow(0)
            thread = QThread()
            worker = InspectWorker(new_keys)
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.inspected.connect(self._on_file_inspected)
            worker.finished.connect(thread.quit)
            worker.finished.connect(worker.deleteLater)
            thread.finished.connect(thread.deleteLater)
            thread.finished.connect(lambda t=thread: self._cleanup_thread(t))
            self._active_threads.append(thread)
            thread._worker = worker  # keep strong reference while running
            thread.start()

    def _cleanup_thread(self, thread: QThread) -> None:
        if thread in self._active_threads:
            self._active_threads.remove(thread)

    def _find_row(self, key: str) -> int:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == key:
                return row
        return -1

    def _on_file_inspected(self, key: str, meta: MicroscopyMeta | None, err: str) -> None:
        row = self._find_row(key)
        if row < 0 or key not in self.items:
            return
        if meta is not None:
            self.items[key]["meta"] = meta
            self.table.item(row, 1).setText(meta.source_format.value)
            self.table.item(row, 3).setText(meta.summary_text)
            self.table.item(row, 4).setText("Ready")
            if self.table.currentRow() == row:
                self.populate_inspector(meta)
        else:
            self.table.item(row, 1).setText("Error")
            self.table.item(row, 3).setText(err)
            self.table.item(row, 4).setText("Invalid")

    def _on_selection_changed(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            self.populate_inspector(None)
            return
        item = self.table.item(row, 0)
        key = item.data(Qt.ItemDataRole.UserRole) if item else None
        meta = self.items.get(key, {}).get("meta") if key else None
        self.populate_inspector(meta)

    def populate_inspector(self, meta: MicroscopyMeta | None) -> None:
        self.list_channels.clear()
        if meta is None:
            for lbl in (
                self.lbl_insp_format,
                self.lbl_insp_dims,
                self.lbl_insp_px,
                self.lbl_insp_zstep,
                self.lbl_insp_obj,
                self.lbl_insp_cam,
                self.lbl_insp_date,
            ):
                lbl.setText("-")
            return

        self.lbl_insp_format.setText(meta.source_format.value)
        self.lbl_insp_dims.setText(meta.summary_text)
        self.lbl_insp_px.setText(f"{meta.px_cal_um:.4f} µm/px" if meta.px_cal_um > 0 else "N/A")
        self.lbl_insp_zstep.setText(f"{meta.z_step_um:g} µm" if meta.z_step_um else "N/A")
        self.lbl_insp_obj.setText(meta.objective or "N/A")
        self.lbl_insp_cam.setText(meta.camera or "N/A")
        self.lbl_insp_date.setText(meta.acq_date or "N/A")

        for ch in meta.channels:
            pix = QPixmap(14, 14)
            pix.fill(QColor(*ch.rgb))
            wl = ""
            if ch.ex_nm or ch.em_nm:
                ex_s = f"{ch.ex_nm:g}" if ch.ex_nm else "?"
                em_s = f"{ch.em_nm:g}" if ch.em_nm else "?"
                wl = f" ({ex_s}/{em_s} nm)"
            l_item = QListWidgetItem(QIcon(pix), f"{ch.name}{wl}")
            self.list_channels.addItem(l_item)

    def _on_format_changed(self) -> None:
        fmt: TargetFormat = self.combo_format.currentData()
        self.chk_split_channels.setEnabled(fmt in (TargetFormat.OME_TIFF, TargetFormat.PREVIEW_PNG))
        self.chk_scale_bar.setEnabled(fmt == TargetFormat.PREVIEW_PNG)

    def _on_same_dir_toggled(self, checked: bool) -> None:
        self.edit_outdir.setEnabled(not checked)
        self.btn_browse_out.setEnabled(not checked)

    def _on_browse_outdir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Output Folder")
        if folder:
            self.edit_outdir.setText(folder)

    def _on_remove_selected(self) -> None:
        if self.is_running:
            return
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()}, reverse=True)
        for r in rows:
            key = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
            self.table.removeRow(r)
            self.items.pop(key, None)

    def _on_clear_all(self) -> None:
        if self.is_running:
            return
        self.table.setRowCount(0)
        self.items.clear()
        self.populate_inspector(None)

    def _set_running_ui(self, running: bool) -> None:
        self.is_running = running
        idle = not running
        for w in (
            self.btn_add_files,
            self.btn_add_dir,
            self.btn_remove,
            self.btn_clear,
            self.combo_format,
            self.combo_zproj,
            self.chk_split_points,
            self.chk_split_channels,
            self.chk_scale_bar,
            self.chk_overwrite,
            self.chk_same_dir,
            self.btn_start,
        ):
            w.setEnabled(idle)
        self.btn_stop.setEnabled(running)

    def _on_start(self) -> None:
        keys = [
            self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
            for r in range(self.table.rowCount())
        ]
        if not keys:
            QMessageBox.information(self, "ND2Studio", "Please add at least one .nd2 or .tif file.")
            return

        outdir_override = None
        if not self.chk_same_dir.isChecked():
            txt = self.edit_outdir.text().strip()
            if not txt:
                QMessageBox.warning(self, "ND2Studio", "Please choose an output folder.")
                return
            outdir_override = Path(txt)

        opts = ConvertOptions(
            target_format=self.combo_format.currentData(),
            split_points=self.chk_split_points.isChecked(),
            split_channels=self.chk_split_channels.isChecked(),
            z_projection=self.combo_zproj.currentData(),
            include_scale_bar=self.chk_scale_bar.isChecked(),
            save_individual_channels=self.chk_split_channels.isChecked(),
            overwrite=self.chk_overwrite.isChecked(),
            outdir_override=outdir_override,
        )

        self.cancel_event.clear()
        self.prog_file.setValue(0)
        self.prog_total.setValue(0)
        self._set_running_ui(True)

        thread = QThread()
        worker = ConvertWorker(keys, opts, self.cancel_event)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.file_status.connect(self._on_file_status)
        worker.progress.connect(self._on_progress)
        worker.log_msg.connect(self.log_edit.appendPlainText)
        worker.file_done.connect(self._on_file_done)
        worker.all_done.connect(self._on_all_done)
        worker.all_done.connect(thread.quit)
        worker.all_done.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(lambda t=thread: self._cleanup_thread(t))
        self._active_threads.append(thread)
        thread._worker = worker
        thread.start()

    def _on_stop(self) -> None:
        if self.is_running:
            self.cancel_event.set()
            self.lbl_status.setText("Stopping after current frame finishes...")
            self.log_edit.appendPlainText("[Info] Stop requested...")

    def _on_file_status(self, key: str, status: str) -> None:
        row = self._find_row(key)
        if row >= 0:
            self.table.item(row, 4).setText(status)

    def _on_progress(self, pct_file: int, pct_total: int, msg: str) -> None:
        self.prog_file.setValue(pct_file)
        self.prog_total.setValue(pct_total)
        self.lbl_status.setText(msg)

    def _on_file_done(self, key: str, res: ConvertResult) -> None:
        self.items[key]["output_dir"] = res.output_dir
        self.last_output_dir = res.output_dir
        self.btn_open_out.setEnabled(True)
        row = self._find_row(key)
        if row >= 0:
            self.table.item(row, 4).setText(
                f"Done ({len(res.output_files)} written, {len(res.skipped_files)} skipped)"
            )
        self.log_edit.appendPlainText(
            f"Output folder: {res.output_dir} ({res.elapsed_sec:.1f}s)"
        )

    def _on_all_done(self, cancelled: bool, had_error: bool) -> None:
        self._set_running_ui(False)
        if cancelled:
            self.lbl_status.setText("Conversion stopped.")
        elif had_error:
            self.lbl_status.setText("Finished with errors (see log).")
        else:
            self.prog_file.setValue(100)
            self.prog_total.setValue(100)
            self.lbl_status.setText("All conversions completed!")

    def _on_open_output(self) -> None:
        if self.last_output_dir and self.last_output_dir.exists():
            _open_folder(self.last_output_dir)
            return
        row = self.table.currentRow()
        if row >= 0:
            key = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            out = self.items.get(key, {}).get("output_dir")
            if out:
                _open_folder(out)

    def closeEvent(self, event) -> None:
        self.cancel_event.set()
        for thread in list(self._active_threads):
            try:
                thread.quit()
                thread.wait(3000)
            except RuntimeError:
                pass
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("ND2Studio")
    win = MainWindow(initial_files=sys.argv[1:])
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
