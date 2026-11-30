"""Upload split parts to the band's Google Drive (Parti OFP / <instrument> / <year> / <piece>).

    classify(part)            'Bb Bass Clarinet 2' -> 'Clarinetto'
    plan(drive, files, year)  read-only preview;  execute(drive, plan) does it
    client.Drive              the Google API calls (needs the 'drive' extra)
"""

from .groups import GROUPS, classify
from .upload import DriveLayoutError, Entry, Plan, Resolver, execute, find_root, pdfs_in, plan, split_name, summary

__all__ = ["GROUPS", "DriveLayoutError", "Entry", "Plan", "Resolver", "classify", "execute", "find_root", "pdfs_in",
           "plan", "split_name", "summary"]
