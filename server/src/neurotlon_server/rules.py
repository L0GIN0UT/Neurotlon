"""Rule settings of the disciplines (`PongRules`, `DartsRules`, `FootballRules` in openapi).

A discipline row stores `rules` as JSON; null means the defaults below. The tests compare the
defaults and bounds with `shared/openapi.yaml`.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from neurotlon_server.errors import ProblemError

SNAKE_MAX = 5  # five cones
DARTS_THROW_MAX = 2  # a throw scores 2, 1 or 0, in both parts


class _Rules(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PongRules(_Rules):
    points_to_win: int = Field(default=5, ge=3, le=21)
    sets: int = Field(default=1, ge=1, le=9)

    @field_validator("points_to_win", "sets")
    @classmethod
    def _odd(cls, value: int) -> int:
        if value % 2 == 0:
            raise ValueError("must be odd")
        return value


class DartsRules(_Rules):
    throws: int = Field(default=3, ge=1, le=10)


class FootballRules(_Rules):
    goal_balls: int = Field(default=3, ge=1, le=10)
    element_limit_s: int = Field(default=90, ge=30, le=300)


RULE_MODELS: dict[str, type[_Rules]] = {
    "darts": DartsRules,
    "football": FootballRules,
    "pong": PongRules,
}


def effective_rules(code: str, stored: dict[str, Any] | None) -> dict[str, Any]:
    """All rule fields of the discipline: stored values over the defaults.

    Stored keys that are no longer settings (football `single_sensor`, now set on the stand
    only) are ignored."""
    model = RULE_MODELS[code]
    known = {name: value for name, value in (stored or {}).items() if name in model.model_fields}
    return model.model_validate(known).model_dump()


def merge_rules(code: str, stored: dict[str, Any] | None, patch: dict[str, Any]) -> dict[str, Any]:
    """A partial update of the rules; unknown fields and bad values are `invalid_request`."""
    try:
        if not patch:
            raise ValueError("rules must name at least one field")
        merged = {**effective_rules(code, stored), **patch}
        return RULE_MODELS[code].model_validate(merged).model_dump()
    except (ValidationError, ValueError) as exc:
        # nothing submitted is echoed back: only names of known fields
        fields = (
            ", ".join(
                sorted(
                    {
                        "unknown field" if e["type"] == "extra_forbidden" else str(e["loc"][0])
                        for e in exc.errors()
                        if e["loc"]
                    }
                )
            )
            if isinstance(exc, ValidationError)
            else "rules"
        )
        raise ProblemError(
            422, "invalid_request", "Invalid request", f"Bad rules of {code}: {fields}"
        ) from exc


def default_limit(code: str, rules: dict[str, Any]) -> int | None:
    """Section points limit that follows from the rules; pong has no limit."""
    if code == "darts":
        return int(rules["throws"]) * DARTS_THROW_MAX
    if code == "football":
        return SNAKE_MAX + int(rules["goal_balls"])
    return None
