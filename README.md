# Sheet music PDF tools

Tools for scanned band / orchestra sets:

* **Split into parts** – one PDF per instrument (and the score) from a single big PDF, found with OCR.
* **A3 → A4** – halve landscape (A3) pages, darken faint scans, name the file `Title - Instrument.pdf`.

…available as a **desktop app** (PySide6), a **Telegram bot**, and a **command line**.

## Setup
```bash
sudo apt install tesseract-ocr          # OCR (macOS: brew install tesseract)
pip install -e ".[gui,bot,drive]"       # or just ".[gui]" / ".[bot]"; add ",dev" for the tests
```

## Desktop app
`./run_gui.sh` (creates `./venv` and installs what is missing), or `python -m sheetmusic gui`.

*Score & Parts* → pick a PDF → Analyze. The **Map** view shows the whole document as a colored strip (one cell per page,
one color per part) above one card per part with its page thumbnails; a page of the wrong color between two others is a
page in the wrong part.

* drag pages (Ctrl/Shift-click for several) onto another part – the destination lights up and a marker shows where they
  land; drop on a part's header to append, on "Drop pages here" to start a new part; hover a collapsed part to open it
* **Del** removes the selected pages (blank or unused ones): they move to a grey *Deleted pages* card at the bottom, are not
  exported and are not reported as missing; drag them back to a part to restore. After a Del the next page is selected,
  so pressing Del again clears a run of blank pages. The view never jumps after a drop or a delete.
* right-click a page for "Move to…" / "Delete"; edit a part's name in its header; **Ctrl+Z** undoes any edit
* the preview on the right shows the selected part's pages in output order
* **List** is the table view (edit names and page ranges such as `33-36, 40`; merge / split / delete)

*ZIP → Drive* is for sets that are **already one PDF per part**: pick (or drop) the ZIP → Analyze. PDFs with landscape (A3)
pages are halved, the piece title and each part's instrument are found, and a table shows file, instrument, Drive folder and
pages. Names come from the file name when it reads `<Title> - <Instrument>.pdf` (a leading number such as `06 ` and `♭` are
cleaned: `06 FLIGHT - B♭ Clarinet 1.pdf` → `Flight - Bb Clarinet 1.pdf`); a PDF whose file name says nothing is read with OCR.
Double-click an instrument to correct it (the folder follows), then *Export PDFs* and/or **Upload to Drive…**
(it exports first if needed). Split ZIPs (`.z01`, `.001`) must be joined first.

## Upload to Google Drive
After splitting, the parts can go straight to the band's Drive, into
`Parti OFP / <N.Instrument> / <year> / <Piece> / <Piece - Part>.pdf`. Every part is sent to the folder of its family
(`Bb Bass Clarinet 2` → `4.Clarinetto`, `Bass Trombone` → `8.Trombone`, `English Horn` → `2.Oboe`, `Baritone` → `9.Euphonium`);
missing year and piece folders are created, files already on Drive are left alone (`--overwrite` replaces them). Parts that fit
no folder (the score, strings, harp) are listed and skipped; send one anyway with `--assign "Double Bass=Tuba"`.
The rules are in `sheetmusic/drive/groups.py`.

* Setup: `pip install -e ".[drive]"`, then save the OAuth *Desktop app* client JSON of the Google Cloud project as
  `~/.config/sheetmusic/client_secret.json` (or set `GOOGLE_CLIENT_SECRET`, or use `--client-secret`; a `client_secret*.json`
  in `assets/` is found too and is git-ignored). `python -m sheetmusic drive login` opens the browser once; the token is saved in
  `~/.config/sheetmusic/drive_token.json`. The app asks for full Drive access because the folders were not created by it.
* Desktop app: *Export PDFs*, then **Upload to Drive…**. The window shows each step of connecting (sign-in, finding the
  top folder, reading the instrument folders); a browser sign-in can be cancelled, reopened or its link copied, and a
  failure says why and can be retried. Then the folder tree shows where every file will go. Drag files or piece folders
  onto another folder (or onto *Not uploaded*), double-click to rename a file or a new folder, right-click for the same
  without dragging, Ctrl+Z undoes. Nothing changes on Drive until *Upload*.
* Command line: `python -m sheetmusic drive upload set_parts/ --year 2025 --dry-run`, then without `--dry-run`
  (it shows the plan and asks before uploading; `-y` skips the question).

## Telegram bot
Send the bot a PDF and pick: split into instruments (ZIP), A3 → A4 only, or A3 → A4 + better contrast
(see below for PDFs over 20 MB).

