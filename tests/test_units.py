import pytest

from src.units import normalize_unit, to_base


@pytest.mark.parametrize("spelling, expected", [
    ("גרם", ("g", 1)), ('ק"ג', ("g", 1000)), ("קילוגרם", ("g", 1000)),
    ('מ"ל', ("ml", 1)), ("מ'ל", ("ml", 1)), ("מיליליטר", ("ml", 1)), ("ליטר", ("ml", 1000)),
    ("יח'", ("unit", 1)), ("יח", ("unit", 1)), ("יחידות", ("unit", 1)),
    ("מטר", ("cm", 100)), ("מטרים", ("cm", 100)), ('ס"מ', ("cm", 1)),
    (" kg ", ("g", 1000)), ("L", ("ml", 1000)),
])
def test_every_spelling_seen_in_the_chains_files_is_normalized(spelling, expected):
    assert normalize_unit(spelling) == expected


def test_unknown_unit_is_none():
    assert normalize_unit("קרטון") is None
    assert normalize_unit(None) is None
    assert to_base(1, "קרטון") is None


def test_to_base_converts_amounts():
    assert to_base(1.5, "ליטר") == ("ml", 1500)
    assert to_base(340, "גרם") == ("g", 340)
