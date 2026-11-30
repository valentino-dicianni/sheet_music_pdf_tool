"""'Upload to Drive…' for any tab: ask for the year, show what would go where (nothing is changed yet), upload after
a yes. The tab provides `jobs`, `drive_btn`, `status` and `progress`."""

from datetime import date

from PySide6.QtWidgets import QInputDialog, QMessageBox


class DriveFlow:
    def __init__(self, tab):
        self.tab = tab

    def start(self, files, title: str | None = None) -> None:
        tab = self.tab
        year, ok = QInputDialog.getText(tab, "Upload to Drive", "Year folder (e.g. 2025):",
                                        text=str(date.today().year))
        if not ok or not year.strip():
            return
        tab.drive_btn.setEnabled(False)
        tab.status.setText("Signing in to Google Drive (a browser window may open)…")

        def work(_):
            from ..drive import Resolver, client, find_root, plan
            drv = client.Drive(client.credentials())
            res = Resolver(drv)
            return drv, res, plan(drv, files, year.strip(), find_root(drv), title, res=res)
        tab.jobs.run(work, self.planned, self.failed)

    def planned(self, result) -> None:
        from ..drive import execute, summary
        tab = self.tab
        drv, res, todo = result
        n = sum(e.state == "new" for e in todo.entries)
        box = QMessageBox(QMessageBox.Question if n else QMessageBox.Information, "Upload to Drive",
                          f"Upload {n} file{'s' if n != 1 else ''} to {todo.year}?" if n else "Nothing to upload",
                          parent=tab)
        box.setInformativeText("+ upload   = already on Drive   ! skipped")
        box.setDetailedText(summary(todo))
        if n:
            box.setStandardButtons(QMessageBox.Cancel | QMessageBox.Ok)
            box.button(QMessageBox.Ok).setText("Upload")
        if box.exec() != QMessageBox.Ok or not n:
            tab.drive_btn.setEnabled(True)
            tab.status.setText("Nothing uploaded." if n else "Everything is already on Drive.")
            return
        tab.progress.setRange(0, 0)
        tab.progress.setVisible(True)
        tab.status.setText("Uploading…")
        tab.jobs.run(lambda report: execute(
                         drv, todo, res=res,
                         progress=lambda i, total, e: report(f"Uploading {i}/{total}: {e.path.name}")),
                     self.done, self.failed, lambda msg: tab.status.setText(msg))

    def done(self, results) -> None:
        tab = self.tab
        tab.progress.setVisible(False)
        tab.drive_btn.setEnabled(True)
        sent = sum(o in ("uploaded", "replaced") for _, o in results)
        bad = [f"{e.path.name}: {o}" for e, o in results if o.startswith("FAILED")]
        tab.status.setText(f"Uploaded {sent} file{'s' if sent != 1 else ''} to Drive"
                           + (f", {len(bad)} failed" if bad else ""))
        if bad:
            QMessageBox.warning(tab, "Upload to Drive", "\n".join(bad))

    def failed(self, exc) -> None:
        from ..drive.client import describe_http_error
        tab = self.tab
        tab.progress.setVisible(False)
        tab.drive_btn.setEnabled(True)
        tab.status.setText(f"Drive: {describe_http_error(exc)}")
        QMessageBox.critical(tab, "Upload to Drive", describe_http_error(exc))
