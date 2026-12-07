import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from itertools import combinations
from typing import TypeAlias

import numpy as np
from rfc3339_validator import validate_rfc3339
from scipy.stats import fisher_exact, wasserstein_distance
from scipy.spatial.distance import jensenshannon

from .models import Check, Conditional, Config, FieldProfile, Invariant, Profile, Report, Trace


Scalar: TypeAlias = str | int | float | bool | None
Row: TypeAlias = dict[str, Scalar]
KINDS = ("missing", "null", "boolean", "number", "string")


def flatten(body: dict, prefix: str = "") -> Row:
    result: Row = {}
    for key, value in body.items():
        path = prefix + "/" + key.replace("~", "~0").replace("/", "~1")
        if isinstance(value, dict):
            if not value:
                raise ValueError(f"Empty objects are not supported: {path}")
            result.update(flatten(value, path))
        elif isinstance(value, list):
            raise ValueError(f"Arrays are not yet supported: {path}")
        elif value is None or isinstance(value, (str, bool)):
            result[path] = value
        elif isinstance(value, (int, float)):
            try:
                finite = math.isfinite(float(value))
            except OverflowError as error:
                raise ValueError(f"Unrepresentable number: {path}") from error
            if not finite:
                raise ValueError(f"Nonfinite number: {path}")
            result[path] = value
        else:
            raise ValueError(f"Unsupported JSON value: {path}")
    return result


def number(value: Scalar) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def kind(value: Scalar) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    return "number" if number(value) else "string"


