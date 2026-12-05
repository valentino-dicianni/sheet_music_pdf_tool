"""'Upload to Drive…' for any tab: opens the upload window (connect, preview the folder tree, upload) and reports
back. The tab provides `drive_btn` and `status`."""

from .drive_dialog import DriveDialog


class DriveFlow:
    def __init__(self, tab):
        self.tab = tab
        self.dialog: DriveDialog | None = None

    def start(self, files, title: str | None = None) -> None:
        self.tab.drive_btn.setEnabled(False)
        self.tab.status.setText("Google Drive upload is open…")
        self.dialog = DriveDialog(self.tab, files, title)
        self.dialog.finished.connect(self.closed)
        self.dialog.open()                          # not exec(): the caller may be the end of a background job

    def closed(self, *_) -> None:
        self.tab.drive_btn.setEnabled(True)
        self.tab.status.setText(self.dialog.outcome)
