"""The folder tree of an upload plan, as it will look on Drive:

    Parti OFP / <instrument> / <year> / <piece> / <file>      below the files that will not be uploaded

Files (or whole piece folders) are dragged to where they should go; double-click renames a file or a new piece
folder. The tree only asks for changes (signals): the dialog changes the plan and calls `show_plan` again.

Dragging is animated like the page map: the files follow the cursor as cards, their rows fade, a marching outline
glides to the folder they would land in, and after the move their new rows light up green."""

import json

from PySide6.QtCore import QMimeData, QPoint, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QDrag, QFont, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QMenu, QStyle, QTreeWidget, QTreeWidgetItem

from ..drive import CLASH, EXISTS, LEFT_OUT, NEW, SKIP, instrument_folders
from .ghost import FileGhost
from .theme import ACCENT, DANGER, OK, WARN

MIME = "application/x-sheetmusic-drive-files"
NODE = Qt.UserRole


class DriveTree(QTreeWidget):
    move_requested = Signal(object, object, object)      # entry numbers, folder (None: do not upload), title or None
    rename_requested = Signal(object, str)               # entry numbers of a file / a new piece folder, new name
    piece_rename_requested = Signal(object, str)
    new_piece_requested = Signal(object, str)            # entry numbers, folder
    listing_requested = Signal(str)                      # id of an existing piece folder that was opened
    drag_hint = Signal(str)                              # what a drop would do right now ("" when not dragging)

    def __init__(self):
        super().__init__()
        self.setColumnCount(2)
        self.setHeaderLabels(["Folder / file", "What happens"])
        self.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.header().setStretchLastSection(False)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditKeyPressed)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDropIndicatorShown(False)                  # the target folder is tinted instead
        self.setAutoExpandDelay(500)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.itemDoubleClicked.connect(self._double_clicked)
        self.itemChanged.connect(self._changed)
        self.itemExpanded.connect(self._expanded)
        self.itemCollapsed.connect(lambda it: self._open.__setitem__(self._data(it)["key"], False))
        self.editable = True
        self._open: dict[str, bool] = {}                   # key -> expanded, as the user left it
        self._folders: list[str] = []
        self._items: dict[int, QTreeWidgetItem] = {}       # entry number -> its row
        self._dragged: list[int] = []
        self._filling = False
        self._press = QPoint()
        self._ghost: FileGhost | None = None
        self._lifted: set[int] = set()                     # entry numbers in the air: their rows are faded
        self._aimed: QTreeWidgetItem | None = None         # the row a drop would go into
        self._outline = QRectF()                           # where the outline is on its way there
        self._glow = self._dash = self._flash = 0.0
        self._landing: set[int] = set()                    # entry numbers to light up at the next rebuild
        self._landed: list[QTreeWidgetItem] = []
        self._frame = QTimer(self, interval=16)
        self._frame.timeout.connect(self._step)

    # ---- building
    def show_plan(self, res, plan) -> None:
        """Rebuild from the plan and what has been read from Drive (never asks Drive itself)."""
        landing, self._landing = self._landing, set()
        selected = set(self.selected_entries()) - landing    # the selection color would hide their flash
        scroll = self.verticalScrollBar().value()
        self._filling, self._aimed, self._landed, self._flash = True, None, [], 0.0
        self.setAnimated(False)                             # a rebuild must not replay every folder opening
        self.clear()
        self._items = {}
        left = [(i, e) for i, e in enumerate(plan.entries) if not e.folder or not e.title]
        out = self._node(self.invisibleRootItem(), "out", "Not uploaded", key="out", default_open=True,
                         status=_count(len(left)) if left else "drop files here to leave them out",
                         color=WARN if left else None, muted=not left, drag=bool(left))   # always there, to drop onto
        for i, e in left:
            self._file(out, i, e, out_key="out")
        root = self._node(self.invisibleRootItem(), "root", plan.root["name"], key="root", default_open=True)
        folders = instrument_folders(res, plan.root)
        self._folders = [f["name"] for f in folders]
        for folder in folders:
            self._instrument(root, res, plan, folder)
        self._filling = False
        for i in selected:
            if i in self._items:
                self._items[i].setSelected(True)
        self.verticalScrollBar().setValue(scroll)
        self.setAnimated(True)
        self._light_up([self._items[i] for i in sorted(landing) if i in self._items])

    def _instrument(self, root, res, plan, folder) -> None:
        name = folder["name"]
        mine = [(i, e) for i, e in enumerate(plan.entries) if e.folder == name and e.title]
        new = sum(e.state == NEW for _, e in mine)
        top = self._node(root, "instrument", name, key=name, folder=name, default_open=bool(mine),
                         status=f"{new} to upload" if new else "", color=OK if new else None, muted=not mine)
        year_folder = res.child(folder["id"], plan.year)
        if not (year_folder or mine):
            return
        year = self._node(top, "year", plan.year, key=f"{name}/year", folder=name, default_open=True,
                          status="" if year_folder else "new folder", color=None if year_folder else ACCENT)
        pieces: dict[str, tuple[str, dict | None, list]] = {}
        for f in res.folders(year_folder["id"]) if year_folder else []:
            pieces[f["name"].strip().lower()] = (f["name"], f, [])
        for i, e in mine:
            pieces.setdefault(e.title.strip().lower(), (e.title, None, []))[2].append((i, e))
        for low, (title, existing, files) in sorted(pieces.items()):
            key = f"{name}/{low}"
            node = self._node(year, "piece", title, key=key, folder=name, title=title, default_open=bool(files),
                              status="" if existing else "new folder", color=None if existing else ACCENT,
                              muted=not files, drag=bool(files), edit=not existing,
                              listing=existing["id"] if existing else "")
            there = res.listed(existing["id"]) if existing else []
            replaced = {e.name for _, e in files if e.state == EXISTS}
            for f in there or []:
                if f["name"] not in replaced:
                    self._node(node, "existing", f["name"], key=f"{key}/{f['name']}", folder=name, title=title,
                               status="on Drive", muted=True, icon=QStyle.SP_FileIcon)
            for i, e in files:
                self._file(node, i, e, out_key=key)
            if existing and there is None:
                node.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)

    def _file(self, parent, i, e, out_key: str) -> None:
        skipped = e.note if e.note == LEFT_OUT else "no folder for it: drag it onto one to upload it"
        status, color = {NEW: ("will upload", OK), EXISTS: ("already on Drive: left alone", None),
                         SKIP: (skipped, WARN), CLASH: (e.note, DANGER)}[e.state]
        it = self._node(parent, "file", e.name, key=f"{out_key}/#{i}", folder=e.folder, title=e.title, status=status,
                        color=color, muted=e.state == EXISTS, icon=QStyle.SP_FileIcon, drag=True, edit=True, index=i)
        it.setToolTip(0, str(e.path))
        it.setToolTip(1, status)
        self._items[i] = it

    def _node(self, parent, kind, text, key, folder=None, title=None, status="", color=None, muted=False,
              default_open=False, drag=False, edit=False, icon=QStyle.SP_DirIcon, index=-1, listing=""):
        it = QTreeWidgetItem(parent, [text, status])
        it.setData(0, NODE, {"kind": kind, "key": key, "folder": folder, "title": title, "text": text,
                             "index": index, "listing": listing, "edit": edit})
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if drag:
            flags |= Qt.ItemIsDragEnabled
        if edit:
            flags |= Qt.ItemIsEditable
        it.setFlags(flags | Qt.ItemIsDropEnabled)
        it.setIcon(0, self.style().standardIcon(icon))
        if muted:
            it.setForeground(0, QBrush(self.palette().color(QPalette.PlaceholderText)))
        it.setForeground(1, QBrush(QColor(color) if color else self.palette().color(QPalette.PlaceholderText)))
        if kind in ("root", "out"):
            bold = QFont(self.font())
            bold.setBold(True)
            it.setFont(0, bold)
        it.setExpanded(self._open.get(key, default_open))
        return it

    def set_status(self, index: int, text: str, color: str | None = None) -> None:
        """The outcome of one file while uploading."""
        it = self._items.get(index)
        if it:
            self._filling = True
            it.setText(1, text)
            it.setToolTip(1, text)
            it.setForeground(1, QBrush(QColor(color or ACCENT)))
            self._filling = False
            self.scrollToItem(it)

    # ---- reading the tree
    @staticmethod
    def _data(item) -> dict:
        return item.data(0, NODE)

    def entries_under(self, item) -> list[int]:
        """The files of the plan a row stands for: itself, or those inside a piece folder / "Not uploaded"."""
        d = self._data(item)
        if d["kind"] == "file":
            return [d["index"]]
        if d["kind"] in ("piece", "out"):
            return [n for k in range(item.childCount()) for n in self.entries_under(item.child(k))]
        return []

    def selected_entries(self) -> list[int]:
        return list(dict.fromkeys(n for it in self.selectedItems() for n in self.entries_under(it)))

    def target_of(self, item):
        """(row to tint, folder, title) of a drop on `item`; None where nothing can be dropped."""
        if item is None:
            return None
        d = self._data(item)
        if d["kind"] in ("file", "existing"):
            return self.target_of(item.parent())
        if d["kind"] == "root":
            return None
        return item, d["folder"], d["title"]

    # ---- drag and drop
    def mousePressEvent(self, e) -> None:
        self._press = e.position().toPoint()
        super().mousePressEvent(e)

    def startDrag(self, _actions) -> None:
        entries = self.selected_entries() if self.editable else []
        if not entries:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME, json.dumps(entries).encode())
        drag.setMimeData(mime)
        blank = QPixmap(1, 1)                     # the ghost is the drag image
        blank.fill(Qt.transparent)
        drag.setPixmap(blank)
        self.lift(entries, self.viewport().mapTo(self.window(), self._press))
        try:
            drag.exec(Qt.MoveAction)              # not the base class: it would delete the dragged rows itself
        finally:
            self._end_drag()

    def lift(self, entries: list[int], at: QPoint) -> None:
        """Pick files up: their cards appear at `at` (window coordinates) and their rows fade."""
        self._dragged, self._lifted = entries, set(entries)
        self._ghost = FileGhost(self.window(), [self._items[i].text(0) for i in entries], at)
        self.viewport().update()

    def dragEnterEvent(self, e) -> None:
        if self.editable and e.source() is self and e.mimeData().hasFormat(MIME):
            self.setState(QAbstractItemView.DraggingState)
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e) -> None:
        super().dragMoveEvent(e)                  # scrolls at the edges and opens folders under the cursor
        target = self.target_of(self.itemAt(e.position().toPoint()))
        if not (self.editable and e.source() is self and target):
            self._aim(None)
            self.drag_hint.emit("Drop on a folder, or on “Not uploaded” to leave files out.")
            e.ignore()
            return
        item, folder, title = target
        self._aim(item)
        what = _count(len(self._dragged))
        where = "not uploaded" if folder is None else " / ".join(filter(None, [folder, title]))
        self.drag_hint.emit(f"Move {what} → {where}")
        e.acceptProposedAction()

    def dragLeaveEvent(self, e) -> None:
        self._aim(None)
        super().dragLeaveEvent(e)

    def dropEvent(self, e) -> None:
        target = self.target_of(self.itemAt(e.position().toPoint()))
        self.stopAutoScroll()
        self.setState(QAbstractItemView.NoState)
        self._end_drag()
        if not (self.editable and e.source() is self and target and e.mimeData().hasFormat(MIME)):
            e.ignore()
            return
        e.acceptProposedAction()
        entries = json.loads(bytes(e.mimeData().data(MIME).data()))
        _, folder, title = target
        # later, not now: the rebuild would delete the rows while the drag that started on one is still running
        QTimer.singleShot(0, lambda: self.move_requested.emit(entries, folder, title))

    def _end_drag(self) -> None:
        if self._ghost:
            self._ghost.finish()
            self._ghost = None
        self._lifted = set()
        self._aim(None)
        self.viewport().update()
        self.drag_hint.emit("")

    # ---- animation
    def land(self, entries) -> None:
        """These files are being moved: at the next rebuild open the way to them and light them up."""
        self._landing = set(entries)

    def _light_up(self, items: list) -> None:
        if not items:
            return
        self.setAnimated(False)                             # their rows must be in place to be scrolled to
        for it in items:
            parent = it.parent()
            while parent:
                self._open[self._data(parent)["key"]] = True
                parent.setExpanded(True)
                parent = parent.parent()
        self.scrollToItem(items[0])
        self.setAnimated(True)
        self._landed, self._flash = items, 1.0
        self._frame.start()

    def _aim(self, item) -> None:
        if item is self._aimed:
            return
        if item is not None and self._glow < 0.05:
            self._outline = self._row_rect(item)             # nothing on screen to glide from
        self._aimed = item
        self._frame.start()

    def _row_rect(self, item) -> QRectF:
        r = self.visualItemRect(item)
        left = r.left() + 1
        return QRectF(left, r.top() + 1, self.viewport().width() - left - 3, r.height() - 2)

    def _step(self) -> None:
        want = 1.0 if self._aimed is not None else 0.0
        self._glow += (want - self._glow) * 0.25
        if self._aimed is not None:
            goal, now = self._row_rect(self._aimed), self._outline
            self._outline = QRectF(now.topLeft() + (goal.topLeft() - now.topLeft()) * 0.35,
                                   now.size() + (goal.size() - now.size()) * 0.35)
            self._dash = (self._dash + 0.2) % 5.5
        elif self._glow < 0.02:
            self._glow = 0.0
        self._flash = max(0.0, self._flash - 0.013)         # a bit over a second
        if not self._flash:
            self._landed = []
        if self._aimed is None and not self._glow and not self._flash:
            self._frame.stop()
        self.viewport().update()

    def drawRow(self, painter, option, index) -> None:
        item = self.itemFromIndex(index) if self._lifted else None
        entries = self.entries_under(item) if item else []
        painter.save()
        if entries and self._lifted.issuperset(entries):
            painter.setOpacity(0.35)
        super().drawRow(painter, option, index)
        painter.restore()

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if not (self._glow or self._flash):
            return
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing)
        if self._flash:
            for it in self._landed:
                self._box(p, self._row_rect(it), QColor(OK), self._flash)
        if self._glow:
            self._box(p, self._outline, QColor(ACCENT), self._glow, self._dash)

    @staticmethod
    def _box(p: QPainter, rect: QRectF, color: QColor, strength: float, dash: float | None = None) -> None:
        fill, line = QColor(color), QColor(color)
        fill.setAlphaF(0.18 * strength)
        line.setAlphaF(strength)
        pen = QPen(line, 2)
        if dash is not None:
            pen.setDashPattern([3.0, 2.5])
            pen.setDashOffset(-dash)
        p.setPen(pen)
        p.setBrush(fill)
        p.drawRoundedRect(rect, 6, 6)

    # ---- other edits
    def _double_clicked(self, item, column: int) -> None:
        if self.editable and column == 0 and self._data(item)["edit"]:
            self.editItem(item, 0)

    def edit(self, index, trigger, event) -> bool:
        if index.column() != 0 or not self.editable:
            return False
        return super().edit(index, trigger, event)

    def _changed(self, item, column: int) -> None:
        if self._filling or column != 0:
            return
        d, text = self._data(item), item.text(0).strip()
        if text == d["text"]:
            return
        entries = self.entries_under(item)
        signal = self.rename_requested if d["kind"] == "file" else self.piece_rename_requested
        QTimer.singleShot(0, lambda: signal.emit(entries, text))

    def _expanded(self, item) -> None:
        d = self._data(item)
        self._open[d["key"]] = True
        if d["listing"] and not self._filling and item.childIndicatorPolicy() == QTreeWidgetItem.ShowIndicator:
            listing = d["listing"]
            QTimer.singleShot(0, lambda: self.listing_requested.emit(listing))

    def _menu(self, pos) -> None:
        menu = self.build_menu(self.itemAt(pos))
        if menu:
            menu.exec(self.viewport().mapToGlobal(pos))

    def build_menu(self, item) -> QMenu | None:
        """Right click: the same moves without dragging."""
        if not self.editable or item is None:
            return None
        entries = self.selected_entries() if item.isSelected() else self.entries_under(item)
        if not entries:
            return None
        menu = QMenu(self)
        move = menu.addMenu(f"Move {_count(len(entries))} to")
        for folder in self._folders:
            sub = move.addAction(folder)
            sub.triggered.connect(lambda _=False, f=folder: self.move_requested.emit(entries, f, None))
        new = menu.addMenu("Move to a new piece folder in")
        for folder in self._folders:
            sub = new.addAction(folder)
            sub.triggered.connect(lambda _=False, f=folder: self.new_piece_requested.emit(entries, f))
        menu.addAction("Do not upload").triggered.connect(lambda: self.move_requested.emit(entries, None, None))
        if self._data(item)["edit"]:
            menu.addAction("Rename (F2)").triggered.connect(lambda: self.editItem(item, 0))
        return menu


def _count(n: int) -> str:
    return f"{n} file{'s' if n != 1 else ''}"
