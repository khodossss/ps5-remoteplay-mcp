"""Gamepad poses, the input format of a combo, and their validation.

A pose is the whole gamepad for a while: whatever it does not name is released.
"""

from __future__ import annotations

import math
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from .backend import Button, Side

MAX_POSES = 20
MAX_COMBO_MS = 10_000  # held as one input, so the same cap as a single hold
MIN_POSE_MS = 20  # shorter than about one 60 Hz game frame is easily missed

_D = math.sqrt(0.5)  # diagonals stay on the unit circle, as on a real stick
DIRECTIONS: dict[str, tuple[float, float]] = {
    "up": (0.0, -1.0),
    "up_right": (_D, -_D),
    "right": (1.0, 0.0),
    "down_right": (_D, _D),
    "down": (0.0, 1.0),
    "down_left": (-_D, _D),
    "left": (-1.0, 0.0),
    "up_left": (-_D, -_D),
}
Direction = Literal["up", "up_right", "right", "down_right", "down", "down_left", "left", "up_left"]
OPPOSITE = ({Button.UP, Button.DOWN}, {Button.LEFT, Button.RIGHT})
CENTER = (0.0, 0.0)

Axis = Annotated[float, Field(strict=True, ge=-1, le=1, allow_inf_nan=False)]


class StickPosition(BaseModel):
    """Either `direction` (with optional `strength`), or both `x` and `y`."""

    model_config = ConfigDict(extra="forbid")

    direction: Direction | None = None
    strength: Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)] | None = Field(
        None, description="With direction: 0 center .. 1 full tilt (default 1)."
    )
    x: Axis | None = Field(None, description="-1 left .. 1 right")
    y: Axis | None = Field(None, description="-1 up .. 1 down")

    @model_validator(mode="after")
    def _one_form(self) -> Self:
        by_direction = self.direction is not None and self.x is None and self.y is None
        by_axes = self.x is not None and self.y is not None and self.direction is None
        if not (by_direction or (by_axes and self.strength is None)):
            raise ValueError("give either direction (and strength), or both x and y")
        return self

    @property
    def point(self) -> tuple[float, float]:
        if self.direction is None:
            return (self.x, self.y)
        strength = 1.0 if self.strength is None else self.strength
        dx, dy = DIRECTIONS[self.direction]
        return (dx * strength, dy * strength)


class Pose(BaseModel):
    model_config = ConfigDict(extra="forbid")

    duration_ms: Annotated[int, Field(strict=True, ge=MIN_POSE_MS, le=MAX_COMBO_MS)]
    buttons: list[Button] = Field(
        [],
        description="All buttons down in this pose. l2/r2 are full presses (partial ones: only the trigger "
        "tool). Not allowed: ps, opposite d-pad directions.",
    )
    left_stick: StickPosition | None = None
    right_stick: StickPosition | None = None
    glide_ms: Annotated[int, Field(strict=True, ge=0, le=MAX_COMBO_MS)] = Field(
        0, description="Move the sticks here smoothly over this long (part of duration_ms); 0 = at once."
    )

    @model_validator(mode="after")
    def _possible(self) -> Self:
        if Button.PS in self.buttons:
            # The control center would open over the game and receive the rest of the combo.
            raise ValueError("ps is not allowed in a combo; use press")
        if any(pair <= set(self.buttons) for pair in OPPOSITE):
            raise ValueError("opposite d-pad directions cannot be held together")
        if self.glide_ms > self.duration_ms:
            raise ValueError("glide_ms must not exceed duration_ms")
        return self

    def stick(self, side: Side) -> tuple[float, float]:
        position = self.left_stick if side is Side.LEFT else self.right_stick
        return position.point if position else CENTER


Poses = Annotated[list[Pose], Field(min_length=1, max_length=MAX_POSES)]
_POSES = TypeAdapter(Poses)


def parse_poses(raw: object) -> tuple[Pose, ...]:
    """Validate everything before the first input; errors name the pose and the field."""
    try:
        poses = _POSES.validate_python(raw)
    except ValidationError as err:
        problems = (f"{'.'.join(map(str, ('poses', *e['loc'])))}: {e['msg']}" for e in err.errors())
        raise ValueError("; ".join(problems)) from None
    if total_ms(poses) > MAX_COMBO_MS:
        raise ValueError(f"a combo may last at most {MAX_COMBO_MS} ms, this one is {total_ms(poses)} ms")
    return tuple(poses)


def total_ms(poses: list[Pose] | tuple[Pose, ...]) -> int:
    return sum(p.duration_ms for p in poses)
