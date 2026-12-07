"""Offline reference mutation executor, not a live traffic injector."""

import copy
import hashlib
import json
import math
import re
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from jsonschema import Draft202012Validator

from .fault_spec import decode_pointer


SCHEMA = json.loads((Path(__file__).parent / "schema/fault-catalog.schema.json").read_text())
VALIDATOR = Draft202012Validator({"$ref": "#/$defs/mutation", "$defs": SCHEMA["$defs"]})


def scalar(value):
    return value is None or isinstance(value, (str, bool, int, float))


def same_scalar(left, right):
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    return left == right


def apply_mutations(body: dict, mutations: list[dict]) -> dict:
    if not mutations:
        raise ValueError("Mutation plan is empty")
    json.dumps(body, allow_nan=False)
    writes = {}
    for mutation in mutations:
        VALIDATOR.validate(mutation)
        key = decode_pointer(mutation["path"])
        if key in writes:
            raise ValueError(f"Conflicting writes: {key}")
        if key not in body or not scalar(body[key]):
            raise ValueError(f"Missing or nonscalar mutation operand: {key}")
        original = body[key]
        op = mutation["op"]
        if op in {"scale", "offset", "affine", "round", "clip"}:
            if isinstance(original, bool) or not isinstance(original, (int, float)):
                raise ValueError(f"Expected numeric operand: {key}")
            value = Decimal(str(original))
            if op == "scale":
                result = value * Decimal(str(mutation["factor"]))
            elif op == "offset":
                result = value + Decimal(str(mutation["value"]))
            elif op == "affine":
                result = value * Decimal(str(mutation["factor"])) + Decimal(str(mutation["offset"]))
            elif op == "round":
                result = value.quantize(Decimal(10) ** -mutation["decimals"], rounding=ROUND_HALF_UP)
            else:
                if mutation["minimum"] > mutation["maximum"]:
                    raise ValueError("Inverted clip bounds")
                result = min(max(value, Decimal(str(mutation["minimum"]))), Decimal(str(mutation["maximum"])))
            value = int(result) if result == result.to_integral_value() else float(result)
            if not math.isfinite(value):
                raise ValueError("Nonfinite mutation result")
        elif op == "set":
            value = mutation["value"]
        elif op == "sampled_set":
            source = body.get(decode_pointer(mutation["key"]))
            if not isinstance(source, str):
                raise ValueError("Sampling key must be a string")
            digest = hashlib.sha256(f"semdrift-sample-v1|{mutation['salt']}|{source}".encode()).hexdigest()
            selected = int(digest[:13], 16) / 2**52 < mutation["probability"]
            value = mutation["value"] if selected else original
        elif op == "copy":
            source = decode_pointer(mutation["from"])
            if source not in body or not scalar(body[source]):
                raise ValueError(f"Missing or nonscalar copy source: {source}")
            value = body[source]
        elif op == "map_values":
            sources = []
            value = original
            for mapping in mutation["mappings"]:
                if any(same_scalar(mapping["from"], source) for source in sources):
                    raise ValueError("Repeated mapping source")
                sources.append(mapping["from"])
                if same_scalar(original, mapping["from"]):
                    value = mapping["to"]
        else:
            if not isinstance(original, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", original):
                raise ValueError("Expected UTC second-precision timestamp")
            date = datetime.fromisoformat(original)
            if op == "truncate_timestamp":
                precision = mutation["precision"]
                value = date.replace(
                    hour=0 if precision == "day" else date.hour,
                    minute=0 if precision in {"day", "hour"} else date.minute, second=0,
                ).isoformat().replace("+00:00", "Z")
            elif op == "shift_timestamp":
                value = (date + timedelta(seconds=mutation["seconds"])).isoformat().replace("+00:00", "Z")
            elif mutation["format"] == "unix_ms_string":
                value = str(int(date.timestamp()) * 1000)
            elif mutation["format"] == "date_only":
                value = original[:10]
            elif mutation["format"] == "fixed_offset":
                offset = mutation["offset_minutes"]
                value = original[:-1] + f"{'+' if offset >= 0 else '-'}{abs(offset)//60:02}:{abs(offset)%60:02}"
            else:
                value = (date + timedelta(minutes=mutation["offset_minutes"])).strftime("%Y-%m-%dT%H:%M:%S")
        writes[key] = value
    result = copy.deepcopy(body)
    result.update(writes)
    json.dumps(result, allow_nan=False)
    return result
