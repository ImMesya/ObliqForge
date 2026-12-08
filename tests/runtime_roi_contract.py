"""Narrow live-worker ROI/profile and feature-count contracts; no worker restart.

The historical-profile and legacy-cache inputs are explicitly seeded test metadata,
not claims of a completed historical reconstruction. Only owned app databases are
written; COLMAP databases and original photographs are never changed.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import json
import shutil
import sqlite3
import traceback
import uuid
from pathlib import Path

from runtime_failures import blank_png, db_read, digest, read, rpc, save, terminal, utc


def identity_hash(value):
    """These signatures contain strings/integers only, matching Qt compact JSON."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def job_data(project, job):
    with db_read(project / "obliqforge.sqlite") as connection:
        row = connection.execute("SELECT data FROM jobs WHERE id=?", (job,)).fetchone()
    assert row, "Owned job is absent"
    return json.loads(row[0])


async def events(runtime, project_id, job_id):
    result, cursor = [], 0
    while True:
        page = await rpc(runtime, "job_events", {"project_id": project_id, "job_id": job_id,
                                                "after": cursor, "limit": 100})
        result.extend(page["events"])
        if not page["events"]:
            return result
        cursor = page["next_cursor"]


class Suite:
    def __init__(self, args):
        self.args = args
        self.config = read(args.runtime / "config.json")
        self.config_sha = digest(args.runtime / "config.json")
        self.id = str(uuid.uuid4())
        self.fixture = args.fixtures / ("runtime-roi-" + self.id)
        self.fixture.mkdir()
        self.report = {"schema_version": 1, "state": "running", "started_utc": utc(),
                       "scope": "Actual API profile/idempotency/retry and small SIFT/matching contracts; no dense reconstruction",
                       "seeded_evidence": "Historical profile and legacy cache metadata are test fixtures, not actual old runs",
                       "runtime": str(args.runtime), "config_sha256": self.config_sha,
                       "test_script_sha256": digest(Path(__file__)), "fixture": str(self.fixture), "cases": []}
        self.active = []
        self.originals = {}
        self.persist()

    def persist(self):
        save(self.args.output / "report.json", self.report)

    def passed(self, name, evidence):
        self.report["cases"].append({"name": name, "state": "passed", "evidence": evidence})
        self.persist()
        print(name + ": passed", flush=True)

    async def project(self, label):
        path = self.args.projects / ("ROI " + label + " " + self.id)
        value = await rpc(self.args.runtime, "create_project", {
            "path": str(path), "name": "ROI contract " + label, "idempotency_key": str(uuid.uuid4())})
        return path, value["project_id"]

    async def run(self, project_id, method, params):
        handle = await rpc(self.args.runtime, method, {"project_id": project_id, **params})
        self.active.append((project_id, handle["job_id"]))
        status = await terminal(self.args.runtime, project_id, handle["job_id"], timeout=180)
        self.active.remove((project_id, handle["job_id"]))
        return status

    async def reconstruct(self, project_id, profile, **extra):
        return await self.run(project_id, "reconstruct", {
            "profile": profile, "fixture": "custom", "idempotency_key": str(uuid.uuid4()), **extra})

    async def imported(self, project_id, path):
        status = await self.run(project_id, "import_photos", {
            "paths": [str(path)], "idempotency_key": str(uuid.uuid4())})
        assert status["state"] == "succeeded", status
        assert status["result"]["imported"] == 3, status
        return status

    async def profile_contract(self):
        path, project = await self.project("identity")
        capabilities = await rpc(self.args.runtime, "get_capabilities")
        save(self.args.output / "capabilities.json", capabilities)
        plans = {}
        for device in ("cpu", "cuda"):
            for key in (device, device + "-roi-off-v1"):
                assert key in capabilities["profiles"]
                plan = await rpc(self.args.runtime, "plan_pipeline", {
                    "project_id": project, "profile": key, "fixture": "custom"})
                detail = plan["profile_detail"]
                assert detail["key"] == key
                assert detail["profile_sha256"] == self.config["profiles"][key]["sha256"]
                if key == device:
                    assert plan["roi_policy"] == "legacy-auto"
                    assert detail["qualification_status"] == "legacy_known_failure"
                    assert detail["warnings"]
                else:
                    assert plan["roi_policy"] == "disabled"
                    assert detail["profile_id"] == key and detail["profile_version"] == 1
                    assert detail["effective_roi_parameters"] == {
                        "DensifyPointCloud": {"crop-to-roi": 0, "estimate-roi": 0},
                        "ReconstructMesh": {"crop-to-roi": 0, "integrate-only-roi": 0}}
                assert not plan["starts_computation"]
                plans[key] = plan
        save(self.args.output / "plans.json", plans)
        key = str(uuid.uuid4())
        status = await self.reconstruct(project, "cpu-roi-off-v1", idempotency_key=key)
        assert status["state"] == "failed" and "three imported photos" in status["error"]
        duplicate = await rpc(self.args.runtime, "reconstruct", {
            "project_id": project, "profile": "cpu-roi-off-v1", "fixture": "custom", "idempotency_key": key})
        assert duplicate["job_id"] == status["job_id"]
        conflict = await rpc(self.args.runtime, "reconstruct", {
            "project_id": project, "profile": "cpu", "fixture": "custom", "idempotency_key": key}, error=True)
        assert conflict["code"] == -32009, conflict
        self.passed("profile_identity_and_idempotency", {"project": str(path), "job": status,
                    "duplicate": duplicate, "changed_profile_conflict": conflict,
                    "plans": str(self.args.output / "plans.json")})
        return path, project, status

    async def pinned_retry(self, path, project, current_status):
        source_id = str(uuid.uuid4())
        source_dir = path / "jobs" / source_id
        source_dir.mkdir()
        configured = self.config["profiles"]["cpu-roi-off-v1"]
        historical = read(configured["path"])
        historical["test_prior_revision_marker"] = "Seeded prior immutable revision; algorithm parameters unchanged"
        historical_path = source_dir / "profile.json"
        save(historical_path, historical)
        binding = {"path": historical_path.as_posix(), "sha256": digest(historical_path)}
        assert binding["sha256"] != configured["sha256"]
        source = copy.deepcopy(job_data(path, current_status["job_id"]))
        source.update(job_id=source_id, created_utc=utc(), updated_utc=utc(), state="failed",
                      error="Seeded historical task metadata; no prior engine execution", profile_binding=binding)
        source["profile_detail"]["profile_sha256"] = binding["sha256"]
        source.pop("profile_source", None)
        source["resume_from"] = ""
        save(source_dir / "seeded-job.json", source)
        # This is ObliqForge's app database in a newly created test project.
        with sqlite3.connect(path / "obliqforge.sqlite", timeout=10) as connection:
            connection.execute("INSERT INTO jobs(id,created,state,data) VALUES(?,?,?,?)",
                               (source_id, source["created_utc"], "failed", json.dumps(source)))
        status = await self.run(project, "retry_job", {"job_id": source_id, "resume": False,
                                                       "idempotency_key": str(uuid.uuid4())})
        persisted = job_data(path, status["job_id"])
        executed = self.assert_no_features(path, status)
        assert persisted["profile_binding"] == binding
        assert persisted["profile_source"] == source_id and persisted["resume_from"] == ""
        retry_dir = path / "jobs" / status["job_id"]
        assert digest(retry_dir / "profile.json") == binding["sha256"]
        provenance = read(retry_dir / "provenance.json")
        assert provenance["profile_sha256"] == binding["sha256"]
        assert digest(historical_path) == binding["sha256"]
        assert digest(self.args.runtime / "config.json") == self.config_sha
        self.passed("retry_without_cache_preserves_seeded_original_binding", {
            "evidence_kind": "seeded prior task metadata, actual retry API and persisted result",
            "seed": str(source_dir / "seeded-job.json"), "current_registry_binding": configured,
            "original_binding": binding, "actual_retry": persisted, "terminal": status,
            "actual_provenance": provenance, "actual_sift": executed["stages"][0],
            "snapshot_sha256": digest(retry_dir / "profile.json")})

    def prepare_report(self, path, status):
        return read(path / "jobs" / status["job_id"] / "prepare-report.json")

    def assert_no_features(self, path, status):
        assert status["state"] == "failed", status
        assert status["result"]["failure"]["code"] == "NO_FEATURES", status
        report = self.prepare_report(path, status)
        counts = report["feature_counts"]
        assert counts["complete"] and counts["reported_images"] == counts["input_images"] == counts["empty_images"] == 3
        assert counts["total_features"] == 0
        assert report["failure"]["code"] == "NO_FEATURES"
        assert [s["stage"] for s in report["stages"]] == ["sift"]
        assert report["stages"][0]["state"] == "completed" and not report["stages"][0].get("reused", False)
        assert not (path / "jobs" / status["job_id"] / "dense-report.json").exists()
        return report

    async def blank_and_cache(self):
        blank = self.fixture / "blank"
        blank.mkdir()
        for index, color in enumerate(((48, 80, 112), (128, 160, 192), (192, 64, 144))):
            blank_png(blank / f"blank_{index}.png", color)
        path, project = await self.project("blank")
        await self.imported(project, blank)
        legacy = await self.reconstruct(project, "cpu")
        legacy_report = self.assert_no_features(path, legacy)
        legacy_provenance = read(path / "jobs" / legacy["job_id"] / "provenance.json")
        assert legacy_provenance["pipeline_revision"] == "1B-checkpoints-v1"
        new = await self.reconstruct(project, "cpu-roi-off-v1")
        new_report = self.assert_no_features(path, new)
        new_provenance = read(path / "jobs" / new["job_id"] / "provenance.json")
        assert new_provenance["pipeline_revision"] == "1B1-roi-checkpoints-v1"
        assert new_provenance["profile_contract"]["roi_policy"] == "disabled"
        assert identity_hash(legacy_provenance) != identity_hash(new_provenance)
        self.passed("actual_allblank_typed_failure_before_matching", {
            "project": str(path), "fixture_sha256": {p.name: digest(p) for p in blank.iterdir()},
            "legacy_job": legacy, "new_job": new,
            "legacy_features": legacy_report["feature_counts"], "new_features": new_report["feature_counts"],
            "legacy_provenance": legacy_provenance, "new_provenance": new_provenance})
        checkpoint = path / "jobs" / new["job_id"] / "checkpoints" / "prepare-999-seeded-legacy"
        checkpoint.mkdir(parents=True)
        save(checkpoint / "snapshot.json", {"schema_version": 1, "phase": "prepare", "stage": "sift",
             "key": identity_hash(legacy_provenance), "source_job_id": legacy["job_id"],
             "files": {}, "report": legacy_report,
             "test_fixture": "Seeded legacy key from real failed blank provenance; no reusable output data"})
        retry = await self.run(project, "retry_job", {"job_id": new["job_id"], "resume": True,
                                                      "idempotency_key": str(uuid.uuid4())})
        retry_report = self.assert_no_features(path, retry)
        replay = await events(self.args.runtime, project, retry["job_id"])
        rejected = [e for e in replay if e["type"] == "checkpoint.rejected"]
        assert any(e["payload"]["checkpoint"] == checkpoint.name and
                   "inputs/profile changed" in e["payload"]["reason"] for e in rejected), replay
        assert not any(e["type"] == "checkpoint.restored" for e in replay)
        save(self.args.output / "checkpoint-events.json", {"events": replay})
        self.passed("seeded_legacy_cache_key_rejected_and_sift_reran", {
            "evidence_kind": "seeded incompatible cache metadata; real runtime rejection and fresh SIFT execution",
            "snapshot": str(checkpoint / "snapshot.json"), "rejections": rejected,
            "retry_job": retry, "fresh_sift": retry_report["stages"][0],
            "events": str(self.args.output / "checkpoint-events.json")})
        return path, project, new

    async def mixed(self):
        mixed = self.fixture / "mixed"
        mixed.mkdir()
        blank_png(mixed / "blank.png", (24, 64, 112))
        sources = sorted(p for p in self.args.real_photos.iterdir() if p.suffix.lower() in {".png", ".jpg", ".jpeg"})[:2]
        assert len(sources) == 2
        for index, source in enumerate(sources):
            self.originals[str(source)] = digest(source)
            shutil.copyfile(source, mixed / (f"real_{index}" + source.suffix))
        path, project = await self.project("mixed")
        await self.imported(project, mixed)
        status = await self.reconstruct(project, "cpu-roi-off-v1")
        report = self.prepare_report(path, status)
        counts = report["feature_counts"]
        assert counts["complete"] and counts["reported_images"] == counts["input_images"] == 3
        assert counts["empty_images"] == 1 and counts["total_features"] > 0, counts
        assert report.get("failure", {}).get("code") != "NO_FEATURES"
        matching = [s for s in report["stages"] if s["stage"] == "matching"]
        assert len(matching) == 1 and matching[0]["state"] == "completed", report
        assert status["state"] == "failed", "Two feature-bearing images must not qualify a three-camera reconstruction"
        assert not (path / "jobs" / status["job_id"] / "dense-report.json").exists()
        assert all(digest(p) == value for p, value in self.originals.items())
        self.passed("actual_mixed_blank_continues_through_matching", {
            "project": str(path), "job": status, "features": counts, "matching": matching[0],
            "originals_unchanged_sha256": self.originals,
            "reason_for_small_fixture": "Exactly two feature-bearing images plus one blank permits matching but cannot reach three registered cameras or dense reconstruction"})

    async def execute(self):
        try:
            await self.profile_contract()
            path, project, status = await self.blank_and_cache()
            await self.pinned_retry(path, project, status)
            await self.mixed()
            assert digest(self.args.runtime / "config.json") == self.config_sha
            self.report["state"] = "passed"
        except BaseException as error:
            self.report.update(state="failed", error=str(error), traceback=traceback.format_exc())
            raise
        finally:
            for project, job in self.active:
                try:
                    await rpc(self.args.runtime, "cancel_job", {"project_id": project, "job_id": job})
                    await terminal(self.args.runtime, project, job)
                except Exception as error:
                    self.report.setdefault("cleanup_errors", []).append(str(error))
            self.report["finished_utc"] = utc()
            self.persist()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--projects", required=True, type=Path)
    parser.add_argument("--fixtures", required=True, type=Path)
    parser.add_argument("--real-photos", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    for name in vars(args):
        setattr(args, name, getattr(args, name).resolve())
    args.output.mkdir(parents=True, exist_ok=False)
    asyncio.run(Suite(args).execute())
    print(args.output / "report.json", flush=True)


if __name__ == "__main__":
    main()
