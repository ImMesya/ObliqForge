"""Isolated native-worker failure acceptance; preserves inputs and restores the main worker."""
from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import time
import traceback
import uuid
import zlib
from contextlib import closing
from pathlib import Path

from jsonschema import Draft202012Validator
from websockets.asyncio.client import connect

from runtime_recovery import HeldProcess


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def db_read(path):
    return closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=10))


def blank_png(path, color):
    """Create a distinct valid constant-color image with no scene features."""
    def chunk(kind, value):
        return struct.pack(">I", len(value)) + kind + value + struct.pack(">I", zlib.crc32(kind + value) & 0xFFFFFFFF)
    size = 512
    pixels = (b"\0" + bytes(color) * size) * size
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
    path.write_bytes(data + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


async def rpc(runtime, method, params=None, *, error=False):
    discovery = read(runtime / "discovery.json")
    token = Path(discovery["token_file"]).read_text(encoding="utf-8").strip()
    async with connect(discovery["url"], additional_headers={"Authorization": "Bearer " + token},
                       proxy=None, compression=None, max_size=8 * 1024 * 1024) as socket:
        request_id = str(uuid.uuid4())
        await socket.send(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method,
                                     "params": {"api_version": 1, **(params or {})}}))
        response = json.loads(await asyncio.wait_for(socket.recv(), 90))
    assert response.get("id") == request_id, "Response id mismatch"
    assert ("error" if error else "result") in response, response
    return response["error" if error else "result"]


async def terminal(runtime, project, job, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = await rpc(runtime, "job_status", {"project_id": project, "job_id": job})
        if value["state"] not in {"queued", "running", "cancel_requested"}:
            assert not value.get("processes"), "A terminal job still owns a native process"
            return value
        await asyncio.sleep(.25)
    raise TimeoutError("Job did not reach a terminal state")


class WorkerProcess:
    def __init__(self, executable, config, logs, label):
        self.executable, self.config, self.logs, self.label = executable, config, logs, label
        self.runtime = Path(read(config)["runtime_dir"])
        self.process = None
        self.held = None
        self.streams = []

    async def start(self):
        assert self.process is None
        self.streams = [(self.logs / (self.label + ".stdout.log")).open("xb"),
                        (self.logs / (self.label + ".stderr.log")).open("xb")]
        self.process = subprocess.Popen([str(self.executable), "--config", str(self.config)],
                                        cwd=self.executable.parent, stdout=self.streams[0], stderr=self.streams[1],
                                        creationflags=subprocess.CREATE_NO_WINDOW)
        self.held = HeldProcess(self.process.pid, executable=self.executable)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"Worker {self.label} exited {self.process.returncode}; see preserved stderr")
            try:
                if read(self.runtime / "discovery.json")["pid"] == self.process.pid:
                    await rpc(self.runtime, "get_capabilities")
                    return self.held.info
            except (OSError, ValueError, KeyError, AssertionError):
                pass
            except Exception:
                # A stale discovery file or a listener still starting is retried.
                pass
            await asyncio.sleep(.2)
        raise TimeoutError(f"Worker {self.label} did not become ready")

    def stop(self):
        if self.held:
            if not self.held.stopped(0):
                self.held.kill()
                assert self.held.stopped(15000), "Owned test worker did not stop"
            self.held.close()
            self.held = None
        if self.process:
            self.process.wait(timeout=15)
            self.process = None
        for stream in self.streams:
            stream.close()
        self.streams = []

    def detach(self):
        """Keep the restored main worker alive; release only our observation handles."""
        if self.held:
            self.held.close()
            self.held = None
        for stream in self.streams:
            stream.close()
        self.streams = []
        self.process = None


