"""Actual Stage 3B cache isolation and a dedicated portable-copy corruption test.

Requires a coordinated worker window. Uses the existing worker only; never
starts/stops a worker or mutates an original artifact. Every output is new.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

from lod_runtime import ACTIVE, ROOT, Run
from processing_3a_route import write

OPERATIONS = ("lod_optimize", "unwrap_uv", "bake_textures", "export_asset")
DEFAULT_BASELINE = ROOT / ".local/tests-3B/worker-fixture-93df8cda-46ac-414f-a1d7-8f659302b0fb/report.json"


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def readonly_db(project):
    return sqlite3.connect((Path(project) / "obliqforge.sqlite").resolve().as_uri() + "?mode=ro", uri=True)


def registered_copy_anchor(project, artifact_id):
    """Read expected hashes from the original DB receipt, not untrusted disk JSON."""
    project = Path(project).resolve()
    with readonly_db(project) as db:
        row = db.execute("SELECT state,data FROM artifacts WHERE id=?", (artifact_id,)).fetchone()
    assert row and row[0] == "ready", (artifact_id, row)
    receipt = json.loads(row[1])
    directory = (project / "artifacts" / artifact_id).resolve(strict=True)
    assert Path(receipt["directory"]).resolve(strict=True) == directory
    assert sha(directory / "manifest.json") == receipt["manifest_sha256"]
    manifest = read(directory / "manifest.json")
    assert manifest["artifact_id"] == artifact_id
    assert manifest["job_id"] == receipt["job_id"]
    inventory = {"manifest.json": receipt["manifest_sha256"], **manifest["files"]}
    assert "manifest.json" not in manifest["files"]
    if receipt.get("inventory"):
        assert receipt["inventory"]["files"] == manifest["files"]
    for relative, expected in inventory.items():
        target = (directory / relative).resolve(strict=True)
        assert target.is_relative_to(directory) and target.is_file()
        assert sha(target) == expected, (artifact_id, relative)
    return {"directory": str(directory), "receipt": receipt, "manifest": manifest, "hashes": inventory}


def recheck(anchor):
    directory = Path(anchor["directory"])
    for relative, expected in anchor["hashes"].items():
        assert sha(directory / relative) == expected, (directory, relative)


def compact_children(project, report):
    children = {}
    assembly = []
    for stage in report["stages"]:
        if "lod_index" not in stage:
            assembly.append({key: stage[key] for key in ("stage", "state", "elapsed_ms", "exit_code") if key in stage})
            continue
        index, operation = stage["lod_index"], stage["stage"]
        assert operation in OPERATIONS and stage["state"] == "succeeded"
        path = Path(project) / "jobs" / stage["job_id"] / "processing-report.json"
        child = read(path)
        cache = stage["result"].get("cache_hit", False)
        assert isinstance(cache, bool) and child.get("cache_hit", False) == cache
        assert child["state"] == "completed" and child["operation"] == operation
        artifact_id = stage["result"]["artifact_id"]
        assert child["artifact_id"] == artifact_id
        native = child.get("stages", [])
        if cache:
            assert not native, (index, operation, "Cached stage executed backend", native)
        else:
            expected = [operation, "validate_export"] if operation == "export_asset" else [operation]
            assert [item["stage"] for item in native] == expected, native
            assert all(item["state"] == "completed" for item in native), native
        key = (index, operation)
        assert key not in children
        children[key] = dict(lod_index=index, operation=operation, job_id=stage["job_id"],
            artifact_id=artifact_id, cache_hit=cache, elapsed_ms=stage["elapsed_ms"],
            computation_key=child["computation_key"], source_artifact_id=child["source_artifact_id"],
            parameters=child["parameters"], execution_policy=child.get("execution_policy"),
            backend_stages=[dict(stage=item["stage"], elapsed_ms=item.get("elapsed_ms")) for item in native],
            report_path=str(path), report_sha256=sha(path))
    return children, assembly


class Campaign:
    def __init__(self, args):
        self.args = args
        self.run = Run(args.runtime, args.output)
        self.owned_verification_requests = []
        self.run.report.update(schema_version=1, cases=[], scope="Actual common worker cache-dependency tests and one isolated copied LOD-set corruption; no reconstruction, remesh or worker restart")
        self.baseline = read(args.baseline_report)
        assert self.baseline["state"] == "passed"
        self.seed = self.baseline["fixture_seed"]
        self.project = Path(self.seed["project_path"]).resolve(strict=True)
        assert self.project.name.startswith("analytic-"), "Only the labelled analytic source is allowed"
        self.project_id = self.seed["project_id"]
        self.request = copy.deepcopy(self.baseline["lod_request"])
        assert self.request["project_id"] == self.project_id
        assert [v["target_triangles"] for v in self.request["parameters"]["levels"]] == [600, 300, 150]
        assert [v["texture_resolution"] for v in self.request["parameters"]["levels"]] == [256, 256, 256]
        baseline_step = next(step for step in reversed(self.baseline["steps"]) if step["operation"] == "lod_generate")
        self.original_id = baseline_step["artifact_id"]
        self.original_report_path = self.project / "jobs" / baseline_step["accepted"]["job_id"] / "lod-report.json"
        self.original_report = read(self.original_report_path)
        assert self.original_report["state"] == "completed" and not self.original_report.get("cache_hit", False)
        self.original_children, _ = compact_children(self.project, self.original_report)
        assert len(self.original_children) == 12
        config = read(Path(args.runtime) / "config.json")
        assert config["processing"]["script_sha256"] == self.original_report["binding"]["script_sha256"], "The fixture cache campaign needs the original pinned processing package"
        assert config["processing"]["blender"] == self.original_report["binding"]["blender"]
        protected = {self.original_id, self.request["source_artifact_id"], self.original_report["high_artifact_id"]}
        protected.update(child["artifact_id"] for child in self.original_children.values())
        self.anchors = {key: registered_copy_anchor(self.project, key) for key in sorted(protected)}
        self.run.report.update(baseline_report=str(args.baseline_report.resolve()), baseline_report_sha256=sha(args.baseline_report),
            source_project=str(self.project), project_id=self.project_id, original_lod_set=self.original_id,
            original_parent_report=str(self.original_report_path), original_parent_report_sha256=sha(self.original_report_path),
            protected_inputs={key: {"manifest_sha256": value["receipt"]["manifest_sha256"], "files": len(value["hashes"])} for key, value in self.anchors.items()},
            processing_binding=self.original_report["binding"])
        self.run.save()

    def case(self, name, parameters, fresh):
        request = copy.deepcopy(self.request)
        request.update(parameters=parameters, idempotency_key="3b-cache-" + name + "-" + str(uuid.uuid4()))
        artifact = self.run.step("lod_generate", request)
        step = self.run.report["steps"][-1]
        path = self.project / "jobs" / step["accepted"]["job_id"] / "lod-report.json"
        parent = read(path)
        anchor = registered_copy_anchor(self.project, artifact["artifact_id"])
        assert artifact["manifest_sha256"] == anchor["receipt"]["manifest_sha256"]
        children, assembly = compact_children(self.project, parent)
        if name == "identical":
            assert parent["cache_hit"] is True and not children and not assembly
            assert artifact["artifact_id"] == self.original_id
        else:
            assert not parent.get("cache_hit", False) and artifact["artifact_id"] != self.original_id
            assert set(children) == set(self.original_children)
            assert [item["stage"] for item in assembly] == ["validate_lod_bundle", "package_lod_bundle"]
            assert all(item["state"] == "completed" for item in assembly)
            for key, child in children.items():
                original = self.original_children[key]
                assert child["job_id"] != original["job_id"], "Cache reuse still has a new child receipt"
                assert child["cache_hit"] is (key not in fresh), (name, key, child)
                assert (child["artifact_id"] != original["artifact_id"]) is (key in fresh), (name, key, child)
                assert (child["computation_key"] != original["computation_key"]) is (key in fresh)
        manifest = anchor["manifest"]
        assert manifest["members"][0] == self.anchors[self.original_id]["manifest"]["members"][0]
        assert manifest["source_manifest_sha256"] == self.anchors[self.original_id]["manifest"]["source_manifest_sha256"]
        member_checks = []
        for level in manifest["lods"]["levels"]:
            base_level = self.anchors[self.original_id]["manifest"]["lods"]["levels"][level["index"]]
            member_checks.append(dict(index=level["index"], artifact_id=level["artifact_id"],
                source_manifest_sha256=level["source_manifest_sha256"], actual_triangles=level["actual_triangles"],
                texture_resolution=level["texture_resolution"], same_source_artifact=level["artifact_id"] == base_level["artifact_id"],
                file_inventory=level["files"]))
            if level["index"] and name != "identical":
                assert level["artifact_id"] == children[(level["index"], "export_asset")]["artifact_id"]
            for entry in level["files"]:
                assert anchor["hashes"][entry["path"]] == entry["sha256"]
        record = dict(name=name, state="passed", job_id=step["accepted"]["job_id"], artifact_id=artifact["artifact_id"],
            parent_cache_hit=parent.get("cache_hit", False), parent_report=str(path), parent_report_sha256=sha(path),
            parameters=parameters, child_records=list(children.values()), assembly_records=assembly,
            cached_child_count=sum(child["cache_hit"] for child in children.values()),
            fresh_child_count=sum(not child["cache_hit"] for child in children.values()),
            manifest_sha256=anchor["receipt"]["manifest_sha256"], checked_payload_files=len(anchor["hashes"]), members=member_checks)
        self.run.report["cases"].append(record)
        self.run.save()
        print(json.dumps({"case": name, "state": "passed", "fresh_children": record["fresh_child_count"]}), flush=True)

    def cache_cases(self):
        self.run.call("open_project", {"path": str(self.project)})
        base = copy.deepcopy(self.request["parameters"])
        self.case("identical", copy.deepcopy(base), set())
        changed = copy.deepcopy(base); changed["levels"][1]["target_triangles"] = 280
        self.case("lod2-budget", changed, {(2, op) for op in OPERATIONS})
        changed = copy.deepcopy(base); changed["levels"][1]["texture_resolution"] = 512
        self.case("lod2-map-resolution", changed, {(2, op) for op in OPERATIONS[1:]})
        changed = copy.deepcopy(base); changed["switching"]["thresholds"] = [.55, .27, .11]
        self.case("switching-only", changed, set())
        changed = copy.deepcopy(base); changed["export"]["format"] = "glb"
        self.case("format-only", changed, {(level, "export_asset") for level in (1, 2, 3)})

    def seed_corruption_copy(self):
        """Only write a new database before the application knows this project."""
        source = self.anchors[self.original_id]
        root = self.args.project_root.resolve(strict=True)
        config = read(self.run.runtime / "config.json")
        assert any(root.is_relative_to(Path(value).resolve()) for value in config["write_roots"])
        project = root / ("lod-corruption-" + str(uuid.uuid4()))
        assert not project.exists(); project.mkdir()
        for name in ("artifacts", "jobs", "photos"):
            (project / name).mkdir()
        project_id = str(uuid.uuid4()); timestamp = now()
        write(project / "project.json", dict(schema_version=1, project_id=project_id,
            name="Stage3B dedicated copied LOD-set integrity negative", created_utc=timestamp, units="unknown"))
        target = project / "artifacts" / self.original_id
        shutil.copytree(source["directory"], target)
        assert all(sha(target / name) == digest for name, digest in source["hashes"].items())
        manifest = source["manifest"]; job_id = manifest["job_id"]
        job = dict(job_id=job_id, project_id=project_id, type="fixture_seed", kind="fixture_seed", state="succeeded",
            created_utc=timestamp, updated_utc=timestamp, artifact_id=self.original_id,
            scope="Byte-exact portable analytic LOD-set copy with original publication SHA/inventory anchors; no new geometry computation")
        (project / "jobs" / job_id).mkdir(); write(project / "jobs" / job_id / "job.json", job)
        receipt = copy.deepcopy(source["receipt"]); receipt["directory"] = str(target)
        assert receipt["manifest_sha256"] == sha(target / "manifest.json")
        with sqlite3.connect(project / "obliqforge.sqlite") as db:
            db.executescript("""CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE photos(hash TEXT PRIMARY KEY,data TEXT NOT NULL);
