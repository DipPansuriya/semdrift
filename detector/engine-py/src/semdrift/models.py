from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Trace(Model):
    version: Literal["0.1"] = "0.1"
    service: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    status: Literal[200] = 200
    body: dict[str, JsonValue] = Field(min_length=1)


class Config(Model):
    ks_method: Literal["dkw_union_bound"] = "dkw_union_bound"
    min_samples: int = Field(default=50, ge=20)
    alpha: float = Field(default=0.01, gt=0, lt=1)
    min_ks: float = Field(default=0.15, gt=0, le=1)
    min_normalized_wasserstein: float = Field(default=0.20, gt=0)
    min_rate_change: float = Field(default=0.10, gt=0, le=1)
    min_invariant_violation_rate: float = Field(default=0.05, gt=0, le=1)
    min_conditional_eta_squared: float = Field(default=0.10, gt=0, le=1)
    max_categories: int = Field(default=20, ge=2, le=100)
    max_fields: int = Field(default=64, ge=1, le=256)
    max_records: int = Field(default=10000, ge=50, le=100000)


class FieldProfile(Model):
    path: str
    kinds: dict[str, int]
    null_rate: float
    empty_rate: float
    numbers: list[float]
    numeric_summary: dict[str, float]
    patterns: dict[str, int]
    categories: dict[str, int] | None
    timestamps: list[float]
    clock_seconds: list[float]


class Conditional(Model):
    numeric_path: str
    category_path: str
    eta_squared: float
    groups: dict[str, list[float]]


class Invariant(Model):
    kind: Literal["sum", "ordered", "time_ordered"]
    paths: list[str]
    support: int = Field(ge=1)

    @model_validator(mode="after")
    def valid_arity(self):
        size = 3 if self.kind == "sum" else 2
        if len(self.paths) != size or len(set(self.paths)) != size:
            raise ValueError("Invalid invariant paths")
        return self


class Profile(Model):
    version: Literal["0.1"] = "0.1"
    service: str
    operation: str
    samples: int = Field(ge=1)
    trace_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    config: Config
    fields: list[FieldProfile]
    conditionals: list[Conditional]
    invariants: list[Invariant]
    diagnostics: list[str]

    @model_validator(mode="after")
    def consistent_counts(self):
        if not self.fields or len({field.path for field in self.fields}) != len(self.fields):
            raise ValueError("Profiles must have unique, nonempty fields")
        for field in self.fields:
            if any(count < 0 for count in field.kinds.values()) or sum(field.kinds.values()) != self.samples:
                raise ValueError("Field counts must sum to the profile sample count")
            if len(field.numbers) != field.kinds.get("number", 0):
                raise ValueError("Numeric sample count does not match kind count")
        return self


class Check(Model):
    rule: str
    paths: list[str]
    severity: Literal["medium", "high"]
    statistics: dict[str, float | None]
    p_value: float = Field(ge=0, le=1)
    p_value_method: Literal["dkw_union_bound", "fisher_exact"]
    adjusted_p_value: float = Field(default=1, ge=0, le=1)
    effect_pass: bool
    triggered: bool = False
    context: str | None = None


class Report(Model):
    version: Literal["0.1"] = "0.1"
    service: str
    operation: str
    baseline_samples: int
    candidate_samples: int
    baseline_sha256: str
    candidate_sha256: str
    status: Literal["drift", "no_drift", "inconclusive"]
    correction: Literal["holm"] = "holm"
    alpha: float
    hypotheses_tested: int
    findings: list[Check]
    checks: list[Check]
    diagnostics: list[str]
