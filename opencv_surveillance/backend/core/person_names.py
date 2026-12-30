# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security

"""
One rule for how a person's name is stored.

A name is also a folder, so some characters cannot be kept. Each route applied
its own rule, or none: creating O'Brien made "OBrien", assigning detections to
O'Brien made "O'Brien", and one person became two. Every route that takes a name
from a user goes through resolve_person_name.
"""

import re
import unicodedata
from typing import List, Optional

from backend.utils.safe_paths import UnsafePathError, safe_component

_KEPT_PUNCTUATION = " _-'."

# An auto-generated placeholder name. Only these may be overwritten by
# clustering, and only these may overwrite another placeholder — a name a person
# typed is never replaced by a guess.
AUTO_UNKNOWN_NAME = re.compile(r"^unknown\d+$", re.IGNORECASE)


def is_unnamed(person_name: Optional[str]) -> bool:
    """
    True when a name is a placeholder rather than a person somebody chose.

    "Unknown" and the auto-generated unknown1/unknown2 names are both
    placeholders. Treating only the literal "Unknown" as unnamed made a cluster
    look identified the moment auto-naming stamped unknown1 on its faces, which
    is how a cluster nobody has named disappears from the list of clusters
    needing a name.
    """
    if not person_name:
        return True
    cleaned = person_name.strip()
    return cleaned == "" or cleaned.lower() == "unknown" or bool(AUTO_UNKNOWN_NAME.match(cleaned))


def clean_person_name(name: Optional[str]) -> str:
    """
    The storable form of a typed name, or "" when nothing usable is left.

    Accents are composed, because macOS and a browser can send the same letter
    in two forms. Dots and spaces are trimmed from the ends: a leading dot hides
    the folder and Windows drops a trailing one.
    """
    text = unicodedata.normalize("NFC", name or "").replace("\u2019", "'")
    kept = "".join(c for c in text if c.isalnum() or c in _KEPT_PUNCTUATION)
    return kept.strip(" .")


def _is_one_folder(name: str) -> bool:
    try:
        return bool(safe_component(name))
    except UnsafePathError:
        return False


def known_names(db) -> List[str]:
    from backend.core.paths import paths
    from backend.database.models import Person

    # A stored name becomes a folder, so one that is not a single folder name
    # ("../archive") is never handed back for reuse.
    names = {name for (name,) in db.query(Person.name).all() if _is_one_folder(name)}
    if paths.faces_dir.is_dir():
        names.update(entry.name for entry in paths.faces_dir.iterdir()
                     if entry.is_dir() and not entry.name.startswith("."))
    return sorted(names)


def resolve_person_name(db, name: Optional[str], known: Optional[List[str]] = None) -> str:
    """
    The name to store for what somebody typed: an existing person's, if it is one.

    Existing spellings win even when the rule above would not produce them, so a
    person saved before the rule does not gain a second identity. Case is ignored
    because macOS and Windows would put "ana" and "Ana" in the same folder.
    Pass known_names(db) as known when resolving many.
    """
    typed = (name or "").strip()
    cleaned = clean_person_name(typed)
    if not cleaned:
        return ""
    if cleaned.lower() == "unknown":
        return "Unknown"

    # What creating a person stored before punctuation was kept: O'Brien is
    # already there as "OBrien".
    older = "".join(c for c in cleaned if c not in "'.").strip()

    if known is None:
        known = known_names(db)
    candidates = (typed, cleaned, older)
    for candidate in candidates:
        if candidate in known:
            return candidate
    for candidate in candidates:
        for existing in known:
            if existing.casefold() == candidate.casefold():
                return existing
    return cleaned
