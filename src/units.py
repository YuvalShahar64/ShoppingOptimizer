"""
Units of measure. Chains spell units differently ("ק"ג" / "קילוגרם", "מ"ל" /
"מיליליטר"), so every spelling is normalized to a base unit per dimension:
grams for mass, milliliters for volume, centimeters for length, and "unit"
for items counted in packages.
"""
from typing import Optional, Tuple

GRAM = "g"
MILLILITER = "ml"
CENTIMETER = "cm"
UNIT = "unit"

# spelling -> (base unit, how many base units one of it is)
_SPELLINGS = {
    GRAM: [("גרם", 1), ("גר", 1), ("ג", 1), ("g", 1), ("gr", 1),
           ('ק"ג', 1000), ("קג", 1000), ("קילוגרם", 1000), ("קילו", 1000), ("kg", 1000)],
    MILLILITER: [('מ"ל', 1), ("מ'ל", 1), ("מל", 1), ("מיליליטר", 1), ("ml", 1),
                 ("ליטר", 1000), ("ל", 1000), ("l", 1000)],
    CENTIMETER: [('ס"מ', 1), ("סמ", 1), ("cm", 1),
                 ("מטר", 100), ("מטרים", 100), ("מ'", 100), ("m", 100)],
    UNIT: [("יח'", 1), ("יח", 1), ("יחידה", 1), ("יחידות", 1), ("unit", 1)],
}
_LOOKUP = {spelling: (base, factor) for base, items in _SPELLINGS.items() for spelling, factor in items}


def normalize_unit(spelling: Optional[str]) -> Optional[Tuple[str, float]]:
    """Returns (base unit, base units per one of `spelling`), or None if unknown."""
    if spelling is None:
        return None
    return _LOOKUP.get(spelling.strip().lower())


def to_base(amount: float, spelling: str) -> Optional[Tuple[str, float]]:
    """Converts e.g. (1.5, "ליטר") to ("ml", 1500.0), or None if the unit is unknown."""
    unit = normalize_unit(spelling)
    if unit is None:
        return None
    base, factor = unit
    return base, amount * factor
