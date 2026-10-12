"""Job-search preferences: the single job_preference row (spec section 3 and 4.1, plan D4).

Pure model only; reading the YAML file happens outside core.
"""

from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
    model_validator,
)

RemotePreference = Literal["any", "remote", "hybrid", "onsite"]
SalaryPeriod = Literal["hour", "month", "year"]
# Fields a user may turn into hard filters; preferred_domains only ever affects ranking.
HardFilter = Literal[
    "title_keywords",
    "exclude_keywords",
    "locations",
    "remote_preference",
    "min_salary",
    "exclude_companies",
]

Word = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    for value in values:
        if value.casefold() in seen:
            raise ValueError(f"{value!r} appears more than once")
        seen.add(value.casefold())
    return values


Words = Annotated[list[Word], AfterValidator(_unique)]


class MinSalary(BaseModel):
    """A floor such as TWD 60000 per month. Parsing posting salary text comes later."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    amount: StrictInt = Field(ge=0, le=2_147_483_647)  # PostgreSQL integer
    currency: str = Field(pattern=r"^[A-Z]{3}$", description="ISO 4217 code, e.g. TWD")
    period: SalaryPeriod


class JobPreference(BaseModel):
    """Where the search is heading. ``hard_filters`` names the fields that exclude postings;
    every other field only affects ranking."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    title_keywords: Words = Field(default_factory=list)
    exclude_keywords: Words = Field(default_factory=list)
    locations: Words = Field(default_factory=list)
    remote_preference: RemotePreference = "any"
    min_salary: MinSalary | None = None
    exclude_companies: Words = Field(default_factory=list)
    preferred_domains: Words = Field(default_factory=list)
    hard_filters: list[HardFilter] = Field(default_factory=list)

    @model_validator(mode="after")
    def _hard_filters_have_values(self) -> "JobPreference":
        problems = []
        if len(set(self.hard_filters)) != len(self.hard_filters):
            problems.append("hard_filters lists a field more than once")
        for name in self.hard_filters:
            value = getattr(self, name)
            if value in (None, [], "any"):
                problems.append(f"hard filter {name!r} is set but {name} has no value")
        if problems:
            raise ValueError("; ".join(problems))
        return self


def preference_diff(old: JobPreference, new: JobPreference) -> list[str]:
    """Human-readable ``field: old -> new`` lines for every field that differs."""
    before, after = old.model_dump(mode="json"), new.model_dump(mode="json")
    return [
        f"{name}: {before[name]!r} -> {after[name]!r}"
        for name in JobPreference.model_fields
        if before[name] != after[name]
    ]
