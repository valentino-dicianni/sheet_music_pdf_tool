"""Google Drive access: the OAuth login and the few calls the upload needs.

`Drive` is deliberately small (list folders, create a folder, list files, upload a file) so that
the upload logic in `upload.py` can be tested against an in-memory fake."""

import json
import os
from pathlib import Path

FOLDER = "application/vnd.google-apps.folder"
# Full Drive scope: the folders already exist (they were not created by this app), and the narrower
# drive.file scope can only see files this app made itself.
SCOPES = ["https://www.googleapis.com/auth/drive"]
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "sheetmusic"
TOKEN_PATH = CONFIG_DIR / "drive_token.json"
SECRET_NAME = "client_secret.json"


class DriveUnavailable(RuntimeError):
    """The Google libraries or the OAuth client file are missing."""


def find_client_secret(explicit: str | Path | None = None) -> Path:
    """The OAuth client file: the given path, $GOOGLE_CLIENT_SECRET, ~/.config/sheetmusic/client_secret.json,
    or a client_secret*.json in the project's assets/ folder."""
    candidates = [explicit, os.environ.get("GOOGLE_CLIENT_SECRET"), CONFIG_DIR / SECRET_NAME]
    for c in candidates:
        if c and Path(c).is_file():
            return Path(c)
    assets = Path(__file__).resolve().parents[2] / "assets"
    found = sorted(assets.glob("client_secret*.json")) if assets.is_dir() else []
    if found:
        return found[0]
    raise DriveUnavailable(
        f"Google OAuth client file not found. Save it as {CONFIG_DIR / SECRET_NAME}, point GOOGLE_CLIENT_SECRET "
        "at it, or pass --client-secret.")


def credentials(client_secret: str | Path | None = None):
    """Saved credentials (refreshed if expired); the first time this opens the browser for consent
    and saves the token (readable by the owner only) next to the config."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise DriveUnavailable('Google libraries missing: pip install -e ".[drive]"') from exc
    creds = None
    if TOKEN_PATH.is_file():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save(creds)
            return creds
        except Exception:      # revoked / expired for good: log in again
            pass
    flow = InstalledAppFlow.from_client_secrets_file(str(find_client_secret(client_secret)), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent")
    _save(creds)
    return creds


def _save(creds) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(TOKEN_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(creds.to_json())


def _q(text: str) -> str:
    """A string literal inside a Drive query."""
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


class Drive:
    """Folders are dicts {'id', 'name'}; files likewise."""

    def __init__(self, creds):
        from googleapiclient.discovery import build
        self.svc = build("drive", "v3", credentials=creds, cache_discovery=False)

    def _list(self, query: str) -> list[dict]:
        out, token = [], None
        while True:
            r = self.svc.files().list(q=query + " and trashed=false", fields="nextPageToken, files(id, name)",
                                      pageSize=200, pageToken=token, supportsAllDrives=True,
                                      includeItemsFromAllDrives=True, corpora="allDrives").execute()
            out += r["files"]
            token = r.get("nextPageToken")
            if not token:
                return sorted(out, key=lambda f: f["name"])

    def root_folders(self, name: str) -> list[dict]:
        """Folders called `name` anywhere in the user's Drive (also shared with them)."""
        return self._list(f"name={_q(name)} and mimeType={_q(FOLDER)}")

    def folders(self, parent_id: str) -> list[dict]:
        return self._list(f"{_q(parent_id)} in parents and mimeType={_q(FOLDER)}")

    def files(self, parent_id: str) -> list[dict]:
        return self._list(f"{_q(parent_id)} in parents and mimeType!={_q(FOLDER)}")

    def create_folder(self, parent_id: str, name: str) -> dict:
        return self.svc.files().create(body={"name": name, "mimeType": FOLDER, "parents": [parent_id]},
                                       fields="id, name", supportsAllDrives=True).execute()

    def upload(self, parent_id: str, path: Path, replace_id: str | None = None) -> dict:
        from googleapiclient.http import MediaFileUpload
        media = MediaFileUpload(str(path), mimetype="application/pdf", resumable=True)
        if replace_id:
            return self.svc.files().update(fileId=replace_id, media_body=media, fields="id, name",
                                           supportsAllDrives=True).execute()
        return self.svc.files().create(body={"name": path.name, "parents": [parent_id]}, media_body=media,
                                       fields="id, name", supportsAllDrives=True).execute()


def describe_http_error(exc: Exception) -> str:
    """The message Google sent, for the user (HttpError carries JSON bytes)."""
    content = getattr(exc, "content", None)
    if content:
        try:
            return json.loads(content)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            pass
    return str(exc)
