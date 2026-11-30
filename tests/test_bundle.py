import zipfile

import pypdfium2 as pdfium
import pytest

from sheetmusic.parts import bundle, export_items, extract_pdfs, prepare
from sheetmusic.parts.model import PageInfo


def make_zip(tmp_path, entries, name="set.zip"):
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as zf:
        for entry, data in entries.items():
            zf.writestr(entry, data)
    return path


@pytest.fixture
def pdf_bytes(make_pdf):
    def make(sizes=((100, 140),) * 2):
        return make_pdf(list(sizes), name="x.pdf").read_bytes()
    return make


def test_extract_is_safe_and_flat(tmp_path, pdf_bytes):
    z = make_zip(tmp_path, {
        "Evita - Flute 1.pdf": pdf_bytes(), "sub/dir/Evita - Oboe.pdf": pdf_bytes(),
        "../../evil.pdf": pdf_bytes(), "__MACOSX/._Evita - Flute 1.pdf": b"junk", "._hidden.pdf": b"junk",
        "notes.txt": b"x", "other/Evita - Flute 1.pdf": pdf_bytes()})
    out = extract_pdfs(z, tmp_path / "out")
    assert sorted(p.name for p in out) == ["Evita - Flute 1 (2).pdf", "Evita - Flute 1.pdf", "Evita - Oboe.pdf", "evil.pdf"]
    assert all(p.parent == tmp_path / "out" for p in out)
    assert not (tmp_path.parent / "evil.pdf").exists()


def test_extract_errors(tmp_path):
    with pytest.raises(ValueError, match="no PDF"):
        extract_pdfs(make_zip(tmp_path, {"a.txt": b"x"}), tmp_path / "o")
    (tmp_path / "bad.zip").write_bytes(b"not a zip")
    with pytest.raises(ValueError, match="not a ZIP"):
        extract_pdfs(tmp_path / "bad.zip", tmp_path / "o2")


def test_names_come_from_file_names_without_ocr(tmp_path, pdf_bytes, monkeypatch):
    monkeypatch.setattr(bundle, "read_pages", lambda *a: pytest.fail("no OCR needed"))
    z = make_zip(tmp_path, {f"{i:02d} FLIGHT - {p}.pdf": pdf_bytes() for i, p in
                            enumerate(["Score", "B♭ Clarinet 1", "B♭ Trumpet 2B♭ Cornet 2", "E♭ Alto Sax 1"])})
    title, items = prepare(extract_pdfs(z, tmp_path / "o"), tmp_path / "w")
    assert title == "Flight"
    assert [i.part for i in items] == ["Score", "Bb Clarinet 1", "Bb Trumpet 2 Bb Cornet 2", "Eb Alto Sax 1"]
    assert all(i.pages == 2 and not i.halved and not i.note for i in items)


def test_landscape_pdfs_are_halved_only_if_asked(tmp_path, pdf_bytes):
    z = make_zip(tmp_path, {"Evita - Flute 1.pdf": pdf_bytes([(300, 200)] * 2), "Evita - Oboe.pdf": pdf_bytes()})
    pdfs = extract_pdfs(z, tmp_path / "o")
    _, items = prepare(pdfs, tmp_path / "w")
    flute, oboe = items
    assert (flute.halved, flute.pages, oboe.halved, oboe.pages) == (True, 4, False, 2)
    assert flute.work != flute.src and oboe.work == oboe.src
    _, items = prepare(pdfs, tmp_path / "w2", split=False)
    assert items[0].pages == 2 and not items[0].halved


def test_unnamed_files_are_read_with_ocr(tmp_path, pdf_bytes, monkeypatch):
    def fake(src, n=3):
        return [PageInfo(0, title_text="NOAH'S ARK", title_instrument="3> TRUMPET 2")]
    monkeypatch.setattr(bundle, "read_pages", fake)
    z = make_zip(tmp_path, {"scan0001.pdf": pdf_bytes(), "scan0002.pdf": pdf_bytes()})
    title, items = prepare(extract_pdfs(z, tmp_path / "o"), tmp_path / "w")
    assert title == "Noah's Ark"
    assert [(i.part, i.note) for i in items] == [("Bb Trumpet 2", "read from the PDF")] * 2


def test_ocr_missing_falls_back_to_the_file_name(tmp_path, pdf_bytes, monkeypatch):
    from sheetmusic.ocr import OcrUnavailable

    def boom(*a):
        raise OcrUnavailable("no tesseract")
    monkeypatch.setattr(bundle, "read_pages", boom)
    z = make_zip(tmp_path, {"scan0001.pdf": pdf_bytes()})
    _, items = prepare(extract_pdfs(z, tmp_path / "o"), tmp_path / "w")
    assert items[0].part == "scan0001" and items[0].ok and items[0].note


def test_broken_pdf_is_reported_and_not_exported(tmp_path, pdf_bytes):
    z = make_zip(tmp_path, {"Evita - Flute 1.pdf": pdf_bytes(), "Evita - Oboe.pdf": b"%PDF-1.4 garbage"})
    _, items = prepare(extract_pdfs(z, tmp_path / "o"), tmp_path / "w")
    assert [i.ok for i in items] == [True, False] and "cannot read" in items[1].error
    files = export_items(items, "Evita", tmp_path / "out")
    assert [f.name for f in files] == ["Evita - Flute 1.pdf"]
    assert len(pdfium.PdfDocument(str(files[0]))) == 2


def test_export_names_and_duplicates(tmp_path, pdf_bytes):
    z = make_zip(tmp_path, {"a - Flute.pdf": pdf_bytes(), "b - Flute.pdf": pdf_bytes()})
    _, items = prepare(extract_pdfs(z, tmp_path / "o"), tmp_path / "w")
    items[1].part = "Flute"
    files = export_items(items, "NOAH'S ARK", tmp_path / "out")
    assert [f.name for f in files] == ["Noah's Ark - Flute.pdf", "Noah's Ark - Flute (2).pdf"]
