"""Metadata-only regression for the desktop/MCP fixed-profile API contract."""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import uuid
from pathlib import Path

from jsonschema import Draft202012Validator


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("obliqforge_bridge_contract", root / "src/mcp/bridge.py")
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    schema = json.loads((root / "api/v1.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    definitions = schema["$defs"]
    keys = ["cpu", "cuda", "cpu-roi-off-v1", "cuda-roi-off-v1"]
    cases = []
    for method in ("plan_pipeline", "reconstruct"):
        validator = bridge.VALIDATORS[method]
        native = Draft202012Validator({"$ref": f"#/$defs/{method}_request", "$defs": definitions})
        for key in keys:
            params = {"project_id": str(uuid.uuid4()), "profile": key, "fixture": "custom"}
            if method == "reconstruct":
                params["idempotency_key"] = str(uuid.uuid4())
            validator.validate(params)
            native.validate({"jsonrpc": "2.0", "id": 1, "method": method,
                             "params": {"api_version": 1, **params}})
            cases.append({"case": f"{method}/{key}", "passed": True})
        for patch in ({"profile": "unknown-roi"}, {"roi_policy": "disabled"}, {"estimate_roi": 0}):
            changed = {**params, **patch}
            assert list(validator.iter_errors(changed)), patch
            assert list(native.iter_errors({"jsonrpc": "2.0", "id": 1, "method": method,
                                            "params": {"api_version": 1, **changed}})), patch
            cases.append({"case": f"{method}/reject-{next(iter(patch))}", "passed": True})
    profile = {"key": "cuda-roi-off-v1", "profile_id": "fixture-profile", "profile_version": 1,
               "device": "cuda", "roi_policy": "disabled", "qualification_status": "candidate",
               "warnings": ["More background and resource use are possible."]}
    detail_validator = Draft202012Validator(definitions["profile_detail"])
    detail_validator.validate(profile)
    for field, value in (("qualification_status", "succeeded"), ("roi_policy", "automatic"), ("profile_version", "1")):
        changed = copy.deepcopy(profile)
        changed[field] = value
        assert list(detail_validator.iter_errors(changed)), field
    cases.append({"case": "qualification-is-distinct-from-task-success", "passed": True})
    plan_description = bridge.BY_NAME["plan_pipeline"].description
    assert "does not inspect" in plan_description
    report = {"schema_version": 1, "state": "passed", "cases": cases,
              "scope": "Static native/MCP schemas and tool descriptions; no renderer or manual UI claim"}
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(args.output / "report.json")


if __name__ == "__main__":
    main()
