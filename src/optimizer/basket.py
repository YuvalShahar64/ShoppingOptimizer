"""
A shopping-list line. The user knows how products are sold, so each line is
written the way it's bought online:

- weighed:  produce and other items sold by weight, in kilos, in steps of
            optimizer.weighed_step_kg (0.5 kg), e.g. tomatoes 1.5 kg.
- packaged: a pack size and a number of packs, e.g. milk 1 L x 2.
- counted:  a number of packages of an item sold per package, e.g. eggs
            (a carton of 12) x 2. The package size is part of which item it is.

Every line may name a brand. Without one, any brand serves the line, including
the chains' own store brands; with one, only that brand does.
"""
import math
from typing import Annotated, Literal, Optional, Tuple, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.config import settings
from src.units import UNIT, normalize_unit

_LINE = ConfigDict(extra="forbid")


class WeighedLine(BaseModel):
    model_config = _LINE

    kind: Literal["weighed"] = "weighed"
    item: str = Field(min_length=1)
    brand: Optional[str] = Field(default=None, min_length=1)
    kg: float = Field(gt=0)

    @field_validator("kg")
    @classmethod
    def _in_steps(cls, kg: float) -> float:
        step = settings.optimizer.weighed_step_kg
        steps = kg / step
        if not math.isclose(steps, round(steps), abs_tol=1e-9):
            raise ValueError(f"weighed items are sold in steps of {step} kg; got {kg} kg")
        return kg

    @property
    def grams(self) -> float:
        return self.kg * 1000


class PackagedLine(BaseModel):
    model_config = _LINE

    kind: Literal["packaged"] = "packaged"
    item: str = Field(min_length=1)
    brand: Optional[str] = Field(default=None, min_length=1)
    pack_size: float = Field(gt=0)
    unit: str
    count: int = Field(ge=1)

    @field_validator("unit")
    @classmethod
    def _measurable_unit(cls, unit: str) -> str:
        normalized = normalize_unit(unit)
        if normalized is None:
            raise ValueError(f"unknown unit {unit!r}")
        if normalized[0] == UNIT:
            raise ValueError("items sold per package are counted lines, not packaged lines")
        return unit

    @property
    def target(self) -> Tuple[str, float]:
        """The total amount wanted, in base units: (base unit, amount)."""
        base, factor = normalize_unit(self.unit)
        return base, self.pack_size * factor * self.count


class CountedLine(BaseModel):
    model_config = _LINE

    kind: Literal["counted"] = "counted"
    item: str = Field(min_length=1)
    brand: Optional[str] = Field(default=None, min_length=1)
    count: int = Field(ge=1)


BasketLine = Annotated[Union[WeighedLine, PackagedLine, CountedLine], Field(discriminator="kind")]