def timestamp(value: Scalar) -> datetime | None:
    if not isinstance(value, str) or not validate_rfc3339(value.upper()):
        return None
    try:
        return datetime.fromisoformat(value.upper().replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def pattern(value: str) -> str:
    if value == "":
        return "empty"
    if timestamp(value) is not None:
        fraction = re.search(r"\.(\d+)", value)
        precision = f"fraction-{len(fraction[1])}" if fraction else "seconds"
        zone = "utc" if value.upper().endswith("Z") else "offset"
        return f"rfc3339:{zone}:{precision}"
    if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", value):
        return "iso-naive"
    if re.fullmatch(r"[+-]?\d+", value):
        return "integer-string"
    shape = re.sub(r"[A-Z]+", "A", value)
    shape = re.sub(r"[a-z]+", "a", shape)
    return "text:" + re.sub(r"\d+", "9", shape)


def rows_for(records: list[Trace], config: Config) -> list[Row]:
    if not records:
        raise ValueError("Trace is empty")
    if len(records) > config.max_records:
        raise ValueError("Trace exceeds max_records; explicitly partition the workload")
    if len({(record.service, record.operation) for record in records}) != 1:
        raise ValueError("A profile must contain exactly one service/operation boundary")
    rows = [flatten(record.body) for record in records]
    if len(set().union(*(row.keys() for row in rows))) > config.max_fields:
        raise ValueError("Trace exceeds max_fields")
    return rows


def trace_digest(records: list[Trace]) -> str:
    return hashlib.sha256("\n".join(record.model_dump_json() for record in records).encode()).hexdigest()


def summarize(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    array = np.asarray(values, dtype=float)
    result = {
        "min": float(array.min()), "max": float(array.max()),
        "mean": float(array.mean()), "std": float(array.std()),
        "q25": float(np.quantile(array, 0.25)), "median": float(np.median(array)),
        "q75": float(np.quantile(array, 0.75)),
    }
    if not all(math.isfinite(value) for value in result.values()):
        raise ValueError("Numeric summary overflow; rescale the input explicitly")
    return result


def field_profile(path: str, rows: list[Row], config: Config) -> FieldProfile:
    values = [row[path] for row in rows if path in row]
    kinds = Counter(kind(value) for value in values)
    kinds["missing"] = len(rows) - len(values)
    numbers = [float(value) for value in values if number(value)]
    strings = [value for value in values if isinstance(value, str)]
    categorical = [json.dumps(value) for value in values if isinstance(value, (str, bool))]
    counts = Counter(categorical)
    categories = dict(counts) if counts and len(counts) <= config.max_categories else None
    dates = [date for value in strings if (date := timestamp(value)) is not None]
    return FieldProfile(
        path=path, kinds=dict(kinds), null_rate=kinds["null"] / len(rows),
        empty_rate=strings.count("") / len(rows),
        numbers=numbers, numeric_summary=summarize(numbers),
        patterns=dict(Counter(pattern(value) for value in strings)), categories=categories,
        timestamps=[date.timestamp() for date in dates],
        clock_seconds=[date.hour * 3600 + date.minute * 60 + date.second + date.microsecond / 1e6 for date in dates],
    )


def parent(path: str) -> str:
    return path.rsplit("/", 1)[0]


def invariant_values(invariant: Invariant, row: Row) -> list[float] | None:
    if any(path not in row for path in invariant.paths):
        return None
    values = [row[path] for path in invariant.paths]
    if invariant.kind == "time_ordered":
        dates = [timestamp(value) for value in values]
        if any(date is None for date in dates):
            return None
        return [date.timestamp() for date in dates if date is not None]
    if not all(number(value) for value in values):
        return None
    return [float(value) for value in values]


def holds(invariant: Invariant, values: list[float]) -> bool:
    if invariant.kind == "sum":
        return math.isclose(values[0], values[1] + values[2], rel_tol=1e-8, abs_tol=1e-6)
    return values[0] <= values[1]


def infer_invariants(fields: list[FieldProfile], rows: list[Row], config: Config) -> list[Invariant]:
    numeric: dict[str, list[str]] = defaultdict(list)
    dates: dict[str, list[str]] = defaultdict(list)
    for field in fields:
        if len(field.numbers) == len(rows) and len(set(field.numbers)) > 1:
            numeric[parent(field.path)].append(field.path)
        if len(field.timestamps) == len(rows) and len(set(field.timestamps)) > 1:
            dates[parent(field.path)].append(field.path)
    proposals = []
    for paths in numeric.values():
        if len(paths) > 12:
            raise ValueError("Invariant discovery supports at most 12 numeric siblings per object")
        for target in paths:
            for left, right in combinations([path for path in paths if path != target], 2):
                proposals.append(Invariant(kind="sum", paths=[target, left, right], support=len(rows)))
        for low, high in (("lower_bound", "prediction"), ("prediction", "upper_bound")):
            prefix = parent(paths[0])
            pair = [prefix + "/" + low, prefix + "/" + high]
            if all(path in paths for path in pair):
                proposals.append(Invariant(kind="ordered", paths=pair, support=len(rows)))
    for paths in dates.values():
        for first, second in combinations(paths, 2):
            proposals.extend([
                Invariant(kind="time_ordered", paths=[first, second], support=len(rows)),
                Invariant(kind="time_ordered", paths=[second, first], support=len(rows)),
            ])
    inferred = []
    for proposal in proposals:
        values = [invariant_values(proposal, row) for row in rows]
        if len(values) >= config.min_samples and all(value is not None and holds(proposal, value) for value in values):
            inferred.append(proposal)
    return inferred


def infer_conditionals(fields: list[FieldProfile], rows: list[Row], config: Config) -> list[Conditional]:
    conditionals = []
    for category in fields:
        if not category.categories or not 2 <= len(category.categories) <= config.max_categories:
            continue
        for numeric in fields:
            if parent(category.path) != parent(numeric.path) or not numeric.numbers:
                continue
            groups: dict[str, list[float]] = defaultdict(list)
            for row in rows:
                value = row.get(numeric.path)
                label = row.get(category.path)
                if number(value) and isinstance(label, (str, bool)):
                    groups[json.dumps(label)].append(float(value))
            if len(groups) < 2 or min(map(len, groups.values())) < config.min_samples:
                continue
            combined = [value for group in groups.values() for value in group]
            overall = float(np.mean(combined))
            total = sum((value - overall) ** 2 for value in combined)
            between = sum(len(group) * (float(np.mean(group)) - overall) ** 2 for group in groups.values())
            eta = between / total if total else 0
            if eta >= config.min_conditional_eta_squared:
                conditionals.append(Conditional(
                    numeric_path=numeric.path, category_path=category.path,
                    eta_squared=eta, groups=dict(sorted(groups.items())),
                ))
    return conditionals


def fit_profile(records: list[Trace], config: Config | None = None) -> Profile:
    config = config or Config()
    rows = rows_for(records, config)
    if len(rows) < config.min_samples:
        raise ValueError(f"At least {config.min_samples} baseline samples are required")
    fields = [field_profile(path, rows, config) for path in sorted(set().union(*(row.keys() for row in rows)))]
    diagnostics = [
        f"Categorical values not retained for high-cardinality field {field.path}; format checks remain enabled"
        for field in fields if field.kinds.get("string", 0) and field.categories is None
    ]
    diagnostics.extend(
        f"Insufficient baseline numeric support at {field.path}"
        for field in fields if 0 < len(field.numbers) < config.min_samples
    )
    return Profile(
        service=records[0].service, operation=records[0].operation, samples=len(rows),
        trace_sha256=trace_digest(records), config=config, fields=fields,
        conditionals=infer_conditionals(fields, rows, config),
        invariants=infer_invariants(fields, rows, config), diagnostics=diagnostics,
    )


def numeric_check(
    before: list[float], after: list[float], paths: list[str], rule: str, config: Config,
    context: str | None = None,
) -> Check:
    baseline, candidate = np.asarray(before), np.asarray(after)
    points = np.sort(np.concatenate((baseline, candidate)))
    cdf_before = np.searchsorted(np.sort(baseline), points, side="right") / len(before)
    cdf_after = np.searchsorted(np.sort(candidate), points, side="right") / len(after)
    ks = float(np.max(np.abs(cdf_before - cdf_after)))
    # Triangle inequality + two one-sample DKW bounds; valid for ties, but conservative.
    weight = math.sqrt(len(before) * len(after)) / (math.sqrt(len(before)) + math.sqrt(len(after)))
    p_bound = min(1.0, 4 * math.exp(-2 * (weight * ks) ** 2))
    distance = float(wasserstein_distance(baseline, candidate))
    spread = float(np.quantile(baseline, 0.75) - np.quantile(baseline, 0.25))
    scale = spread or float(baseline.std()) or max(abs(float(np.median(baseline))), 1.0)
    normalized = distance / scale
    variance = float(baseline.var())
    ratio = float(candidate.var()) / variance if variance else None
    median = float(np.median(baseline))
    median_ratio = float(np.median(candidate)) / median if median else None
    extreme = median_ratio is not None and (abs(median_ratio) < 0.1 or abs(median_ratio) > 10)
    collapsed = ratio is not None and ratio < 0.25
    return Check(
        rule=rule, paths=paths, context=context,
        severity="high" if extreme or collapsed or rule == "conditional_numeric" else "medium",
        statistics={
            "ks": ks, "wasserstein": distance, "normalized_wasserstein": normalized,
            "variance_ratio": ratio, "median_ratio": median_ratio,
            "baseline_n": len(before), "candidate_n": len(after),
        },
        p_value=p_bound, p_value_method="dkw_union_bound",
        effect_pass=ks >= config.min_ks and normalized >= config.min_normalized_wasserstein,
    )


def rate_check(
    before: int, n_before: int, after: int, n_after: int, paths: list[str], rule: str,
    threshold: float, context: str, severity: str = "medium",
) -> Check:
    p = float(fisher_exact([[before, n_before - before], [after, n_after - after]]).pvalue)
    difference = abs(after / n_after - before / n_before)
    return Check(
        rule=rule, paths=paths, severity=severity, context=context,
        statistics={"baseline_rate": before / n_before, "candidate_rate": after / n_after, "rate_change": difference},
        p_value=p, p_value_method="fisher_exact", effect_pass=difference >= threshold,
    )


def categorical_checks(
    before: dict[str, int], after: dict[str, int], paths: list[str], rule: str, config: Config,
) -> list[Check]:
    n_before, n_after = sum(before.values()), sum(after.values())
    if not n_before or not n_after:
        return []
    # Test baseline-defined categories and one pooled unseen bucket, not post-hoc candidate labels.
    checks = [
        rate_check(count, n_before, after.get(label, 0), n_after, paths, rule, config.min_rate_change, label)
        for label, count in sorted(before.items())
    ]
    unseen = sum(count for label, count in after.items() if label not in before)
    checks.append(rate_check(0, n_before, unseen, n_after, paths, rule, config.min_rate_change, "unseen"))
    labels = sorted(before)
    divergence = float(jensenshannon(
        [before[label] for label in labels] + [0],
        [after.get(label, 0) for label in labels] + [unseen], base=2,
    ) ** 2)
    return [check.model_copy(update={"statistics": {**check.statistics, "js_divergence": divergence}}) for check in checks]


def score(profile: Profile, records: list[Trace]) -> Report:
    config = profile.config
    rows = rows_for(records, config)
    if (records[0].service, records[0].operation) != (profile.service, profile.operation):
        raise ValueError("Candidate boundary does not match the baseline profile")
    checks: list[Check] = []
    diagnostics = [note for note in profile.diagnostics if note.startswith("Insufficient")]
    if len(rows) < config.min_samples:
        diagnostics.append(f"Insufficient candidate support: {len(rows)} < {config.min_samples}")
    else:
        baseline = {field.path: field for field in profile.fields}
        paths = sorted(set(baseline) | set().union(*(row.keys() for row in rows)))
        for path in paths:
            after = field_profile(path, rows, config)
            before = baseline.get(path)
            kinds = before.kinds if before else {"missing": profile.samples}
            for label in KINDS:
                checks.append(rate_check(
                    kinds.get(label, 0), profile.samples, after.kinds.get(label, 0), len(rows),
                    [path], "presence_type_null_rate", config.min_rate_change, label, "high",
                ))
            if before is None:
                continue
            for rule, old, new in (
                ("numeric_distribution", before.numbers, after.numbers),
                ("timestamp_distribution", before.timestamps, after.timestamps),
                ("time_of_day_distribution", before.clock_seconds, after.clock_seconds),
            ):
                if len(old) >= config.min_samples:
                    if len(new) < config.min_samples:
                        diagnostics.append(f"Insufficient comparable samples for {rule} at {path}")
                    else:
                        checks.append(numeric_check(old, new, [path], rule, config))
            checks.extend(categorical_checks(before.patterns, after.patterns, [path], "string_pattern_rate", config))
            if before.categories:
                candidate_counts = Counter(
                    json.dumps(row[path]) for row in rows if path in row and isinstance(row[path], (str, bool))
                )
                checks.extend(categorical_checks(before.categories, candidate_counts, [path], "categorical_rate", config))
        for conditional in profile.conditionals:
            for label, old in conditional.groups.items():
                new = [
                    float(row[conditional.numeric_path]) for row in rows
                    if conditional.numeric_path in row and number(row[conditional.numeric_path])
                    and conditional.category_path in row and json.dumps(row[conditional.category_path]) == label
                ]
                if len(new) < config.min_samples:
                    diagnostics.append(f"Insufficient conditional support: {conditional.numeric_path} | {conditional.category_path}={label}")
                else:
                    checks.append(numeric_check(
                        old, new, [conditional.numeric_path, conditional.category_path],
                        "conditional_numeric", config, context=label,
                    ))
        for invariant in profile.invariants:
            values = [value for row in rows if (value := invariant_values(invariant, row)) is not None]
            if len(values) < config.min_samples:
                diagnostics.append(f"Insufficient invariant support: {invariant.paths}")
            else:
                violations = sum(not holds(invariant, value) for value in values)
                checks.append(rate_check(
                    0, invariant.support, violations, len(values), invariant.paths,
                    f"invariant_{invariant.kind}", config.min_invariant_violation_rate, invariant.kind, "high",
                ))
    ordered = sorted(range(len(checks)), key=lambda index: checks[index].p_value)
    running_adjusted = 0.0
    for rank, index in enumerate(ordered):
        check = checks[index]
        running_adjusted = max(running_adjusted, min(1.0, check.p_value * (len(checks) - rank)))
        checks[index] = check.model_copy(update={
            "adjusted_p_value": running_adjusted,
            "triggered": check.effect_pass and running_adjusted <= config.alpha,
        })
    findings = sorted(
        [check for check in checks if check.triggered],
        key=lambda check: (check.severity != "high", check.adjusted_p_value, check.rule, check.paths),
    )
    return Report(
        service=profile.service, operation=profile.operation, baseline_samples=profile.samples,
        candidate_samples=len(rows), baseline_sha256=profile.trace_sha256,
        candidate_sha256=trace_digest(records),
        status="drift" if findings else "inconclusive" if diagnostics else "no_drift",
        alpha=config.alpha, hypotheses_tested=len(checks), findings=findings, checks=checks,
        diagnostics=diagnostics,
    )