1. Create a bot with [@BotFather](https://t.me/BotFather) and `cp .env.example .env`, then fill in `TELEGRAM_BOT_TOKEN`
   (optionally `ALLOWED_USERS`, comma separated Telegram ids – find yours with @userinfobot).
2. `python -m sheetmusic bot`, or in Docker: `./run_bot.sh` (build + start; `./run_bot.sh logs` / `stop`).

The bot is a long-running worker (long polling, no public URL): run it on any always-on machine or a worker service.

### PDFs above 20 MB
The HTTP Bot API refuses to hand a bot more than 20 MB per file ("File is too big", it is Telegram that says so). Two ways around it:

1. **Direct, up to 2 GB (recommended):** let the bot also log in over Telegram's normal protocol (MTProto) for big downloads.
   Get an `api_id` / `api_hash` at <https://my.telegram.org> → *API development tools*, put them in `.env` as `TELEGRAM_API_ID`
   and `TELEGRAM_API_HASH`, restart the bot. The log then says `MTProto connection ready`, and any PDF up to 2000 MB just works.
2. **Without credentials:** the bot asks for a **split ZIP** instead: all pieces in one go, in any order; it puts them back
   together, then asks what to do. `/cancel` drops pieces it is still waiting for.

* 7-Zip / Keka: *Add to archive* → format **zip** → *Split to volumes* `15M` → `name.zip.001`, `name.zip.002`, …
* Terminal: `zip -s 15m name.zip big.pdf` → `name.z01`, `name.z02`, …, `name.zip`
* A PDF cut into pieces named `big.pdf.001`, `big.pdf.002`, … also works.
* A normal `.zip` with one PDF inside works too.

Results come back the same way in reverse: a ZIP of the parts, or, above 50 MB, several ZIPs (`Title (1 of 3).zip` …); a single
file that is itself over 50 MB arrives as `.zip.001`, `.zip.002`, … volumes that 7-Zip / `unzip` join again.

## Packaging the desktop app
`build_app.py` freezes the app with cx_Freeze (in its own `build/venv`) and packages it for the platform it runs on:

* **Linux** (Debian / Ubuntu): `python3 build_app.py` → `dist/sheetmusic-tools_<version>_<arch>.deb`.
  Install with `sudo apt install ./dist/sheetmusic-tools_*.deb` (pulls in `tesseract-ocr`), start from the app menu or
  with `sheetmusic-tools`. The package targets the distribution release it was built on.
* **Windows**: `py build_app.py` → `dist\SheetMusicTools-<version>-setup.exe` with [Inno Setup 6](https://jrsoftware.org/isinfo.php)
  installed, a portable `.zip` otherwise. An installed [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki)
  (`C:\Program Files\Tesseract-OCR`, or set `TESSERACT_DIR`) is bundled into the app, so users need nothing else.

The icon is `sheetmusic/gui/icon.png`, cut out of `assets/pdf_icon.jpg`.

## Command line
```bash
python -m sheetmusic parts set.pdf --dry-run     # show the detected parts
python -m sheetmusic parts set.pdf               # -> set_parts/<Title> - <Instrument>.pdf
python -m sheetmusic a3 scans/ -r                # whole folder, A3 -> A4 + contrast + rename
python -m sheetmusic <command> --help
```

## Layout
```
sheetmusic/
  ocr.py  imaging.py  names.py     shared building blocks (Tesseract, contrast / halving, file names)
  a3.py                            the A3 -> A4 pipeline            (A3Options, plan_jobs, process_pdf)
  parts/                           the "split into parts" engine – no GUI, no Telegram
    instruments.py                   vocabulary + tolerant matching of OCR'd names ("Flute If" -> "Flute 2")
    model.py                         PageInfo, Section (a part = a list of pages), coverage
    titles.py                        piece title, watermarks, title pages
    analysis.py                      OCR every page -> PageInfo;  analyze(pdf) -> (title, sections)
    sectioning.py                    PageInfo list -> named sections
    editing.py                       manual changes as pure functions (move_pages, merge, split, ...)
    pdfio.py                         halve landscape pages, write one PDF per section
    bundle.py                        a ZIP of already split parts: unpack, halve, name
  bot/   jobs.py (blocking runners)  app.py (Telegram handlers)
  gui/   theme · jobs · preview · thumbs · ghost · groupmap (map, drag & drop) · parts_tab · zip_tab · a3_tab · drive_flow / drive_dialog / drive_tree · main_window
  drive/ groups (part -> instrument folder) · upload (plan / execute) · client (OAuth + Drive calls)
  cli.py  __main__.py              python -m sheetmusic gui | bot | parts | a3 | drive
tests/                             pytest, synthetic PDFs only (no OCR / display needed)
```
The dependency rule: `parts`, `a3` and the helpers know nothing about the GUI or the bot; the GUI and the bot only
call into them. To change how parts are *found*, look in `parts/analysis.py` / `sectioning.py`; to change how they are
*corrected by hand*, `parts/editing.py` (+ `gui/groupmap.py` for the widgets).

## How parts are found (and what to do when it goes wrong)
Every page is OCR'd (header band + left margin), then `parts/` decides:

* **score page** – at least 5 *instrument names / abbreviations* in the left margin (`Fl.`, `Clarinet` …; ordinary
  text there is notation noise, so only instrument words count), plus a few-page gap between two score pages.
* **a part starts** on a page that shows the piece title and/or an instrument name at the top left. When the parts found
  are evenly spaced (e.g. all 4 pages) and a page at the expected spot has some heading, that is a part too (`*inferred*`).
* **a title page can carry its label badly** (a library stamp over it): the top-left corner is then read again, close up.
  A note lower on the page (`Bombo`, `(Flute)`) never names or opens a part.
* **folded A3 booklets** are recognised: after halving, a booklet's pages come as 4, 1, 2, 3, so the last page of each part
  sits *before* its title page. When most parts show that, each part starts one page earlier, and its pages are put in
  reading order 1, 2, 3, 4 (shown as e.g. `52-54, 51`). Parts are then whole 4-page sheets, which also repairs a boundary
  that is a page out.
* **names** are read from the title page and the centered headers, voted, then cleaned: `Flute If` → `Flute 2`,
  numbers inferred for `Clarinet ×3`, `Horns 1-3` kept. Instrument words are known in English, Spanish / Galician /
  Portuguese / Catalan, Italian, French, German and Dutch (`parts/instruments.py`).

When a set comes out wrong: run `python -m sheetmusic parts set.pdf --dry-run`, look at the page numbers that are off, and
fix them in the GUI map (drag pages, rename). To teach it something general, add a test in `tests/test_sectioning.py`
using `PageInfo` objects (no PDF needed) and change `parts/sectioning.py` / `parts/instruments.py`.

## Tests
`pytest` (needs `pip install -e ".[dev,gui]"`; the GUI tests run offscreen and skip themselves without PySide6).
