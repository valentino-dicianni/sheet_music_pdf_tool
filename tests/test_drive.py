from itertools import count
from pathlib import Path

import pytest

from sheetmusic import drive as gd
from sheetmusic.drive import classify
from sheetmusic.drive.groups import folder_key

INSTRUMENT_FOLDERS = ["1.Flauto", "2.Oboe", "3.Fagotto", "4.Clarinetto", "5.Sax", "6.Tromba", "7.Corno",
                      "8.Trombone", "9.Euphonium", "10.Tuba", "11.Percussioni", "12. Piano"]


class FakeDrive:
    """The folder tree of client.Drive, in memory."""

    def __init__(self, with_year: str | None = None):
        self._ids = count(1)
        self.nodes = {}        # id -> {'id', 'name', 'parent', 'folder'}
        self.uploads = []
        root = self._add("Parti OFP", None, True)
        self.root = root
        for name in INSTRUMENT_FOLDERS:
            f = self._add(name, root["id"], True)
            if with_year:
                self._add(with_year, f["id"], True)

    def _add(self, name, parent, folder):
        n = {"id": f"id{next(self._ids)}", "name": name, "parent": parent, "folder": folder}
        self.nodes[n["id"]] = n
        return {"id": n["id"], "name": name}

    def root_folders(self, name):
        return [{"id": n["id"], "name": n["name"]} for n in self.nodes.values() if n["name"] == name and n["parent"] is None]

    def folders(self, parent_id):
        return [{"id": n["id"], "name": n["name"]} for n in self.nodes.values() if n["parent"] == parent_id and n["folder"]]

    def files(self, parent_id):
        return [{"id": n["id"], "name": n["name"]} for n in self.nodes.values() if n["parent"] == parent_id and not n["folder"]]

    def create_folder(self, parent_id, name):
        return self._add(name, parent_id, True)

    def upload(self, parent_id, path, replace_id=None, name=None):
        name = name or path.name
        self.uploads.append((parent_id, name, replace_id))
        return {"id": replace_id, "name": name} if replace_id else self._add(name, parent_id, False)

    def path_of(self, node_id):
        parts = []
        while node_id:
            n = self.nodes[node_id]
            parts.append(n["name"])
            node_id = n["parent"]
        return "/".join(reversed(parts))


