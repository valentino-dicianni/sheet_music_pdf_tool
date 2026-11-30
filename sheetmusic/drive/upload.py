"""Put split parts on Drive:  <root>/<N.Instrument>/<year>/<Piece>/<Piece - Part>.pdf

    plan(...)     read-only: which file goes to which folder, what has to be created, what is skipped
    execute(...)  create the missing year / piece folders and upload

Both talk to anything with the methods of `client.Drive`, so the tests use an in-memory fake."""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..names import clean_name
from .groups import classify, folder_key

ROOT_NAME = "Parti OFP"

NEW, EXISTS, SKIP = "new", "exists", "skip"


class DriveLayoutError(RuntimeError):
    """The Drive does not look like we expect (no / several 'Parti OFP' folders, ...)."""


@dataclass
class Entry:
    path: Path
    title: str
    part: str
    group: str | None = None       # 'Clarinetto'
    folder: str | None = None      # the Drive folder it goes to: '4.Clarinetto'
    state: str = NEW               # NEW (will upload) / EXISTS (already there, left alone) / SKIP
    note: str = ""
    new_year: bool = False         # the year folder has to be created in its instrument folder
    new_piece: bool = False        # ... and the piece folder in the year folder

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


def plan(drive, files: list[Path], year: str, root: dict, title: str | None = None,
         assign: dict[str, str] | None = None, res: Resolver | None = None) -> Plan:
    """What uploading `files` for `year` would do. Reads Drive, changes nothing.

    title:  use this piece name for every file instead of the one in the file names
    assign: {'double bass': 'Tuba'} for parts whose name fits no group by itself"""
    res = res or Resolver(drive)
    year = year.strip()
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
            e.state, e.note = SKIP, 'no title: name the file "<Title> - <Part>.pdf" or pass --title'
            continue
        e.group = assign.get(part.lower()) or classify(part)
        if e.group is None:
            e.state, e.note = SKIP, f"no instrument folder for {part!r} (use --assign \"{part}=<folder>\")"
            continue
        folder = by_group.get(folder_key(e.group))
        if folder is None:
            e.state = SKIP
            e.note = f"no folder for {e.group!r} in {root['name']} (found: {', '.join(sorted(by_group)) or 'none'})"
            continue
        e.folder = folder["name"]
        year_folder = res.child(folder["id"], year)
        piece = res.child(year_folder["id"], e.title) if year_folder else None
        e.new_year, e.new_piece = year_folder is None, piece is None
        if piece and any(f["name"] == path.name for f in res.files(piece["id"])):
            e.state, e.note = EXISTS, "already there"
    return Plan(year, root, entries)


def execute(drive, p: Plan, overwrite: bool = False, progress: Callable[[int, int, Entry], None] | None = None,
            res: Resolver | None = None) -> list[tuple[Entry, str]]:
    """Create the folders and upload. A file that fails does not stop the others.
    With `overwrite`, a file that is already there is replaced instead of left alone.
    Returns (entry, outcome) for every entry: 'uploaded', 'replaced', 'left alone', 'skipped: ...', 'FAILED: ...'."""
    res = res or Resolver(drive)
    roots = {folder_key(f["name"]): f for f in res.folders(p.root["id"])}
    todo = [e for e in p.entries if e.state == NEW or (overwrite and e.state == EXISTS)]
    results: list[tuple[Entry, str]] = []
    done = 0
    for e in p.entries:
        if e not in todo:
            results.append((e, "left alone" if e.state == EXISTS else f"skipped: {e.note}"))
            continue
        done += 1
        if progress:
            progress(done, len(todo), e)
        try:
            piece = res.ensure(res.ensure(roots[folder_key(e.group)]["id"], p.year)["id"], e.title)
            old = next((f for f in res.files(piece["id"]) if f["name"] == e.path.name), None)
            if old and not overwrite:
                results.append((e, "left alone"))
                continue
            made = drive.upload(piece["id"], e.path, replace_id=old["id"] if old else None)
            if not old:
                res.files(piece["id"]).append(made)
            results.append((e, "replaced" if old else "uploaded"))
        except Exception as exc:   # one bad file must not stop the rest
            results.append((e, f"FAILED: {getattr(exc, 'reason', None) or exc}"))
    return results


def summary(p: Plan) -> str:
    """The plan for people: one line per file, then the folders that will be created."""
    lines = [f"{p.root['name']} / <instrument> / {p.year} / <piece>"]
    for e in p.entries:
        mark = {NEW: "+", EXISTS: "=", SKIP: "!"}[e.state]
        where = e.target if e.state != SKIP else e.note
        lines.append(f"  {mark} {e.path.name}  ->  {where}" + (f"  ({e.note})" if e.note and e.state != SKIP else ""))
    new = {f"{e.folder}/{p.year}" for e in p.entries if e.state == NEW and e.new_year}
    new |= {e.target.replace("/", f"/{p.year}/", 1) for e in p.entries if e.state == NEW and e.new_piece}
    if new:
        lines.append(f"{len(new)} folders to create:")
        lines += [f"    {n}" for n in sorted(new)]
    counts = Counter(e.state for e in p.entries)
    lines.append(f"{counts[NEW]} to upload, {counts[EXISTS]} already there, {counts[SKIP]} skipped")
    return "\n".join(lines)
