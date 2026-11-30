"""A ZIP of parts that are already split (one PDF per part): unpack it, halve landscape (A3) pages where needed,
read each PDF's piece title and instrument name with OCR, and write "<Title> - <Instrument>.pdf" files.

    extract_pdfs(zip, dir)             the PDFs of the archive, unpacked safely
    prepare(pdfs, work_dir, ...)       -> (title, items): one Item per PDF, with the part name found
    export_items(items, title, out)    copy the items to out/<Title> - <Part>.pdf

The name of a part is read from the first pages (title page label / centered header), the same way
the Score & Parts tool does; the file name is only the fallback."""

import os
import re
import shutil
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium

from ..imaging import render_gray
from ..names import clean_name
from ..ocr import OCR_DPI, OcrUnavailable
from .analysis import analyze_page
from .instruments import has_instrument, normalize_instrument
from .model import PageInfo
from .pdfio import landscape_pages, split_landscape
from .sectioning import choose_name
from .titles import detect_title

OCR_PAGES = 3                         # pages read per PDF: the title page and the headers after it
MAX_PDF = 500 * 1024 * 1024           # per PDF and in total ... refuse to unpack more (zip bombs)
MAX_TOTAL = 2 * 1024 * 1024 * 1024


@dataclass
class Item:
    src: Path                         # the PDF as it was in the archive
    work: Path                        # what gets exported: src, or its halved copy
    part: str = ""                    # instrument name ("Bb Clarinet 1"), editable
    pages: int = 0
    halved: bool = False              # landscape pages were split in two
    note: str = ""                    # what the user should know ("name taken from the file name")
    error: str = ""                   # unreadable: not exported

    @property
    def ok(self) -> bool:
        return not self.error


def _natural(p: Path) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def extract_pdfs(zip_path: Path, dest: Path) -> list[Path]:
    """Every PDF in the archive, written flat into `dest` under its base name (folders inside the ZIP are
    ignored, so nothing can be written outside `dest`; macOS '__MACOSX' / '._' leftovers are skipped)."""
    dest.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []
    total = 0
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise ValueError(f"{zip_path.name} is not a ZIP file (split ZIPs must be joined first)") from exc
    with zf:
        for info in zf.infolist():
            name = Path(info.filename).name
            if (info.is_dir() or not name.lower().endswith(".pdf") or name.startswith(".")
                    or "__MACOSX" in Path(info.filename).parts):
                continue
            if info.flag_bits & 0x1:
                raise ValueError("the ZIP is password protected")
            total += info.file_size
            if info.file_size > MAX_PDF or total > MAX_TOTAL:
                raise ValueError("the ZIP holds too much data to unpack")
            target, n = dest / name, 1
            while target.exists():
                n += 1
                target = dest / f"{Path(name).stem} ({n}).pdf"
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            out.append(target)
    if not out:
        raise ValueError("no PDF files in the ZIP")
    return sorted(out, key=_natural)


def read_pages(src: Path, n: int = OCR_PAGES) -> list[PageInfo]:
    """OCR findings of the first pages (rendered one by one: pdfium is not thread safe; Tesseract runs in parallel)."""
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    pdf = pdfium.PdfDocument(str(src))
    imgs = [render_gray(pdf[i], OCR_DPI) for i in range(min(n, len(pdf)))]
    with ThreadPoolExecutor(max_workers=max(1, min(len(imgs), (os.cpu_count() or 2) - 1))) as pool:
        return list(pool.map(analyze_page, range(len(imgs)), imgs))


def part_name(pages: list[PageInfo]) -> str:
    """'Bb Clarinet 1' from the labels OCR found ('Score' when most pages are a full score), '' if none."""
    if pages and sum(p.is_score for p in pages) > len(pages) / 2:
        return "Score"
    return choose_name([normalize_instrument(t) for p in pages for t in (p.title_instrument, p.header_instrument) if t])


def _tidy(text: str) -> str:
    """'B♭ Trumpet 2B♭ Cornet 2' -> 'Bb Trumpet 2 Bb Cornet 2': plain ASCII key signs, one space between words."""
    text = text.replace("♭", "b").replace("♯", "#")
    return re.sub(r"\s+", " ", re.sub(r"(\d)(?=[A-Za-z])", r"\1 ", text)).strip()


