"""Validate actual persisted artifact metadata against the public list_artifacts DTO.

Read-only SQLite access mirrors Worker::list_artifacts field additions; no worker,
model loading, reconstruction or database mutations are performed.
"""
import argparse
import copy
import hashlib
import json
import sqlite3
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]


def run(database, output):
    output.mkdir(parents=True, exist_ok=False)
    raw_schema = (ROOT / "api/v1.schema.json").read_bytes()
    schema = json.loads(raw_schema)
    validator = Draft202012Validator({"$ref": "#/$defs/list_artifacts_result", "$defs": schema["$defs"]})
    with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute("SELECT id,state,data FROM artifacts ORDER BY rowid DESC LIMIT 100").fetchall()
    records = []
    for identifier, state, data in rows:
        record = json.loads(data)
        record.update(artifact_id=identifier, state=state, integrity="checked_on_open")
        records.append(record)
    result = {"api_version": 1, "artifacts": records}
    (output / "list-artifacts-metadata.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    validator.validate(result)
    qualified = [record for record in records if isinstance(record.get("quality"), dict)]
    assert qualified, "This regression needs an actual persisted record with structured quality"
    bad = copy.deepcopy(result)
    bad["artifacts"][0]["undeclared_field"] = True
    assert not validator.is_valid(bad), "Artifact records must remain closed"
    record_validator = Draft202012Validator({"$ref": "#/$defs/artifact_record", "$defs": schema["$defs"]})
    bad_quality = copy.deepcopy(qualified[0])
    bad_quality["quality"]["normal_fidelity"] = {"status": "silently_qualified"}
    assert not record_validator.is_valid(bad_quality), "Quality must use the structured schema"
    report = {"schema_version": 1, "state": "passed", "scope": "actual local persisted records; read-only SQLite, exact worker DTO additions",
              "database": str(database.resolve()), "schema_sha256": hashlib.sha256(raw_schema).hexdigest(),
              "checked_records": len(records), "records_with_quality": len(qualified),
              "quality_artifact_ids": [record["artifact_id"] for record in qualified],
              "checks": ["real_list_artifacts_result", "unknown_record_fields_rejected", "invalid_quality_status_rejected"],
              "native_counts_added_to_schema": False}
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(output / "report.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.database, args.output)
