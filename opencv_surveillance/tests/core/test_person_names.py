# Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""A typed name has to find the person it already belongs to, and stay in its folder."""

import pytest

from backend.core.paths import paths
from backend.core.person_names import clean_person_name, resolve_person_name
from backend.database import models


@pytest.mark.parametrize("typed, stored", [
    ("../../etc", "etc"),
    ("a/b\\c", "abc"),
    ("..", ""),
    (".hidden", "hidden"),
    ("Jose\u0301", "Jos\u00e9"),
])
def test_a_name_cannot_leave_or_hide_its_folder(typed, stored):
    assert clean_person_name(typed) == stored


@pytest.mark.parametrize("typed", ["O'Brien", "O\u2019Brien", "o'brien"])
def test_a_person_saved_without_the_apostrophe_is_found(db_session, typed):
    # Creating O'Brien used to store OBrien, so that is who is already there.
    (paths.faces_dir / "OBrien").mkdir(parents=True)

    assert resolve_person_name(db_session, typed) == "OBrien"


def test_the_exact_spelling_wins_over_the_older_one(db_session):
    for name in ("OBrien", "O'Brien"):
        (paths.faces_dir / name).mkdir(parents=True)

    assert resolve_person_name(db_session, "O'Brien") == "O'Brien"


@pytest.mark.parametrize("stored", ["../archive", "..", "a/b"])
def test_a_stored_name_that_is_not_one_folder_is_never_reused(db_session, stored):
    db_session.add(models.Person(name=stored, origin="user"))
    db_session.commit()
    assert resolve_person_name(db_session, stored) != stored