def _from_file_name(src: Path) -> tuple[str, str]:
    """'01 FLIGHT - B♭ Clarinet 1.pdf' -> ('FLIGHT', 'Bb Clarinet 1'); 'Clarinet 1.pdf' -> ('', 'Clarinet 1').
    A leading number (the order of the parts in the set) is dropped. The part is '' when the file name holds no
    instrument ('scan0042.pdf'): then it has to be read from the PDF."""
    stem = re.sub(r"^\d+[\s._-]+", "", src.stem)
    title, sep, part = stem.rpartition(" - ")
    part = _tidy(part if sep else stem)
    return (title.strip() if sep else ""), (part if has_instrument(part) else "")


def prepare(pdfs: list[Path], work_dir: Path, split: bool = True, progress=None) -> tuple[str, list[Item]]:
    """One Item per PDF, in the given order, and the piece title.

    Names: a file named '<Title> - <Instrument>.pdf' (what notation programs write) is trusted; a PDF whose file name
    says nothing is read with OCR (first pages: title-page label, page headers). The title is the one most file names
    share, else the most common one found by OCR. With `split`, PDFs that have landscape pages are halved first (a
    lossless copy in `work_dir`). `progress(done, total, file_name)` is called before each PDF."""
    work_dir.mkdir(parents=True, exist_ok=True)
    names = [_from_file_name(src) for src in pdfs]
    file_title = _vote([t for t, _ in names], at_least=len(pdfs) / 2)
    items: list[Item] = []
    ocr_titles: list[str] = []
    ocr_ok = True
    for i, (src, (_, file_part)) in enumerate(zip(pdfs, names)):
        if progress:
            progress(i, len(pdfs), src.name)
        item = Item(src, src, file_part)
        items.append(item)
        try:
            if split and landscape_pages(src):
                item.work = work_dir / f"{src.stem}_A4.pdf"
                split_landscape(src, item.work)
                item.halved = True
            item.pages = len(pdfium.PdfDocument(str(item.work)))
            if ocr_ok and (not item.part or not file_title):
                pages = read_pages(item.work)
                if detect_title(pages):
                    ocr_titles.append(detect_title(pages))
                if not item.part:
                    item.part = part_name(pages)
                    item.note = "read from the PDF" if item.part else ""
        except OcrUnavailable:
            ocr_ok = False
            item.note = "Tesseract not found"
        except Exception as exc:       # a broken PDF must not stop the others
            item.error = f"cannot read: {exc}"
            continue
        if not item.part:
            item.part = _tidy(re.sub(r"^\d+[\s._-]+", "", src.stem))
            item.note = "name unclear: please check"
    if progress:
        progress(len(pdfs), len(pdfs), "")
    return file_title or _vote(ocr_titles), items


def _vote(titles: list[str], at_least: float = 1) -> str:
    """The most common title (ignoring case), '' if none, or if it is found fewer than `at_least` times."""
    counts = Counter(re.sub(r"\s+", " ", t).strip() for t in titles if t.strip())
    if not counts:
        return ""
    votes = Counter()
    for t, n in counts.items():
        votes[t.casefold()] += n
    key, n = votes.most_common(1)[0]
    return clean_name(next(t for t in counts if t.casefold() == key)) if n >= at_least else ""


def output_stem(title: str, part: str, fallback: str = "Part") -> str:
    """'Flight - Bb Clarinet 1': the file name (without .pdf) of a part under a general title."""
    return " - ".join(filter(None, [clean_name(title), clean_name(part) or fallback]))


def export_items(items: list[Item], title: str, out_dir: Path) -> list[Path]:
    """Copy every readable item to out_dir/'<Title> - <Part>.pdf' (numbered if two parts share a name)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    title = clean_name(title)
    written: list[Path] = []
    for item in items:
        if not item.ok:
            continue
        stem = output_stem(title, item.part, item.src.stem)
        dst, n = out_dir / f"{stem}.pdf", 1
        while dst in written or (dst.exists() and dst.resolve() == item.work.resolve()):
            n += 1
            dst = out_dir / f"{stem} ({n}).pdf"
        shutil.copyfile(item.work, dst)
        written.append(dst)
    return written
