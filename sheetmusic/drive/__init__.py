"""Upload split parts to the band's Google Drive (Parti OFP / <instrument> / <year> / <piece>).

    classify(part)            'Bb Bass Clarinet 2' -> 'Clarinetto'
    plan(drive, files, year)  read-only preview;  execute(drive, plan) does it
    move(entries, folder)     change the preview by hand, then refresh(resolver, plan)
    client.Drive              the Google API calls (needs the 'drive' extra)
"""

from .groups import GROUPS, classify
from .upload import (
    CLASH, EXISTS, LEFT_OUT, NEW, SKIP, DriveLayoutError, Entry, Plan, Resolver, execute, find_root, instrument_folders,
    move, pdfs_in, plan, refresh, split_name, summary, survey, unread,
)

__all__ = ["CLASH", "EXISTS", "GROUPS", "LEFT_OUT", "NEW", "SKIP", "DriveLayoutError", "Entry", "Plan", "Resolver",
           "classify", "execute", "find_root", "instrument_folders", "move", "pdfs_in", "plan", "refresh", "split_name",
           "summary", "survey", "unread"]