class Suite:
    def __init__(self, args):
        self.args = args
        self.base = read(args.runtime / "config.json")
        self.config_hash = digest(args.runtime / "config.json")
        self.source_manifest = read(args.artifact / "manifest.json")
        self.source_manifest_hash = digest(args.artifact / "manifest.json")
        self.report = {"schema_version": 1, "state": "running", "started_utc": utc(),
                       "scope": "Actual isolated native worker; deliberate failures, not reconstruction accuracy qualification",
                       "worker_sha256": digest(args.worker), "main_config_sha256": self.config_hash,
                       "cli_sha256": digest(args.cli),
                       "test_script_sha256": digest(Path(__file__)),
                       "output": str(args.output), "cases": [], "source_artifact": str(args.artifact)}
        self.photos = args.output / "photos"
        self.photos.mkdir()
        for index, color in enumerate(((48, 80, 112), (128, 160, 192), (192, 64, 144)), 1):
            blank_png(self.photos / f"blank_{index}.png", color)
        self.report["fixture"] = {"kind": "three distinct valid constant-color PNGs", "dimensions": [512, 512],
                                  "files": {p.name: digest(p) for p in self.photos.iterdir()}}
        self.persist()

    def persist(self):
        save(self.args.output / "report.json", self.report)

    async def case(self, name, test):
        start = time.monotonic()
        try:
            details = await test()
            value = {"name": name, "state": "passed", **(details or {})}
        except Exception as error:
            value = {"name": name, "state": "failed", "error": repr(error), "traceback": traceback.format_exc()}
        value["elapsed_seconds"] = time.monotonic() - start
        self.report["cases"].append(value)
        self.persist()
        print(json.dumps({"case": name, "state": value["state"], "error": value.get("error")}), flush=True)

    def config(self, name, *, missing=False, low_disk=False):
        folder = self.args.output / name
        folder.mkdir()
        runtime, projects, staging = (folder / part for part in ("runtime", "projects", "staging"))
        for path in (runtime, projects, staging):
            path.mkdir()
        profile = copy.deepcopy(read(self.base["profiles"]["cpu"]["path"]))
        if missing:
            profile["tools"]["colmap"]["path"] = str(folder / "intentionally-absent" / "colmap.exe")
            assert not Path(profile["tools"]["colmap"]["path"]).exists()
        profile_path = folder / "profile.json"
        save(profile_path, profile)
        config = copy.deepcopy(self.base)
        config.update(runtime_dir=str(runtime), staging_root=str(staging), read_roots=[str(self.photos)],
                      write_roots=[str(projects)], profiles={"cpu": {"path": str(profile_path), "sha256": digest(profile_path)}},
                      qualification_1a={})
        if low_disk:
            config["minimum_free_bytes"] = 2 ** 60
        config_path = runtime / "config.json"
        save(config_path, config)
        return WorkerProcess(self.args.worker, config_path, folder, "worker"), projects

    async def project(self, runtime, projects, name):
        path = projects / name
        value = await rpc(runtime, "create_project", {"path": str(path), "name": name,
                                                      "idempotency_key": str(uuid.uuid4())})
        return value["project_id"], path

    async def imported_project(self, runtime, projects, name):
        project, path = await self.project(runtime, projects, name)
        accepted = await rpc(runtime, "import_photos", {"project_id": project, "paths": [str(self.photos)],
                                                        "idempotency_key": str(uuid.uuid4())})
        final = await terminal(runtime, project, accepted["job_id"])
        assert final["state"] == "succeeded" and final["result"]["imported"] == 3, final
        return project, path

    async def cli(self, runtime, method, params, expected_exit, wait=False):
        prefix = self.args.output / ("cli-" + str(uuid.uuid4()))
        request_file = prefix.with_suffix(".request.json")
        save(request_file, params)
        command = [str(self.args.cli), "--runtime", str(runtime), method, "--params-file", str(request_file),
                   "--json", "--timeout", "10000"]
        if wait:
            command.append("--wait")
        done = await asyncio.to_thread(subprocess.run, command, capture_output=True, timeout=60,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
        prefix.with_suffix(".stdout.log").write_bytes(done.stdout)
        prefix.with_suffix(".stderr.log").write_bytes(done.stderr)
        assert done.returncode == expected_exit, {"expected": expected_exit, "actual": done.returncode,
                                                  "stderr": done.stderr.decode("utf-8", errors="replace")}
        return {"argv": command, "exit_code": done.returncode, "stdout": str(prefix.with_suffix(".stdout.log")),
                "stderr": str(prefix.with_suffix(".stderr.log"))}

    async def acl(self, runtime):
        token_path = Path(read(runtime / "discovery.json")["token_file"])
        assert token_path.resolve().is_relative_to(runtime.resolve())
        paths = [runtime, token_path, runtime / "discovery.json"]
        evidence = []
        for path in paths:
            quoted = str(path).replace("'", "''")
            script = f"""$a=Get-Acl -LiteralPath '{quoted}'; $u=[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value;
$r=@($a.Access | ForEach-Object {{[ordered]@{{sid=$_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value;type=$_.AccessControlType.ToString();rights=$_.FileSystemRights.ToString();mask=[int]$_.FileSystemRights;inherited=$_.IsInherited}}}});
[ordered]@{{current_user_sid=$u;owner=$a.GetOwner([System.Security.Principal.SecurityIdentifier]).Value;protected=$a.AreAccessRulesProtected;rules=$r}} | ConvertTo-Json -Depth 5 -Compress"""
            done = subprocess.run(["pwsh", "-NoProfile", "-Command", script], capture_output=True,
                                  text=True, encoding="utf-8", timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
            assert done.returncode == 0, done.stderr
            value = json.loads(done.stdout)
            assert value["protected"], value
            allowed = {value["current_user_sid"], "S-1-5-18"}
            assert value["rules"] and all(rule["sid"] in allowed and rule["type"] == "Allow" and not rule["inherited"]
                                          for rule in value["rules"]), value
            assert any(rule["sid"] == value["current_user_sid"] and rule["mask"] & 0x1F01FF == 0x1F01FF
                       for rule in value["rules"]), value
            evidence.append({"path": str(path), **value})
        return {"evidence": evidence, "token_contents_recorded": False}

    async def lost_response(self, runtime, projects):
        project, path = await self.project(runtime, projects, "Lost response")
        key = str(uuid.uuid4())
        params = {"project_id": project, "paths": [str(self.photos)], "idempotency_key": key}
        discovery = read(runtime / "discovery.json")
        token = Path(discovery["token_file"]).read_text().strip()
        async with connect(discovery["url"], additional_headers={"Authorization": "Bearer " + token},
                           proxy=None, compression=None) as socket:
            await socket.send(json.dumps({"jsonrpc": "2.0", "id": "discarded-response", "method": "import_photos",
                                          "params": {"api_version": 1, **params}}))
            # Deliberately close without calling recv. Dispatch belongs to the worker.
            await socket.close()
        deadline = time.monotonic() + 15
        registered = None
        while time.monotonic() < deadline:
            with db_read(path / "obliqforge.sqlite") as db:
                row = db.execute("SELECT result FROM requests WHERE key=?", (key,)).fetchone()
            if row:
                registered = json.loads(row[0])
                break
            await asyncio.sleep(.1)
        assert registered, "Disconnected request was not durably registered before reconnect"
        repeated = await rpc(runtime, "import_photos", params)
        assert repeated["job_id"] == registered["job_id"], "Reconnect created another job"
        final = await terminal(runtime, project, repeated["job_id"])
        assert final["state"] == "succeeded" and final["result"]["imported"] == 3, final
        with db_read(path / "obliqforge.sqlite") as db:
            count = db.execute("SELECT count(*) FROM jobs").fetchone()[0]
        assert count == 1
        return {"project_id": project, "project": str(path), "job_id": repeated["job_id"],
                "response_read_before_disconnect": False, "registration_observed_before_reconnect": registered,
                "job_count": count, "final_status": final}

    async def engine_failure(self, runtime, projects):
        project, path = await self.imported_project(runtime, projects, "Blank scene engine failure")
        accepted = await rpc(runtime, "reconstruct", {"project_id": project, "profile": "cpu", "fixture": "custom",
                                                      "idempotency_key": str(uuid.uuid4())})
        final = await terminal(runtime, project, accepted["job_id"])
        assert final["state"] == "failed" and final.get("error"), final
        stages = [stage for phase in final["reports"] for stage in phase["report"].get("stages", [])]
        sift = next((stage for stage in stages if stage.get("stage") == "sift" and stage.get("state") == "completed"), None)
        assert sift, stages
        feature_counts = [int(value) for value in re.findall(r"Features:\s+(\d+)", (Path(sift["cwd"]) / sift["log"]).read_text(encoding="utf-8"))]
        assert feature_counts == [0, 0, 0], feature_counts
        failed = [stage for stage in stages if stage.get("stage") in {"matching", "mapper"}
                  and stage.get("state") == "failed" and stage.get("exit_code") not in (None, 0)]
        assert failed, "Expected a real matching/mapper nonzero exit propagated to failed job"
        logs = await rpc(runtime, "job_logs", {"project_id": project, "job_id": accepted["job_id"], "limit": 65536})
        assert logs["logs"], "Native failure did not preserve logs"
        assert not (await rpc(runtime, "list_artifacts", {"project_id": project}))["artifacts"]
        cli = await self.cli(runtime, "job_status", {"project_id": project, "job_id": accepted["job_id"]}, 4, wait=True)
        return {"fixture_validated_by_import": True, "photos": 3, "project": str(path),
                "feature_counts": feature_counts, "failure_stage": failed[-1]["stage"],
                "native_exit_code": failed[-1]["exit_code"], "native_exit_code_hex": f"0x{failed[-1]['exit_code'] & 0xFFFFFFFF:08X}",
                "scope": "Real backend failure propagation on degenerate images; not graceful handling inside COLMAP or a successful SfM",
                "final_status": final, "logs": logs, "published_artifacts": 0, "cli_failed_wait": cli}

    def verify_source(self):
        assert digest(self.args.artifact / "manifest.json") == self.source_manifest_hash
        for relative, expected in self.source_manifest["files"].items():
            path = (self.args.artifact / relative).resolve()
            assert path.is_relative_to(self.args.artifact.resolve())
            assert digest(path) == expected, "Source artifact was changed: " + relative

    async def tamper(self, worker, projects):
        runtime = worker.runtime
        project, path = await self.project(runtime, projects, "Copied artifact integrity")
        self.verify_source()
        artifact = self.source_manifest["artifact_id"]
        job_id = self.source_manifest["job_id"]
        target = path / "artifacts" / artifact
        target.mkdir()
        for relative in [*self.source_manifest["files"], "manifest.json"]:
            source = (self.args.artifact / relative).resolve()
            destination = target / relative
            assert source.is_relative_to(self.args.artifact.resolve()) and destination.resolve().is_relative_to(target.resolve())
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        job = {"job_id": job_id, "project_id": project, "type": "reconstruct", "kind": "reconstruct",
               "state": "succeeded", "created_utc": utc(), "updated_utc": utc(), "finished_utc": utc(),
               "params": self.source_manifest["parameters"], "resume_from": "", "progress": {"stage": "completed", "percent": None},
               "artifact_id": artifact, "result": {"artifact_id": artifact}}
        publication = {"artifact_id": artifact, "job_id": job_id, "pending": str(path / "artifacts" / (".pending-" + artifact)),
                       "directory": str(target), "manifest_sha256": self.source_manifest_hash}
        with closing(sqlite3.connect(path / "obliqforge.sqlite", timeout=10)) as db:
            with db:
                db.execute("INSERT INTO jobs VALUES(?,?,?,?)", (job_id, job["created_utc"], "succeeded", json.dumps(job)))
                db.execute("INSERT INTO artifacts VALUES(?,?,?)", (artifact, "ready", json.dumps(publication)))
        before = await rpc(runtime, "artifact_info", {"project_id": project, "artifact_id": artifact})
        assert before["manifest_sha256"] == self.source_manifest_hash
        victim = target / "master.obj"
        before_hash = digest(victim)
        with victim.open("r+b") as stream:
            first = stream.read(1)
            assert first
            stream.seek(0)
            stream.write(bytes([first[0] ^ 1]))
            stream.flush()
            os.fsync(stream.fileno())
        failure = await rpc(runtime, "artifact_info", {"project_id": project, "artifact_id": artifact}, error=True)
        assert "hash mismatch" in failure["message"].lower(), failure
        worker.stop()
        worker.label = "worker-after-tamper"
        await worker.start()
        final = await rpc(runtime, "job_status", {"project_id": project, "job_id": job_id})
        artifacts = await rpc(runtime, "list_artifacts", {"project_id": project})
        assert final["state"] == "failed" and "integrity" in final["error"].lower(), final
        assert len(artifacts["artifacts"]) == 1 and artifacts["artifacts"][0]["state"] == "invalid", artifacts
        unavailable = await rpc(runtime, "artifact_info", {"project_id": project, "artifact_id": artifact}, error=True)
        assert unavailable["code"] == -32004, unavailable
        self.verify_source()
        return {"scope": "Copied real artifact with seeded ready metadata, not a new reconstruction",
                "source_manifest_sha256": self.source_manifest_hash, "source_unchanged": True,
                "copy": str(target), "tampered_file": str(victim), "before_sha256": before_hash,
                "after_sha256": digest(victim), "on_access_error": failure, "recovered_status": final, "artifacts": artifacts}

    async def missing_dependency(self):
        worker, projects = self.config("missing-dependency", missing=True)
        try:
            await worker.start()
            doctor = await rpc(worker.runtime, "doctor")
            assert doctor["profiles"][0]["status"] == "unavailable", doctor
            assert "intentionally-absent" in doctor["profiles"][0]["error"], doctor
            project, path = await self.imported_project(worker.runtime, projects, "Missing dependency")
            accepted = await rpc(worker.runtime, "reconstruct", {"project_id": project, "profile": "cpu", "fixture": "custom",
                                                                "idempotency_key": str(uuid.uuid4())})
            final = await terminal(worker.runtime, project, accepted["job_id"])
            assert final["state"] == "failed" and "intentionally-absent" in final["error"], final
            assert not final["reports"] and not (await rpc(worker.runtime, "list_artifacts", {"project_id": project}))["artifacts"]
            return {"scope": "Isolated copied profile points to absent COLMAP; installed dependency untouched",
                    "config": str(worker.config), "project": str(path), "doctor": doctor, "final_status": final}
        finally:
            worker.stop()

    async def low_disk(self):
        worker, projects = self.config("simulated-low-disk", low_disk=True)
        try:
            await worker.start()
            project, path = await self.project(worker.runtime, projects, "Configured low disk")
            accepted = await rpc(worker.runtime, "import_photos", {"project_id": project, "paths": [str(self.photos)],
                                                                  "idempotency_key": str(uuid.uuid4())})
            final = await terminal(worker.runtime, project, accepted["job_id"])
            assert final["state"] == "failed" and "Insufficient free space" in final["error"], final
            assert not list((path / "photos").iterdir())
            return {"scope": "Simulated low-space configuration, not actual disk exhaustion or write-failure testing",
                    "configured_minimum_free_bytes": 2 ** 60, "actual_available_bytes": shutil.disk_usage(path).free,
                    "config": str(worker.config), "final_status": final, "managed_photos_written": 0}
        finally:
            worker.stop()

    async def schema(self):
        schema = read(self.args.schema)
        Draft202012Validator.check_schema(schema)
        source_project = self.args.artifact.parent.parent
        project_id = read(source_project / "project.json")["project_id"]
        job_id, artifact_id = self.source_manifest["job_id"], self.source_manifest["artifact_id"]
        samples = [("get_capabilities", {}), ("open_project", {"path": str(source_project)}),
                   ("list_projects", {}), ("job_status", {"project_id": project_id, "job_id": job_id}),
                   ("list_jobs", {"project_id": project_id, "limit": 2}),
                   ("job_events", {"project_id": project_id, "limit": 7}),
                   ("job_logs", {"project_id": project_id, "job_id": job_id, "limit": 1024}),
                   ("list_artifacts", {"project_id": project_id}),
                   ("artifact_info", {"project_id": project_id, "artifact_id": artifact_id}),
                   ("plan_pipeline", {"project_id": project_id, "profile": "cpu"})]
        checked = []
        for method, params in samples:
            response = await rpc(self.args.runtime, method, params)
            validator = Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/" + method + "_response"})
            validator.validate({"jsonrpc": "2.0", "id": "schema-test", "result": response})
            checked.append(method)
        return {"schema": str(self.args.schema), "schema_sha256": digest(self.args.schema), "methods": checked,
                "scope": "Actual restored main worker; metadata responses only"}

    async def run(self):
        main_handle = None
        baseline = None
        main_stopped = False
        try:
            await rpc(self.args.runtime, "get_capabilities")
            with db_read(self.args.runtime / "registry.sqlite") as db:
                paths = [row[0] for row in db.execute("SELECT path FROM projects")]
            for path in paths:
                with db_read(Path(path) / "obliqforge.sqlite") as db:
                    active = db.execute("SELECT id,state FROM jobs WHERE state IN ('queued','running','cancel_requested')").fetchall()
                assert not active, {"project": path, "active": active, "reason": "Refusing to stop a busy main worker"}
            main_handle = HeldProcess(read(self.args.runtime / "discovery.json")["pid"], executable=self.args.worker)
            self.report["stopped_idle_main_worker"] = main_handle.info
            main_handle.kill()
            main_stopped = True
            assert main_handle.stopped(15000)
            main_handle.close()
            main_handle = None
            self.persist()
            baseline, projects = self.config("baseline")
            await baseline.start()
            await self.case("private_runtime_token_acl", lambda: self.acl(baseline.runtime))
            await self.case("lost_response_idempotency", lambda: self.lost_response(baseline.runtime, projects))
            await self.case("actual_engine_failure_on_valid_blank_images", lambda: self.engine_failure(baseline.runtime, projects))
            await self.case("tampered_copy_rejected_and_invalidated_on_recovery", lambda: self.tamper(baseline, projects))
            baseline.stop()
            await self.case("cli_unavailable_worker_exit_3", lambda: self.cli(baseline.runtime, "get_capabilities", {}, 3))
            baseline = None
            await self.case("missing_dependency", self.missing_dependency)
            await self.case("simulated_low_disk", self.low_disk)
        except Exception as error:
            self.report["fatal_error"] = repr(error)
            self.report["fatal_traceback"] = traceback.format_exc()
        finally:
            if main_handle:
                main_handle.close()
            if baseline:
                baseline.stop()
            if main_stopped:
                try:
                    assert digest(self.args.runtime / "config.json") == self.config_hash, "Main configuration was changed"
                    restored = WorkerProcess(self.args.worker, self.args.runtime / "config.json", self.args.output, "restored-main")
                    try:
                        identity = await restored.start()
                        self.report["restored_main_worker"] = identity
                        restored.detach()
                    except Exception:
                        restored.stop()
                        raise
                    await self.case("live_schema_after_main_restore", self.schema)
                    await self.case("restored_main_private_token_acl", lambda: self.acl(self.args.runtime))
                except Exception as error:
                    self.report["restore_error"] = repr(error)
            try:
                self.verify_source()
                self.report["source_artifact_unchanged"] = True
            except Exception as error:
                self.report["source_artifact_unchanged"] = False
                self.report["fatal_error"] = "Source verification failed: " + repr(error)
            self.report["main_config_unchanged"] = digest(self.args.runtime / "config.json") == self.config_hash
            self.report["finished_utc"] = utc()
            self.report["state"] = "passed" if len(self.report["cases"]) == 9 and all(c["state"] == "passed" for c in self.report["cases"]) and not self.report.get("fatal_error") and not self.report.get("restore_error") else "failed"
            self.persist()
        assert self.report["state"] == "passed", str(self.args.output / "report.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("runtime", "worker", "artifact", "schema", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--cli", type=Path, help="Defaults to obliqforge-cli.exe beside the worker")
    parser.add_argument("--allow-main-stop", action="store_true", help="Explicit test-run authorization after GUI/manual work has finished")
    args = parser.parse_args()
    args.cli = args.cli or args.worker.parent / "obliqforge-cli.exe"
    assert args.allow_main_stop, "This suite must temporarily stop the idle main worker; coordinate before passing --allow-main-stop"
    for name in ("runtime", "worker", "cli", "artifact", "schema", "output"):
        setattr(args, name, getattr(args, name).resolve())
    assert str(args.output).isascii(), "Native staging for this test must use an ASCII output path"
    args.output.mkdir(parents=True, exist_ok=False)
    asyncio.run(Suite(args).run())
