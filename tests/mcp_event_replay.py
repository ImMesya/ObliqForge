"""Read-only official-SDK persisted-event pagination/reconnect proof for an existing job."""
import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mcp_client import ROOT, call, error_messages, save, session


async def pages(client, args, after=0, filtered=False):
    records = []
    first_cursor = None
    for _ in range(1000):
        result = await call(client, "job_events", {"project_id": args.project_id, "after": after,
            "limit": 7, **({"job_id": args.job_id} if filtered else {})})
        assert not result["resync_required"], "Persisted event history unexpectedly lost"
        page = result["events"]
        assert len(page) <= 7
        sequence = [e["sequence"] for e in page]
        assert sequence == sorted(set(sequence)) and (not sequence or sequence[0] > after)
        if filtered:
            assert all(e["job_id"] == args.job_id for e in page)
        if not page:
            assert result["next_cursor"] == after
            return records, first_cursor
        assert result["next_cursor"] == sequence[-1]
        after = result["next_cursor"]
        if first_cursor is None:
            first_cursor = after
        records.extend(page)
    raise RuntimeError("Event pagination failed to terminate")


async def main(args):
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "state": "running", "scope": __doc__,
              "project_id": args.project_id, "job_id": args.job_id}
    try:
        async with session(args, "initial") as client:
            all_events, cursor = await pages(client, args)
            job_events = [e for e in all_events if e["job_id"] == args.job_id]
            assert job_events and any(e["type"] == "job.succeeded" for e in job_events)
            report["project_events"] = len(all_events)
            report["job_events"] = len(job_events)
            report["first_page_cursor"] = cursor
            report["event_types"] = sorted({e["type"] for e in job_events})
        async with session(args, "reconnected") as client:
            resumed, _ = await pages(client, args, after=cursor)
            assert [e["sequence"] for e in resumed] == [e["sequence"] for e in all_events if e["sequence"] > cursor]
            filtered, _ = await pages(client, args, filtered=True)
            assert [e["sequence"] for e in filtered] == [e["sequence"] for e in job_events]
            assert (await call(client, "job_status", {"project_id": args.project_id, "job_id": args.job_id}))["state"] == "succeeded"
        report.update(state="passed", cursor_reconnect_exact=True, job_filter_exact=True)
    except BaseException as error:
        report.update(state="failed", error=error_messages(error))
        raise
    finally:
        save(args.output / "report.json", report)
        print(args.output / "report.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/mcp/event-replay" / str(uuid.uuid4()))
    args = parser.parse_args()
    args.allow_previews = False
    asyncio.run(main(args))
