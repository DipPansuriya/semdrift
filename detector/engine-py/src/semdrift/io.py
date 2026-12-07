import json
import os
import tempfile
from pathlib import Path

from .models import Model, Trace


def reject_constant(value):
    raise ValueError(f"Nonfinite JSON constant: {value}")


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def read_json(text: str):
    return json.loads(text, parse_constant=reject_constant, object_pairs_hook=unique_keys)


def read_traces(path: Path, limit: int = 10000) -> list[Trace]:
    records = []
    with path.open() as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            if len(records) >= limit:
                raise ValueError(f"{path}: trace exceeds {limit} records")
            try:
                records.append(Trace.model_validate(read_json(line)))
            except ValueError as error:
                raise ValueError(f"{path}:{line_number}: invalid trace: {error}") from error
    if not records:
        raise ValueError(f"{path}: empty trace")
    return records


def write_model(path: Path, model: Model) -> None:
    write_text(path, model.model_dump_json(indent=2) + "\n")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
