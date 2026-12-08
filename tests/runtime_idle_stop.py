"""Stop only an identity-held, project-owned worker after checking every job."""
import argparse, asyncio, json, sqlite3
from pathlib import Path
from runtime_recovery import HeldProcess, save
from worker_switch import rpc

async def main(a):
    a.output.mkdir(parents=True, exist_ok=False)
    report = {"state": "running", "runtime": str(a.runtime)}
    held = None
    try:
        discovery = json.loads((a.runtime / "discovery.json").read_text(encoding="utf-8-sig"))
        held = HeldProcess(discovery["pid"], executable=a.executable)
        report["process"] = held.info
        projects = (await rpc(a.runtime, "list_projects"))["projects"]
        report["projects"] = []
        for project in projects:
            with sqlite3.connect((Path(project["path"]) / "obliqforge.sqlite").as_uri() + "?mode=ro", uri=True) as db:
                active = [json.loads(row[0])["job_id"] for row in db.execute("select data from jobs")
                          if json.loads(row[0])["state"] in {"queued", "running", "cancel_requested"}]
            report["projects"].append({"project_id": project["project_id"], "active": active})
            assert not active, "Active jobs exist; worker must remain running"
        assert (await rpc(a.runtime, "list_projects"))["projects"] == projects
        held.kill()
        assert held.stopped()
        report["state"] = "passed"
    except Exception as error:
        report.update(state="failed", error=repr(error))
        raise
    finally:
        if held:
            held.close()
        save(a.output / "report.json", report)
        print(a.output / "report.json")

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("runtime", "executable", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    asyncio.run(main(p.parse_args()))
