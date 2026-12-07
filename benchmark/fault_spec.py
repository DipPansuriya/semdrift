import copy
import json
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator


class UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise ValueError("YAML object keys must be strings")
            if key in mapping:
                raise ValueError(f"Duplicate YAML key: {key}")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def load_catalog(text):
    for token in yaml.scan(text):
        if isinstance(token, (yaml.tokens.AnchorToken, yaml.tokens.AliasToken, yaml.tokens.TagToken)):
            raise ValueError("YAML aliases, anchors, and explicit tags are not allowed")
    data = yaml.load(text, Loader=UniqueKeyLoader)
    json.dumps(data, allow_nan=False)
    return data


def decode_pointer(pointer):
    return pointer[1:].replace("~1", "/").replace("~0", "~")


def load_faults(directory: Path):
    schema = json.loads((directory.parent / "schema/fault-catalog.schema.json").read_text())
    validator = Draft202012Validator(schema)
    faults = {}
    for path in sorted(directory.glob("*.yaml")):
        catalog = load_catalog(path.read_text())
        validator.validate(catalog)
        for fault in catalog["faults"]:
            for index, fixture in enumerate(fault["fixtures"]):
                if "base" in fixture:
                    templates = catalog.get("fixture_templates", {})
                    if fixture["base"] not in templates:
                        raise ValueError(f"Unknown fixture template: {fixture['base']}")
                    baseline = copy.deepcopy(templates[fixture["base"]])
                    candidate = copy.deepcopy(baseline)
                    candidate.update(copy.deepcopy(fixture["expected"]))
                    fault["fixtures"][index] = {
                        "name": fixture["name"], "baseline": baseline, "candidate": candidate,
                    }
            if fault["id"] in faults:
                raise ValueError(f"Duplicate fault ID: {fault['id']}")
            faults[fault["id"]] = fault
    if not faults:
        raise ValueError("No fault definitions found")
    return faults


def initial_faults(directory: Path):
    return {
        key: fault for key, fault in load_faults(directory).items()
        if int(key.rsplit("-", 1)[1]) <= (4 if fault["category"] == "temporal_format" else 2)
    }
