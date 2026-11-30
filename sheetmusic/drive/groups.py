"""Which Drive instrument folder ("4.Clarinetto") a part ("Bb Bass Clarinet 2") belongs to.

The Drive folders are the section names of the band, not the individual instruments, so every
part is mapped to one of GROUPS by the instrument words in its name (any of the languages known
to `parts.instruments`). The rules are ordered: the first group with a matching word wins, which is
how "Bass Clarinet" lands with the clarinets, "Bass Trombone" with the trombones and
"English Horn" with the oboes instead of with the basses / horns."""

import re

from ..parts.instruments import canonical, word

# (group, words). The group name is what the Drive folder is called once its "4." prefix is removed.
RULES: list[tuple[str, set[str]]] = [
    ("", {"double", "violin", "viola", "cello", "violoncello", "string", "strings", "harp", "arpa", "harpe",
          "harfe"}),                                                # no folder for these: "Double Bass" is no tuba
    ("Oboe", {"english", "inglese", "anglais"}),                      # English horn: before Horn
    ("Sax", {"saxophone", "sax", "saxes", "saxofon", "saxofone", "saxofones", "sassofono", "saxofoon"}),
    ("Clarinetto", {"clarinet", "clarinete", "clarinetes", "clarinetto", "clarinetti", "clarinette",
                    "klarinette", "klarinet", "requinto"}),
    ("Fagotto", {"bassoon", "contrabassoon", "fagot", "fagote", "fagotes", "fagots", "fagotto", "basson",
                 "fagott"}),
    ("Trombone", {"trombone", "tromboni", "trombon", "trombones", "posaune", "posaunen"}),
    ("Percussioni", {"percussion", "percussions", "percusion", "percussioni", "percussao", "timpani", "drums",
                     "drum", "mallet", "mallets", "glockenspiel", "xylophone", "marimba", "vibraphone", "bells",
                     "chimes", "timbales", "timbal", "bombo", "caixa", "platillos", "xilofon", "xilofone",
                     "xilofono", "bateria", "grancassa", "rullante", "piatti", "campane", "tamburo", "schlagzeug",
                     "pauke", "pauken", "slagwerk", "timbale"}),       # before Tuba: "bass drum"
    ("Flauto", {"flute", "piccolo", "flauta", "flautas", "flautin", "frautin", "frauta", "frautas", "flauto",
                "flauti", "ottavino", "floete", "fluit", "llauto", "flabiol"}),
    ("Oboe", {"oboe", "oboes", "hautbois", "hobo"}),
    ("Euphonium", {"euphonium", "eufonio", "eufonium", "bombardino", "baritone", "bariton", "baritono",
                   "baritonhorn", "tenorhorn", "bombardi"}),
    ("Tromba", {"trumpet", "cornet", "cornetta", "cornetin", "trompeta", "trompetas", "trompete", "trompetes",
                "trompette", "trompet", "tromba", "trombe", "flugelhorn", "flicorno", "fliscorno", "fiscorno",
                "bugle", "bugel", "fiscorn"}),
    ("Corno", {"horn", "horns", "hoorn", "hoorns", "althoorn", "corno", "corni", "trompa", "trompas", "cor",
               "waldhorn"}),
    ("Tuba", {"tuba", "tubas", "tuben", "bass", "basses", "bajo", "baixo", "basso", "bassi", "bombardon"}),
    ("Piano", {"piano", "keyboard", "pianoforte", "organ"}),
]
GROUPS = [g for g in dict.fromkeys(g for g, _ in RULES) if g]


def classify(part: str) -> str | None:
    """The group of an instrument name ('Eb Alto Saxophone 2' -> 'Sax'), None if it fits none
    (a score, a harp, ...). Each word is looked up as printed, then through the OCR-tolerant
    vocabulary of the parts tool."""
    words = [w for w in (word(t) for t in re.split(r"[\s,/&-]+", part)) if w]
    words += [c for c in (canonical(w) for w in words) if c]
    for group, names in RULES:
        if names.intersection(words):
            return group or None
    return None


def folder_key(name: str) -> str:
    """'4.Clarinetto' / '12. Piano' -> 'clarinetto' / 'piano': what an instrument folder is called
    without its number."""
    return re.sub(r"^[\s\d.\-_)]+", "", name).strip().lower()
