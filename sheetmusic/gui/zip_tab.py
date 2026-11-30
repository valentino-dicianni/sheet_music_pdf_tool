"""The ZIP → Drive tab: a ZIP of parts that are already split (one PDF per part) is unpacked, landscape pages are
halved where needed, title and instrument names are read from the PDFs, and after a check the parts go to Drive."""

import atexit
import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressBar,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..drive.groups import classify
from ..parts import Item, export_items, extract_pdfs, output_stem, prepare
from .drive_flow import DriveFlow
from .jobs import Jobs
from .theme import DANGER, WARN, button, card, open_folder

FILE, PART, SAVED, FOLDER, PAGES, NOTE = range(6)


class ZipTab(QWidget):
    def __init__(self, jobs: Jobs):
        super().__init__()
        self.jobs = jobs
        self.drive = DriveFlow(self)
        self.items: list[Item] = []
        self._files: list[Path] = []          # the PDFs of the last export; cleared by every edit
        self._tmp: Path | None = None
        self._loading = False
        atexit.register(self._cleanup)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(12)

        c, cl = card()
        cl.addWidget(QLabel("ZIP of split parts → Drive", objectName="h1"))
        cl.addWidget(QLabel("For parts that are already one PDF each: landscape (A3) pages are split in two, the piece "
                            "title and every instrument name are read from the PDFs (check them below), then the parts "
                            "go to Drive. Drop a ZIP anywhere in the window.", objectName="muted", wordWrap=True))
        row = QHBoxLayout()
        self.input = QLineEdit(placeholderText="ZIP file with one PDF per part…")
        row.addWidget(self.input, 1)
        row.addWidget(button("Browse…", self.pick_file))
        self.analyze_btn = button("Analyze", self.analyze, primary=True)
        row.addWidget(self.analyze_btn)
        cl.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("General title"))
        self.title = QLineEdit(placeholderText="detected from the PDFs: every part is saved as “Title - Instrument”")
        self.title.textEdited.connect(self._edited)
        self.title.textChanged.connect(self._retitle)
        row.addWidget(self.title, 1)
        self.split = QCheckBox("Split landscape pages", checked=True)
        self.split.setToolTip("PDFs with landscape pages (A3 = two A4 side by side) are halved; applies on Analyze")
        row.addWidget(self.split)
        cl.addLayout(row)
        self.progress = QProgressBar(textVisible=False)
        self.progress.setVisible(False)
        cl.addWidget(self.progress)
        root.addWidget(c)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["File", "Instrument", "Saved as", "Drive folder", "Pages", "Note"])
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionResizeMode(FILE, QHeaderView.Stretch)
        hh.setSectionResizeMode(PART, QHeaderView.Stretch)
        hh.setSectionResizeMode(SAVED, QHeaderView.Stretch)
        hh.setSectionResizeMode(FOLDER, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(PAGES, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(NOTE, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.table.setShowGrid(False)
        self.table.itemChanged.connect(self._item_changed)
        root.addWidget(self.table, 1)
        root.addWidget(QLabel("Edit the general title above or double-click an instrument name to correct it: “Saved as” and the Drive "
                              "folder follow. Parts without a folder (the score, …) are exported but not uploaded.", objectName="muted"))

        c, cl = card()
        row = QHBoxLayout()
        row.addWidget(QLabel("Output folder"))
        self.output = QLineEdit(placeholderText="<zip name>_parts next to the ZIP")
        self.output.textEdited.connect(self._edited)
        row.addWidget(self.output, 1)
        row.addWidget(button("Browse…", self.pick_out))
        self.export_btn = button("Export PDFs", self.export)
        self.export_btn.setEnabled(False)
        row.addWidget(self.export_btn)
        self.drive_btn = button("Upload to Drive…", self.upload_to_drive, primary=True)
        self.drive_btn.setEnabled(False)
        row.addWidget(self.drive_btn)
        cl.addLayout(row)
        self.status = QLabel("Choose a ZIP and press Analyze.", objectName="muted")
        cl.addWidget(self.status)
        root.addWidget(c)

    # ---- files
    def set_input(self, path: str) -> None:
        self.input.setText(path)
        self.output.setText(str(Path(path).with_name(Path(path).stem + "_parts")))

    def pick_file(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose ZIP", self.input.text(), "ZIP files (*.zip)")
        if f:
            self.set_input(f)

    def pick_out(self):
        d = QFileDialog.getExistingDirectory(self, "Output folder", self.output.text())
        if d:
            self.output.setText(d)
            self._edited()

    def _cleanup(self) -> None:
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None

    # ---- analyze
    def analyze(self):
        src = Path(self.input.text().strip())
        if not src.is_file():
            QMessageBox.warning(self, "ZIP → Drive", "Choose an existing ZIP file first.")
            return
        if not self.output.text().strip():
            self.output.setText(str(src.with_name(src.stem + "_parts")))
        self._cleanup()
        self._tmp = Path(tempfile.mkdtemp(prefix="sheetmusic-zip-"))
        tmp, split = self._tmp, self.split.isChecked()
        self.items, self._files = [], []
        self._fill()
        for b in (self.analyze_btn, self.export_btn, self.drive_btn):
            b.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self.status.setText("Unpacking…")

        def work(report):
            pdfs = extract_pdfs(src, tmp / "pdfs")
            return prepare(pdfs, tmp / "work", split,
                           lambda i, n, name: report((i, n, name)))
        self.jobs.run(work, self.analyzed, self.failed, self.on_progress)

    def on_progress(self, msg):
        i, n, name = msg
        self.progress.setRange(0, n)
        self.progress.setValue(i)
        if name:
            self.status.setText(f"Reading {i + 1}/{n}: {name}")

    def analyzed(self, result):
        title, self.items = result
        self.title.setText(title)
        self.progress.setVisible(False)
        self.analyze_btn.setEnabled(True)
        self._fill()
        ok = [i for i in self.items if i.ok]
        self.export_btn.setEnabled(bool(ok))
        self.drive_btn.setEnabled(bool(ok))
        halved = sum(i.halved for i in self.items)
        self.status.setText(f"{len(ok)} parts" + (f", {halved} with landscape pages split" if halved else "")
                            + ("" if title else " — no title found, please type it") + ".")

    def failed(self, exc):
        self.progress.setVisible(False)
        self.analyze_btn.setEnabled(True)
        self.export_btn.setEnabled(any(i.ok for i in self.items))
        self.drive_btn.setEnabled(any(i.ok for i in self.items))
        self.status.setText(f"Error: {exc}")
        QMessageBox.critical(self, "ZIP → Drive", str(exc))

    # ---- table
    def _fill(self) -> None:
        self._loading = True
        self.table.setRowCount(len(self.items))
        for r, it in enumerate(self.items):
            pages = f"{it.pages}" + (" (split)" if it.halved else "") if it.ok else ""
            cells = {FILE: it.src.name, PART: it.part, PAGES: pages, NOTE: it.error or it.note}
            for col, text in cells.items():
                cell = QTableWidgetItem(text)
                if col != PART:
                    cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(r, col, cell)
            if not it.ok:
                self.table.item(r, NOTE).setForeground(QBrush(QColor(DANGER)))
            self._show_folder(r)
            self._show_saved(r)
        self._loading = False

    def _show_saved(self, row: int) -> None:
        """The file name this row will get: '<General title> - <Instrument>.pdf'."""
        it = self.items[row]
        title = self.title.text().strip() or Path(self.input.text().strip()).stem
        cell = QTableWidgetItem(output_stem(title, it.part, it.src.stem) + ".pdf" if it.ok else "")
        cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(row, SAVED, cell)

    def _retitle(self, *_) -> None:
        self._loading = True
        for r in range(len(self.items)):
            self._show_saved(r)
        self._loading = False

    def _show_folder(self, row: int) -> None:
        it = self.items[row]
        group = classify(it.part) if it.ok else None
        cell = QTableWidgetItem(group or ("—" if it.ok else ""))
        cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
        if it.ok and not group:
            cell.setForeground(QBrush(QColor(WARN)))
            cell.setToolTip("No Drive folder for this part: it is exported but not uploaded")
        self.table.setItem(row, FOLDER, cell)

    def _item_changed(self, cell: QTableWidgetItem) -> None:
        if self._loading or cell.column() != PART:
            return
        self.items[cell.row()].part = cell.text().strip()
        self._loading = True
        self._show_folder(cell.row())
        self._show_saved(cell.row())
        self._loading = False
        self._edited()

    def _edited(self, *_) -> None:
        self._files = []                       # whatever was exported no longer matches

    # ---- export / upload
    def _export(self, then=None) -> None:
        if not any(i.ok for i in self.items):
            return
        items, title = list(self.items), self.title.text().strip()
        src = Path(self.input.text().strip())
        out = Path(self.output.text().strip() or src.with_name(src.stem + "_parts"))
        title = title or src.stem
        self.export_btn.setEnabled(False)
        self.drive_btn.setEnabled(False)
        self.status.setText("Writing PDFs…")
        self.jobs.run(lambda _: export_items(items, title, out), lambda files: self.exported(files, then), self.failed)

    def export(self):
        self._export()

    def exported(self, files, then=None):
        self._files = list(files)
        self.export_btn.setEnabled(True)
        self.drive_btn.setEnabled(True)
        if then:
            then(files)
            return
        self.status.setText(f"Wrote {len(files)} PDFs to {files[0].parent if files else ''}")
        if files:
            open_folder(files[0].parent)

    def upload_to_drive(self):
        """Export first when the files on disk are stale, then the usual preview and upload."""
        title = self.title.text().strip() or Path(self.input.text().strip()).stem
        if self._files:
            self.drive.start(list(self._files), title)
        else:
            self._export(then=lambda files: self.drive.start(list(files), title))
