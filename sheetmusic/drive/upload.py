"""Put split parts on Drive:  <root>/<N.Instrument>/<year>/<Piece>/<Piece - Part>.pdf

    plan(...)     read-only: which file goes to which folder, what has to be created, what is skipped
    move(...)     change by hand where files of a plan go, then refresh(...) it
    execute(...)  create the missing year / piece folders and upload

Both talk to anything with the methods of `client.Drive`, so the tests use an in-memory fake."""

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..names import clean_name
from .groups import classify, folder_key

ROOT_NAME = "Parti OFP"

NEW, EXISTS, SKIP, CLASH = "new", "exists", "skip", "clash"
LEFT_OUT = "left out by you"


class DriveLayoutError(RuntimeError):
    """The Drive does not look like we expect (no / several 'Parti OFP' folders, ...)."""


@dataclass
class Entry:
    path: Path
    title: str
    part: str
    group: str | None = None       # 'Clarinetto'
    folder: str | None = None      # the Drive folder it goes to: '4.Clarinetto'
    state: str = NEW               # NEW (will upload) / EXISTS (already there, left alone) / SKIP / CLASH
    note: str = ""
    new_year: bool = False         # the year folder has to be created in its instrument folder
    new_piece: bool = False        # ... and the piece folder in the year folder
    name: str = ""                 # the file name on Drive (default: that of `path`)

    def __post_init__(self):
        self.name = self.name or self.path.name

    @property
    def target(self) -> str:
        return f"{self.folder}/{self.title}" if self.folder else "-"


@dataclass
class Plan:
    year: str
    root: dict
    entries: list[Entry]


def split_name(path: Path) -> tuple[str, str]:
    """'Evita - Bb Clarinet 1.pdf' -> ('Evita', 'Bb Clarinet 1'): the split on the last ' - '
    (titles may contain one, instrument names do not)."""
    title, sep, part = path.stem.rpartition(" - ")
    return (title.strip(), part.strip()) if sep else ("", path.stem.strip())


def pdfs_in(inputs: list[Path]) -> list[Path]:
    """The PDFs named by the arguments: files as given, directories scanned (not recursively), sorted."""
    out: list[Path] = []
    for p in inputs:
        out += sorted(f for f in p.iterdir() if f.suffix.lower() == ".pdf" and f.is_file()) if p.is_dir() else [p]
    return out


class Resolver:
    """Finds and creates folders by name (case-insensitive), listing each parent only once."""

    def __init__(self, drive):
        self.drive, self._kids, self._files = drive, {}, {}

    def folders(self, parent_id: str) -> list[dict]:
        if parent_id not in self._kids:
            self._kids[parent_id] = list(self.drive.folders(parent_id))
        return self._kids[parent_id]

    def files(self, parent_id: str) -> list[dict]:
        if parent_id not in self._files:
            self._files[parent_id] = list(self.drive.files(parent_id))
        return self._files[parent_id]

    def listed(self, parent_id: str) -> list[dict] | None:
        """The files of a folder if they have been read already, without asking Drive."""
        return self._files.get(parent_id)

    def child(self, parent_id: str, name: str) -> dict | None:
        return next((f for f in self.folders(parent_id) if f["name"].strip().lower() == name.strip().lower()), None)

    def ensure(self, parent_id: str, name: str) -> dict:
        found = self.child(parent_id, name)
        if found:
            return found
        made = self.drive.create_folder(parent_id, name)
        self.folders(parent_id).append(made)
        return made


def find_root(drive, name: str = ROOT_NAME, root_id: str | None = None) -> dict:
    if root_id:
        return {"id": root_id, "name": name}
    found = drive.root_folders(name)
    if not found:
        raise DriveLayoutError(f"no folder called {name!r} in your Drive (shared folders count too; "
                               "use --root-id to point at it directly)")
    if len(found) > 1:
        raise DriveLayoutError(f"{len(found)} folders are called {name!r}; pick one with --root-id "
                               f"({', '.join(f['id'] for f in found)})")
    return found[0]


def _natural(f: dict) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", f["name"])]


def instrument_folders(res: Resolver, root: dict) -> list[dict]:
    """The folders of the root in the order of their numbers (2.Oboe before 10.Tuba)."""
    return sorted(res.folders(root["id"]), key=_natural)


def survey(res: Resolver, root: dict, year: str, progress: Callable[[int, int, str], None] | None = None) -> None:
    """Read the year folder of every instrument folder and the piece folders in it, so that they can be shown."""
    folders = instrument_folders(res, root)
    for i, folder in enumerate(folders):
        if progress:
            progress(i, len(folders), folder["name"])
        year_folder = res.child(folder["id"], year)
        if year_folder:
            res.folders(year_folder["id"])


def _destination(res: Resolver, p: "Plan", e: Entry) -> tuple[dict | None, dict | None]:
    """The (year folder, piece folder) a placed entry goes to, None where it has to be created."""
    folder = res.child(p.root["id"], e.folder)
    year_folder = res.child(folder["id"], p.year) if folder else None
    return year_folder, res.child(year_folder["id"], e.title) if year_folder else None


def unread(res: Resolver, p: "Plan") -> list[str]:
    """Ids of the existing piece folders that files of the plan go to and whose content has not been read yet:
    `refresh` will ask Drive for them."""
    pieces = (_destination(res, p, e)[1] for e in p.entries if e.folder and e.title)
    return list(dict.fromkeys(f["id"] for f in pieces if f and res.listed(f["id"]) is None))