@pytest.fixture
def parts_dir(tmp_path):
    for name in ["Evita - Bb Clarinet 1", "Evita - Bb Clarinet 2", "Evita - Eb Alto Saxophone 1", "Evita - Score",
                 "Evita - Bass Trombone", "Evita - F Horn 1", "Evita - Double Bass"]:
        (tmp_path / f"{name}.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "notes.txt").write_text("x")
    return tmp_path


@pytest.mark.parametrize("part, group", [
    ("Bb Clarinet 1", "Clarinetto"), ("Bb Bass Clarinet", "Clarinetto"), ("Eb Alto Saxophone 2", "Sax"),
    ("Baritone Saxophone", "Sax"), ("Bass Trombone", "Trombone"), ("Bb Trumpet 3", "Tromba"),
    ("Flugelhorn", "Tromba"), ("F Horn 1", "Corno"), ("English Horn", "Oboe"), ("Baritone BC", "Euphonium"),
    ("Bb Euphonium", "Euphonium"), ("Bass", "Tuba"), ("Eb Tuba", "Tuba"), ("Bass Drum", "Percussioni"),
    ("Timpani", "Percussioni"), ("Piccolo", "Flauto"), ("Flute 2", "Flauto"), ("Bassoon", "Fagotto"),
    ("Contrabassoon", "Fagotto"), ("Piano", "Piano"), ("Trompas 1 & 2", "Corno"), ("Trompeta 1", "Tromba"),
    ("Clarinetto 3", "Clarinetto"), ("Score", None), ("Harp", None), ("Double Bass", None),
])
def test_classify(part, group):
    assert classify(part) == group


def test_folder_key():
    assert [folder_key(n) for n in ("4.Clarinetto", "12. Piano", "10.Tuba")] == ["clarinetto", "piano", "tuba"]
    assert {folder_key(n) for n in INSTRUMENT_FOLDERS} == {g.lower() for g in gd.GROUPS}


def test_split_name():
    assert gd.split_name(Path("Evita - Bb Clarinet 1.pdf")) == ("Evita", "Bb Clarinet 1")
    assert gd.split_name(Path("Noah - Ark - Flute.pdf")) == ("Noah - Ark", "Flute")
    assert gd.split_name(Path("loose.pdf")) == ("", "loose")


def test_plan_routes_and_skips(parts_dir):
    drv = FakeDrive()
    p = gd.plan(drv, gd.pdfs_in([parts_dir]), "2025", gd.find_root(drv))
    states = {e.part: (e.folder, e.state) for e in p.entries}
    assert states["Bb Clarinet 1"] == ("4.Clarinetto", "new")
    assert states["Bass Trombone"] == ("8.Trombone", "new")
    assert states["Score"][1] == states["Double Bass"][1] == "skip"
    assert len(p.entries) == 7                                    # notes.txt is not a PDF
    assert drv.uploads == [] and len(drv.nodes) == 13             # planning changes nothing
    assert "folders to create" in gd.summary(p)


def test_execute_creates_year_and_piece_once(parts_dir):
    drv = FakeDrive()
    p = gd.plan(drv, gd.pdfs_in([parts_dir]), "2025", gd.find_root(drv), assign={"double bass": "Tuba"})
    results = gd.execute(drv, p)
    outcomes = {e.part: o for e, o in results}
    assert outcomes["Bb Clarinet 1"] == outcomes["Double Bass"] == "uploaded"
    assert outcomes["Score"].startswith("skipped")
    where = sorted(drv.path_of(parent) + "/" + name for parent, name, _ in drv.uploads)
    assert "Parti OFP/4.Clarinetto/2025/Evita/Evita - Bb Clarinet 1.pdf" in where
    assert "Parti OFP/4.Clarinetto/2025/Evita/Evita - Bb Clarinet 2.pdf" in where
    assert "Parti OFP/10.Tuba/2025/Evita/Evita - Double Bass.pdf" in where
    clarinet = next(i for i, n in drv.nodes.items() if n["name"] == "4.Clarinetto")
    assert [f["name"] for f in drv.folders(clarinet)] == ["2025"]    # one year folder for two files


def test_existing_year_and_piece_are_reused_and_files_left_alone(parts_dir):
    drv = FakeDrive(with_year="2025")
    first = gd.plan(drv, gd.pdfs_in([parts_dir]), "2025", gd.find_root(drv))
    assert not any(e.new_year for e in first.entries if e.state == "new")
    gd.execute(drv, first)
    n_nodes, n_uploads = len(drv.nodes), len(drv.uploads)

    again = gd.plan(drv, gd.pdfs_in([parts_dir]), "2025", gd.find_root(drv))
    assert [e.state for e in again.entries if e.group] == ["exists"] * 5
    gd.execute(drv, again)
    assert (len(drv.nodes), len(drv.uploads)) == (n_nodes, n_uploads)

    replaced = gd.execute(drv, again, overwrite=True)
    assert [o for _, o in replaced].count("replaced") == 5
    assert len(drv.nodes) == n_nodes and all(r for *_, r in drv.uploads[n_uploads:])


def test_title_override_and_untitled_file(tmp_path):
    (tmp_path / "Flute.pdf").write_bytes(b"%PDF-1.4")
    drv = FakeDrive()
    p = gd.plan(drv, [tmp_path / "Flute.pdf"], "2025", gd.find_root(drv))
    assert p.entries[0].state == "skip" and "--title" in p.entries[0].note
    p = gd.plan(drv, [tmp_path / "Flute.pdf"], "2025", gd.find_root(drv), title="NOAH'S ARK")
    assert (p.entries[0].title, p.entries[0].folder) == ("Noah's Ark", "1.Flauto")


def test_missing_instrument_folder_is_reported(parts_dir):
    drv = FakeDrive()
    tuba = next(i for i, n in drv.nodes.items() if n["name"] == "10.Tuba")
    del drv.nodes[tuba]
    p = gd.plan(drv, [parts_dir / "Evita - Bass Trombone.pdf"], "2025", gd.find_root(drv), assign={"bass trombone": "Tuba"})
    assert p.entries[0].state == "skip" and "Tuba" in p.entries[0].note


def test_find_root_errors():
    drv = FakeDrive()
    drv._add("Parti OFP", None, True)
    with pytest.raises(gd.DriveLayoutError, match="--root-id"):
        gd.find_root(drv)
    with pytest.raises(gd.DriveLayoutError, match="no folder"):
        gd.find_root(drv, "Nope")
    assert gd.find_root(drv, root_id="abc")["id"] == "abc"


def test_failed_upload_does_not_stop_the_rest(parts_dir):
    drv = FakeDrive()
    real = drv.upload
    drv.upload = lambda parent, path, replace_id=None, name=None: (_ for _ in ()).throw(OSError("boom")) if "Clarinet 1" in path.name else real(parent, path, replace_id, name)
    p = gd.plan(drv, [parts_dir / "Evita - Bb Clarinet 1.pdf", parts_dir / "Evita - Bb Clarinet 2.pdf"], "2025", gd.find_root(drv))
    outcomes = [o for _, o in gd.execute(drv, p)]
    assert outcomes == ["FAILED: boom", "uploaded"]


def entry(p, part):
    return next(e for e in p.entries if e.part == part)


def test_moving_files_by_hand_changes_where_they_are_uploaded(parts_dir):
    drv = FakeDrive()
    res = gd.Resolver(drv)
    p = gd.plan(drv, gd.pdfs_in([parts_dir]), "2025", gd.find_root(drv), res=res)
    gd.move([entry(p, "Double Bass")], "10.Tuba")                       # a skipped part is sent somewhere
    gd.move([entry(p, "Bb Clarinet 2")], "5.Sax", "Evita Extra")        # another instrument and piece folder
    gd.move([entry(p, "F Horn 1")], None)                               # left out
    entry(p, "Bb Clarinet 1").name = "Evita - Solo.pdf"
    gd.refresh(res, p)
    assert entry(p, "Double Bass").state == "new" and entry(p, "F Horn 1").note == gd.LEFT_OUT
    assert drv.uploads == [] and len(drv.nodes) == 13
    gd.execute(drv, p, res=res)
    where = {drv.path_of(parent) + "/" + name for parent, name, _ in drv.uploads}
    assert "Parti OFP/10.Tuba/2025/Evita/Evita - Double Bass.pdf" in where
    assert "Parti OFP/5.Sax/2025/Evita Extra/Evita - Bb Clarinet 2.pdf" in where
    assert "Parti OFP/4.Clarinetto/2025/Evita/Evita - Solo.pdf" in where
    assert not any("Horn" in w for w in where)


def test_two_files_with_one_name_clash(parts_dir):
    drv = FakeDrive()
    res = gd.Resolver(drv)
    p = gd.plan(drv, [parts_dir / "Evita - Bb Clarinet 1.pdf", parts_dir / "Evita - Bb Clarinet 2.pdf"], "2025",
                gd.find_root(drv), res=res)
    p.entries[1].name = p.entries[0].name
    gd.refresh(res, p)
    assert [e.state for e in p.entries] == ["new", "clash"]
    assert [o.split(":")[0] for _, o in gd.execute(drv, p, res=res)] == ["uploaded", "skipped"]


def test_moving_onto_an_existing_piece_asks_for_its_content(parts_dir):
    drv = FakeDrive(with_year="2025")
    path = parts_dir / "Evita - Bb Clarinet 1.pdf"
    gd.execute(drv, gd.plan(drv, [path], "2025", gd.find_root(drv)))
    res = gd.Resolver(drv)
    root = gd.find_root(drv)
    gd.survey(res, root, "2025")
    p = gd.plan(drv, [path], "2025", root, title="Other", res=res)
    assert p.entries[0].state == "new" and gd.unread(res, p) == []
    gd.move(p.entries, "4.Clarinetto", "Evita")
    assert len(gd.unread(res, p)) == 1
    gd.refresh(res, p)
    assert p.entries[0].state == "exists" and gd.unread(res, p) == []


def test_stopping_leaves_the_remaining_files(parts_dir):
    drv = FakeDrive()
    p = gd.plan(drv, gd.pdfs_in([parts_dir]), "2025", gd.find_root(drv))
    outcomes = [o for _, o in gd.execute(drv, p, stop=lambda: bool(drv.uploads))]
    assert len(drv.uploads) == 1 and outcomes.count("skipped: stopped") == 4