CREATE TABLE jobs(id TEXT PRIMARY KEY,created TEXT NOT NULL,state TEXT NOT NULL,data TEXT NOT NULL);
CREATE TABLE requests(key TEXT PRIMARY KEY,signature TEXT NOT NULL,result TEXT NOT NULL);
CREATE TABLE artifacts(id TEXT PRIMARY KEY,state TEXT NOT NULL,data TEXT NOT NULL);
CREATE TABLE events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,timestamp TEXT NOT NULL,type TEXT NOT NULL,job_id TEXT NOT NULL,payload TEXT NOT NULL);""")
            db.executemany("INSERT INTO metadata VALUES(?,?)", [("project_id", project_id), ("schema_version", "1")])
            db.execute("INSERT INTO jobs VALUES(?,?,?,?)", (job_id, timestamp, "succeeded", json.dumps(job)))
            db.execute("INSERT INTO artifacts VALUES(?,?,?)", (self.original_id, "ready", json.dumps(receipt)))
        record = dict(project_id=project_id, project_path=str(project), artifact_id=self.original_id,
            historical_job_id=job_id, manifest_sha256=receipt["manifest_sha256"], seeded_before_registration=True)
        write(self.run.output / "corruption-copy-seed.json", record)
        self.run.report["corruption_copy"] = record; self.run.save()
        return project, record

    def verify_copy(self, record):
        accepted = self.run.call("verify_artifact", dict(project_id=record["project_id"], artifact_id=record["artifact_id"],
            idempotency_key="3b-integrity-" + str(uuid.uuid4())))
        self.owned_verification_requests.append(dict(project_id=record["project_id"], job_id=accepted["job_id"]))
        self.run.report["verification_requests"] = self.owned_verification_requests
        self.run.save()
        final = self.run.monitor(record["project_id"], accepted["job_id"], timeout=180)
        assert final["state"] == "succeeded", final
        return dict(job_id=accepted["job_id"], integrity=final["result"]["integrity"])

    def corrupt_case(self):
        project, record = self.seed_corruption_copy()
        self.run.call("open_project", {"path": str(project)})
        before = self.verify_copy(record)
        assert before["integrity"]["state"] == "passed" and before["integrity"]["effective_usability"] is True
        self.run.call("artifact_info", dict(project_id=record["project_id"], artifact_id=record["artifact_id"]))
        anchor = self.anchors[self.original_id]
        relative = anchor["manifest"]["lods"]["levels"][2]["display"]["material"]["normal"]
        directory = (project / "artifacts" / self.original_id).resolve(strict=True)
        target = (directory / relative).resolve(strict=True)
        assert target.is_relative_to(directory) and not target.is_relative_to(self.project)
        before_sha = sha(target); assert before_sha == anchor["hashes"][relative]
        shutil.copy2(target, self.run.output / "dedicated-member-before.bin")
        offset = min(128, target.stat().st_size - 1)
        with target.open("r+b") as stream:
            stream.seek(offset); byte = stream.read(1); assert byte
            stream.seek(offset); stream.write(bytes([byte[0] ^ 1])); stream.flush(); os.fsync(stream.fileno())
        after_sha = sha(target); assert after_sha != before_sha
        after = self.verify_copy(record)
        integrity = after["integrity"]
        assert integrity["state"] == "corrupt" and integrity["effective_usability"] is False
        assert any(row.get("path") == relative and row.get("state") == "corrupt" for row in integrity["checked_files"]), integrity
        request = self.run.output / "blocked-artifact-info-request.json"
        write(request, dict(project_id=record["project_id"], artifact_id=record["artifact_id"]))
        done = subprocess.run([str(self.run.cli), "--runtime", str(self.run.runtime), "artifact_info", "--params-file", str(request), "--json"],
            capture_output=True, encoding="utf-8", timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)
        (self.run.output / "blocked-artifact-info.stdout.json").write_text(done.stdout, encoding="utf-8")
        (self.run.output / "blocked-artifact-info.stderr.log").write_text(done.stderr, encoding="utf-8")
        error = json.loads(done.stdout)
        assert done.returncode == 1 and "ARTIFACT_INTEGRITY_BLOCKED" in error["error"]["message"], error
        with readonly_db(project) as db:
            historical = db.execute("SELECT state,data FROM artifacts WHERE id=?", (self.original_id,)).fetchone()
            assert historical[0] == "ready" and json.loads(historical[1])["manifest_sha256"] == record["manifest_sha256"]
            assert db.execute("SELECT state FROM jobs WHERE id=?", (record["historical_job_id"],)).fetchone()[0] == "succeeded"
            latest = json.loads(db.execute("SELECT data FROM artifact_integrity WHERE artifact_id=?", (self.original_id,)).fetchone()[0])
            assert latest["effective_usability"] is False
        assert sha(directory / "manifest.json") == record["manifest_sha256"]
        assert all(sha(directory / path) == digest for path, digest in anchor["hashes"].items() if path != relative)
        recheck(anchor)
        self.run.report["cases"].append(dict(name="copied-lod-member-corruption", state="passed", seed=record,
            member=relative, flipped_offset=offset, original_sha256=before_sha, changed_sha256=after_sha,
            before=before, after=after, access_error=error, historical_ready_and_succeeded_preserved=True,
            original_source_unchanged=True, only_dedicated_member_changed=True))
        self.run.report["desktop_corrupt"] = record; self.run.save()

    def cleanup_own_requests(self):
        """Request cancellation only for job IDs submitted by this test instance."""
        requests = list(getattr(self, "owned_verification_requests", []))
        for step in self.run.report["steps"]:
            accepted = step.get("accepted", {}); job_id = accepted.get("job_id")
            if not job_id:
                continue
            requests.append(dict(project_id=step["params"]["project_id"], job_id=job_id))
        for params in requests:
            status = self.run.call("job_status", params)
            if status["state"] in ACTIVE:
                self.run.call("cancel_job", params)
                status = self.run.monitor(params["project_id"], params["job_id"], timeout=180)
                assert status["state"] not in ACTIVE, status


def main(args):
    assert args.run_authorized, "Pass --run-authorized only in the coordinated worker window"
    campaign = Campaign.__new__(Campaign)
    try:
        campaign.__init__(args)
        campaign.cache_cases()
        campaign.corrupt_case()
        for anchor in campaign.anchors.values():
            recheck(anchor)
        campaign.run.report.update(state="passed", original_inputs_unchanged=True)
    except Exception as error:
        if hasattr(campaign, "run"):
            campaign.run.report.update(state="failed", error=repr(error))
            try:
                campaign.cleanup_own_requests()
            except Exception as cleanup:
                campaign.run.report["cleanup_error"] = repr(cleanup)
        raise
    finally:
        if hasattr(campaign, "run"):
            campaign.run.report["finished_utc"] = now(); campaign.run.save()
            print(campaign.run.output / "report.json", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline-report", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--project-root", type=Path, default=ROOT / ".local/projects-3B")
    parser.add_argument("--run-authorized", action="store_true")
    main(parser.parse_args())