def refresh(res: Resolver, p: "Plan") -> None:
    """Work out the state of every entry from where it goes (folder, year, title, name). Changes nothing on Drive."""
    taken = set()
    for e in p.entries:
        e.new_year = e.new_piece = False
        if not (e.folder and e.title):
            e.state = SKIP
            continue
        year_folder, piece = _destination(res, p, e)
        e.new_year, e.new_piece = year_folder is None, piece is None
        key = (e.folder.lower(), e.title.lower(), e.name.lower())
        if key in taken:
            e.state, e.note = CLASH, "another file here has the same name: rename one"
        elif piece and any(f["name"] == e.name for f in res.files(piece["id"])):
            e.state, e.note = EXISTS, "already there"
        else:
            e.state, e.note = NEW, ""
        taken.add(key)


def move(entries: list[Entry], folder: str | None, title: str | None = None) -> None:
    """Send files to an instrument folder (and, with `title`, to that piece folder); folder None: do not upload.
    Call `refresh` afterwards."""
    for e in entries:
        e.folder = folder
        e.group = re.sub(r"^[\s\d.\-_)]+", "", folder).strip() if folder else None
        e.title = title or e.title
        e.note = "" if folder else LEFT_OUT
        if folder and not e.title:
            e.note = "no piece folder: drop it on one"


def plan(drive, files: list[Path], year: str, root: dict, title: str | None = None,
         assign: dict[str, str] | None = None, res: Resolver | None = None) -> Plan:
    """What uploading `files` for `year` would do. Reads Drive, changes nothing.

    title:  use this piece name for every file instead of the one in the file names
    assign: {'double bass': 'Tuba'} for parts whose name fits no group by itself"""
    res = res or Resolver(drive)
    assign = {k.strip().lower(): v for k, v in (assign or {}).items()}
    by_group = {}
    for f in res.folders(root["id"]):
        by_group.setdefault(folder_key(f["name"]), f)

    entries = []
    for path in files:
        t, part = split_name(path)
        e = Entry(path, clean_name(title) if title else clean_name(t), part)
        entries.append(e)
        if not e.title:
            e.note = 'no title: name the file "<Title> - <Part>.pdf" or pass --title'
            continue
        e.group = assign.get(part.lower()) or classify(part)
        if e.group is None:
            e.note = f"no instrument folder for {part!r} (use --assign \"{part}=<folder>\")"
            continue
        folder = by_group.get(folder_key(e.group))
        if folder is None:
            e.note = f"no folder for {e.group!r} in {root['name']} (found: {', '.join(sorted(by_group)) or 'none'})"
            continue
        e.folder = folder["name"]
    p = Plan(year.strip(), root, entries)
    refresh(res, p)
    return p


def execute(drive, p: Plan, overwrite: bool = False, progress: Callable[[int, int, Entry], None] | None = None,
            res: Resolver | None = None, finished: Callable[[Entry, str], None] | None = None,
            stop: Callable[[], bool] | None = None) -> list[tuple[Entry, str]]:
    """Create the folders and upload. A file that fails does not stop the others.
    With `overwrite`, a file that is already there is replaced instead of left alone.
    `finished` is told the outcome of each file as it is done; once `stop()` is true no further file is started.
    Returns (entry, outcome) for every entry: 'uploaded', 'replaced', 'left alone', 'skipped: ...', 'FAILED: ...'."""
    res = res or Resolver(drive)
    todo = [e for e in p.entries if e.state == NEW or (overwrite and e.state == EXISTS)]
    results: list[tuple[Entry, str]] = []
    done = 0
    for e in p.entries:
        if e not in todo:
            results.append((e, "left alone" if e.state == EXISTS else f"skipped: {e.note}"))
            continue
        if stop and stop():
            results.append((e, "skipped: stopped"))
            continue
        done += 1
        if progress:
            progress(done, len(todo), e)
        try:
            folder = res.child(p.root["id"], e.folder)
            piece = res.ensure(res.ensure(folder["id"], p.year)["id"], e.title)
            old = next((f for f in res.files(piece["id"]) if f["name"] == e.name), None)
            if old and not overwrite:
                outcome = "left alone"
            else:
                made = drive.upload(piece["id"], e.path, replace_id=old["id"] if old else None, name=e.name)
                if not old:
                    res.files(piece["id"]).append(made)
                outcome = "replaced" if old else "uploaded"
        except Exception as exc:   # one bad file must not stop the rest
            outcome = f"FAILED: {getattr(exc, 'reason', None) or exc}"
        results.append((e, outcome))
        if finished:
            finished(e, outcome)
    return results


def summary(p: Plan) -> str:
    """The plan for people: one line per file, then the folders that will be created."""
    lines = [f"{p.root['name']} / <instrument> / {p.year} / <piece>"]
    for e in p.entries:
        mark = {NEW: "+", EXISTS: "=", SKIP: "!", CLASH: "!"}[e.state]
        where = e.target if e.state in (NEW, EXISTS) else e.note
        lines.append(f"  {mark} {e.name}  ->  {where}" + (f"  ({e.note})" if e.state == EXISTS else ""))
    new = {f"{e.folder}/{p.year}" for e in p.entries if e.state == NEW and e.new_year}
    new |= {e.target.replace("/", f"/{p.year}/", 1) for e in p.entries if e.state == NEW and e.new_piece}
    if new:
        lines.append(f"{len(new)} folders to create:")
        lines += [f"    {n}" for n in sorted(new)]
    counts = Counter(e.state for e in p.entries)
    lines.append(f"{counts[NEW]} to upload, {counts[EXISTS]} already there, {counts[SKIP] + counts[CLASH]} skipped")
    return "\n".join(lines)
