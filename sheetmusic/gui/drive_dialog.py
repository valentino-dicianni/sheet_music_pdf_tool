"""The upload window: it shows every step of connecting to Google Drive, then the folder tree the files will end up
in (which can be rearranged by drag and drop; nothing changes on Drive until "Upload"), then the upload itself."""

from datetime import date
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QProgressBar, QStackedWidget, QVBoxLayout,
    QWidget,
)

from ..drive import (
    CLASH, EXISTS, NEW, SKIP, Resolver, client, execute, find_root, move, plan, refresh, survey, unread,
)
from ..names import clean_name
from .drive_tree import MIME, DriveTree
from .jobs import Jobs
from .theme import DANGER, OK, WARN, button, card

SIGN_IN, ROOT, READ = range(3)
STEPS = ["Sign in to Google", "Find the “Parti OFP” folder", "Read the instrument folders"]
HINT = ("Drag files or piece folders to change where they go. Double-click renames a file or a new folder; "
        "right-click for more. Nothing changes on Drive until you press Upload.")


class DriveDialog(QDialog):
    def __init__(self, parent: QWidget, files, title: str | None = None):
        super().__init__(parent)
        self.setWindowTitle("Upload to Google Drive")
        self.resize(900, 680)
        self.setAcceptDrops(True)                # so that dragged files stay visible all over the window
        self.files, self.piece = [Path(f) for f in files], title
        self.jobs = Jobs()                       # its own: Drive work does not touch pdfium, so it blocks no preview
        self.drive = self.res = self.plan = None
        self.outcome = "Nothing uploaded."       # what the tab shows once the window is closed
        self.state = "connecting"                # connecting / failed / ready / busy / uploading / done
        self.signin: client.SignIn | None = None
        self._url = ""
        self._step = SIGN_IN
        self._undo: list[list[tuple]] = []
        self._initial: list[tuple] = []
        self._closed = self._stop = False

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(QLabel("Upload to Google Drive", objectName="h1"))
        head.addStretch()
        self.account = QLabel(objectName="muted")
        head.addWidget(self.account)
        root.addLayout(head)
        row = QHBoxLayout()
        row.addWidget(QLabel("Year folder"))
        self.year = QLineEdit(str(date.today().year))
        self.year.setMaximumWidth(110)
        self.year.editingFinished.connect(self.year_changed)
        row.addWidget(self.year)
        row.addStretch()
        self.undo_btn = button("Undo", self.undo, flat=True, tip="Ctrl+Z")
        self.reset_btn = button("Reset changes", self.reset, flat=True)
        row.addWidget(self.undo_btn)
        row.addWidget(self.reset_btn)
        root.addLayout(row)

        self.pages = QStackedWidget()
        # page 0: connecting
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        c, cl = card()
        self.steps = []
        for _ in STEPS:
            label = QLabel(wordWrap=True)
            cl.addWidget(label)
            self.steps.append(label)
        self.connect_bar = QProgressBar(textVisible=False)
        cl.addWidget(self.connect_bar)
        self.detail = QLabel(wordWrap=True)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        cl.addWidget(self.detail)
        links = QHBoxLayout()
        self.open_btn = button("Open the sign-in page again", self.open_url)
        self.copy_btn = button("Copy link", self.copy_url)
        self.retry_btn = button("Try again", self.connect_drive, primary=True)
        self.relogin_btn = button("Sign in with another account", self.relogin)
        for b in (self.open_btn, self.copy_btn, self.retry_btn, self.relogin_btn):
            links.addWidget(b)
        links.addStretch()
        cl.addLayout(links)
        pl.addWidget(c)
        pl.addStretch()
        self.pages.addWidget(page)
        # page 1: the tree
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        self.tree = DriveTree()
        pl.addWidget(self.tree, 1)
        self.hint = QLabel(HINT, objectName="muted", wordWrap=True)
        pl.addWidget(self.hint)
        self.pages.addWidget(page)
        root.addWidget(self.pages, 1)

        self.progress = QProgressBar(textVisible=False)
        root.addWidget(self.progress)
        row = QHBoxLayout()
        self.status = QLabel(wordWrap=True)
        row.addWidget(self.status, 1)
        self.cancel_btn = button("Cancel", self.reject)
        row.addWidget(self.cancel_btn)
        self.upload_btn = button("Upload", self.upload, primary=True)
        row.addWidget(self.upload_btn)
        root.addLayout(row)
        for b in (self.open_btn, self.copy_btn, self.retry_btn, self.relogin_btn, self.cancel_btn, self.upload_btn,
                  self.undo_btn, self.reset_btn):
            b.setAutoDefault(False)             # Enter in the year field must not press a button

        self.tree.move_requested.connect(self.move_files)
        self.tree.rename_requested.connect(self.rename_file)
        self.tree.piece_rename_requested.connect(self.rename_piece)
        self.tree.new_piece_requested.connect(self.new_piece)
        self.tree.listing_requested.connect(self.read_piece)
        self.tree.drag_hint.connect(lambda text: self.hint.setText(text or HINT))
        QShortcut(QKeySequence.Undo, self, activated=self.undo)
        QApplication.instance().aboutToQuit.connect(self._abandon)     # a waiting sign-in would keep the app alive
        self.connect_drive()

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasFormat(MIME):
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:
        e.ignore()                                # only the tree takes a drop

    # ---- state
    def _set_state(self, state: str) -> None:
        self.state = state
        ready = state == "ready"
        self.tree.editable = ready
        self.year.setEnabled(ready or state in ("connecting", "failed"))
        self.year.setReadOnly(state == "connecting")
        self.progress.setVisible(state in ("busy", "uploading"))
        self.undo_btn.setVisible(self.pages.currentIndex() == 1 and state != "done")
        self.reset_btn.setVisible(self.undo_btn.isVisibleTo(self))
        self.undo_btn.setEnabled(ready and bool(self._undo))
        self.reset_btn.setEnabled(ready and bool(self._undo))
        self.retry_btn.setVisible(state == "failed")
        self.relogin_btn.setVisible(state == "failed" and client.TOKEN_PATH.is_file())
        self.open_btn.setVisible(state == "connecting" and bool(self._url))
        self.copy_btn.setVisible(state == "connecting" and bool(self._url))
        self.connect_bar.setVisible(state == "connecting")
        self.upload_btn.setVisible(state != "done")
        self.cancel_btn.setText("Close" if state == "done" else "Stop" if state == "uploading" else "Cancel")
        self.cancel_btn.setEnabled(True)
        n = sum(e.state == NEW for e in self.plan.entries) if self.plan else 0
        self.upload_btn.setText(f"Upload {n} file{'s' if n != 1 else ''}" if n else "Upload")
        self.upload_btn.setEnabled(ready and n > 0 and self.year.text().strip() == self.plan.year)

    def _show_step(self, current: int, failed: bool = False, done_text: dict | None = None) -> None:
        for i, label in enumerate(self.steps):
            if i < current:
                mark, color = "✓", OK
            elif i == current:
                mark, color = ("✕", DANGER) if failed else ("➜", "palette(text)")
            else:
                mark, color = "○", "palette(placeholder-text)"
            label.setText(f"{mark}   {STEPS[i]}")
            label.setStyleSheet(f"color: {color};" + (" font-weight: 600;" if i == current else ""))

    # ---- connecting
    def connect_drive(self) -> None:
        if self.jobs.busy:
            return
        year = self.year.text().strip() or str(date.today().year)
        self.year.setText(year)
        self._url, self._step = "", SIGN_IN
        self.pages.setCurrentIndex(0)
        self._show_step(SIGN_IN)
        self.detail.setText("Checking the saved sign-in…")
        self.detail.setStyleSheet("")
        self.status.setText("Connecting to Google Drive…")
        self.connect_bar.setRange(0, 0)
        self._set_state("connecting")
        signin = self.signin = client.SignIn(lambda url: None)

        def work(report):
            signin.on_url = lambda url: report(("url", url))
            creds = client.credentials(signin=signin)
            drv = client.Drive(creds)
            report(("step", ROOT, "Looking for it, also among the folders shared with you…"))
            who = drv.account() if hasattr(drv, "account") else ""
            report(("account", who))
            res = Resolver(drv)
            root = find_root(drv)
            report(("step", READ, f"Reading {root['name']}…"))
            survey(res, root, year, lambda i, n, name: report(("folder", i, n, name)))
            return drv, res, plan(drv, self.files, year, root, self.piece, res=res)

        def progress(msg):
            if self._closed:
                return
            if msg[0] == "url":
                self._url = msg[1]
                self.detail.setText("Approve the access in the browser window that just opened, then come back here.\n"
                                    "No window? Use the buttons below.")
                self.status.setText("Waiting for your approval in the browser…")
                self._set_state("connecting")
                self.open_url()
            elif msg[0] == "account":
                self.account.setText(f"Signed in as {msg[1]}" if msg[1] else "")
            elif msg[0] == "step":
                self._step, self._url = msg[1], ""
                self._show_step(self._step)
                self.detail.setText(msg[2])
                self.status.setText("Connected. Reading the folders…")
                self._set_state("connecting")
            else:
                _, i, n, name = msg
                self.connect_bar.setRange(0, n)
                self.connect_bar.setValue(i)
                self.detail.setText(f"Reading {name} ({i + 1} of {n})…")
        self.jobs.run(work, self.connected, self.connect_failed, progress)

    def connected(self, result) -> None:
        if self._closed:
            return
        self.drive, self.res, self.plan = result
        self._undo.clear()
        self._initial = self._snapshot()
        self.pages.setCurrentIndex(1)
        self._redraw()

    def connect_failed(self, exc) -> None:
        if self._closed:
            return
        message = client.describe_error(exc)
        self._show_step(self._step, failed=True)
        self.detail.setText(message)
        self.detail.setStyleSheet(f"color: {DANGER};")
        self.status.setText("Could not connect to Google Drive.")
        self.outcome = f"Drive: {message}"
        self._url = ""
        self._set_state("failed")

    def open_url(self) -> None:
        if self._url:
            QDesktopServices.openUrl(QUrl(self._url))

    def copy_url(self) -> None:
        QGuiApplication.clipboard().setText(self._url)
        self.status.setText("Sign-in link copied: open it in a browser on this computer.")

    def relogin(self) -> None:
        client.forget_login()
        self.account.clear()
        self.connect_drive()

    # ---- the tree and its changes
    def _redraw(self) -> None:
        self.tree.show_plan(self.res, self.plan)
        entries = self.plan.entries
        new = [e for e in entries if e.state == NEW]
        folders = {(e.folder, "") for e in new if e.new_year} | {(e.folder, e.title.lower()) for e in new if e.new_piece}
        counts = [f"{len(new)} to upload"]
        for n, text in ((len(folders), "new folders"), (sum(e.state == EXISTS for e in entries), "already on Drive"),
                        (sum(e.state == SKIP for e in entries), "not uploaded"),
                        (sum(e.state == CLASH for e in entries), "with a clashing name")):
            if n:
                counts.append(f"{n} {text}")
        self.status.setText(" · ".join(counts))
        self._set_state("ready")

    def _snapshot(self) -> list[tuple]:
        return [(e.folder, e.group, e.title, e.name, e.note) for e in self.plan.entries]

    def _restore(self, snapshot) -> None:
        for e, values in zip(self.plan.entries, snapshot):
            e.folder, e.group, e.title, e.name, e.note = values

    def _change(self, apply, moved=()) -> None:
        """Run a change of the plan, remembering how it was; Drive is read in the background where needed."""
        if self.state != "ready":
            return
        before = self._snapshot()
        apply()
        if self._snapshot() == before:
            self._redraw()
            return
        self._undo.append(before)
        self.tree.land(moved)

        def back():
            self.tree.land(())
            self._restore(self._undo.pop())
        self._settle(on_error=back)

    def _settle(self, on_error=None, first=None) -> None:
        """Recompute the plan and redraw; `first(res)` and the folders not read yet go through a background job."""
        if first is None and not unread(self.res, self.plan):
            refresh(self.res, self.plan)
            self._redraw()
            return
        self._set_state("busy")
        self.progress.setRange(0, 0)
        self.status.setText("Reading Drive…")

        def work(_):
            if first:
                first(self.res)
            refresh(self.res, self.plan)

        def failed(exc):
            if self._closed:
                return
            if on_error:
                on_error()
            self._redraw()
            self.status.setText(f"Drive: {client.describe_error(exc)}")
        self.jobs.run(work, lambda _: None if self._closed else self._redraw(), failed)

    def move_files(self, entries, folder, title) -> None:
        picked = [self.plan.entries[i] for i in entries]
        if folder and not title and any(not e.title for e in picked):
            title = self._ask("Piece folder for the files that have no title:", self.piece or "")
            if not title:
                return
        self._change(lambda: move(picked, folder, title), moved=entries)

    def new_piece(self, entries, folder) -> None:
        title = self._ask(f"New piece folder in {folder} / {self.plan.year}:", self.plan.entries[entries[0]].title)
        if title:
            self._change(lambda: move([self.plan.entries[i] for i in entries], folder, title), moved=entries)

    def _ask(self, question: str, text: str) -> str:
        answer, ok = QInputDialog.getText(self, "Piece folder", question, text=text)
        return clean_name(answer) if ok else ""

    def rename_file(self, entries, name: str) -> None:
        stem = clean_name(name[:-4] if name.lower().endswith(".pdf") else name)

        def apply():
            if stem:
                self.plan.entries[entries[0]].name = f"{stem}.pdf"
        self._change(apply)

    def rename_piece(self, entries, title: str) -> None:
        title = clean_name(title)

        def apply():
            for i in entries:
                self.plan.entries[i].title = title or self.plan.entries[i].title
        self._change(apply)

    def read_piece(self, folder_id: str) -> None:
        """An existing piece folder was opened: show what is in it."""
        if self.state == "ready" and self.res.listed(folder_id) is None:
            self._settle(first=lambda res: res.files(folder_id))

    def year_changed(self) -> None:
        if self.state != "ready":
            return
        year, old = self.year.text().strip(), self.plan.year
        if not year:
            self.year.setText(old)
        elif year != old:
            self.plan.year = year

            def back():
                self.plan.year = old
                self.year.setText(old)
            self._settle(on_error=back, first=lambda res: survey(res, self.plan.root, year))
            return
        self._set_state("ready")

    def undo(self) -> None:
        if self.state == "ready" and self._undo:
            self._restore(self._undo.pop())
            self._settle()

    def reset(self) -> None:
        if self.state == "ready" and self._undo:
            self._undo.clear()
            self._restore(self._initial)
            self._settle()

    # ---- upload
    def upload(self) -> None:
        if self.state != "ready" or self.year.text().strip() != self.plan.year:
            return
        self._stop = False
        self._set_state("uploading")
        self.hint.setText("Uploading: keep this window open.")
        total = sum(e.state == NEW for e in self.plan.entries)
        self.progress.setRange(0, total)
        self.progress.setValue(0)
        number = {id(e): i for i, e in enumerate(self.plan.entries)}
        done = 0

        def work(report):
            return execute(self.drive, self.plan, res=self.res, stop=lambda: self._stop,
                           progress=lambda i, n, e: report(("start", number[id(e)], i, n, e.name)),
                           finished=lambda e, outcome: report(("end", number[id(e)], outcome)))

        def progress(msg):
            nonlocal done
            if msg[0] == "start":
                _, index, i, n, name = msg
                self.tree.set_status(index, "uploading…")
                self.status.setText(f"Uploading {i} of {n}: {name}")
            else:
                _, index, outcome = msg
                done += 1
                self.progress.setValue(done)
                bad = outcome.startswith("FAILED")
                self.tree.set_status(index, outcome if bad else f"✓ {outcome}", DANGER if bad else OK)
        self.jobs.run(work, self.uploaded, self.upload_failed, progress)

    def uploaded(self, results) -> None:
        sent = sum(o in ("uploaded", "replaced") for _, o in results)
        failed = sum(o.startswith("FAILED") for _, o in results)
        stopped = sum(o == "skipped: stopped" for _, o in results)
        self.outcome = (f"Uploaded {sent} file{'s' if sent != 1 else ''} to Drive"
                        + (f", {failed} failed (hover over them to see why)" if failed else "")
                        + (f", {stopped} not started" if stopped else ""))
        self.status.setText(self.outcome)
        self.status.setStyleSheet(f"color: {DANGER if failed else WARN if stopped else OK}; font-weight: 600;")
        self.hint.setText("Done.")
        self._set_state("done")

    def upload_failed(self, exc) -> None:
        self.outcome = f"Drive: {client.describe_error(exc)}"
        self.status.setText(self.outcome)
        self.status.setStyleSheet(f"color: {DANGER};")
        self._set_state("done")

    # ---- closing
    def _abandon(self) -> None:
        self._closed = self._stop = True
        if self.signin:
            self.signin.cancel()

    def reject(self) -> None:
        if self.state == "uploading":              # finish the file in flight, then show what happened
            self._stop = True
            self.cancel_btn.setEnabled(False)
            self.status.setText("Stopping after the current file…")
            return
        self._abandon()
        super().reject()
