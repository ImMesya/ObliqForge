"""Seed analytic prepared/native controls into a brand-new unregistered test project."""
import argparse
import hashlib
import json
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

p=argparse.ArgumentParser()
p.add_argument("--fixture",type=Path,required=True)
p.add_argument("--project",type=Path,required=True)
a=p.parse_args()
a.project=a.project.resolve()
assert not a.project.exists(), "Never seed an open or existing application database"
a.project.mkdir(parents=True)
for name in ("artifacts","jobs","photos"):
    (a.project/name).mkdir()
uid=lambda:str(uuid.uuid4())
sha=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
write=lambda path,value:path.write_text(json.dumps(value,indent=2),encoding="utf-8")
project_id,high_id,quad_id=uid(),uid(),uid()
now=datetime.now(timezone.utc).isoformat()
write(a.project/"project.json",dict(schema_version=1,project_id=project_id,name="Stage3B analytic open crease",created_utc=now,units="unknown"))
with sqlite3.connect(a.project/"obliqforge.sqlite") as db:
    db.executescript('''CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE photos(hash TEXT PRIMARY KEY,data TEXT NOT NULL);
CREATE TABLE jobs(id TEXT PRIMARY KEY,created TEXT NOT NULL,state TEXT NOT NULL,data TEXT NOT NULL);
CREATE TABLE requests(key TEXT PRIMARY KEY,signature TEXT NOT NULL,result TEXT NOT NULL);
CREATE TABLE artifacts(id TEXT PRIMARY KEY,state TEXT NOT NULL,data TEXT NOT NULL);
CREATE TABLE events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,timestamp TEXT NOT NULL,type TEXT NOT NULL,job_id TEXT NOT NULL,payload TEXT NOT NULL);''')
    db.executemany("INSERT INTO metadata VALUES(?,?)",[("project_id",project_id),("schema_version","1")])
    for folder,artifact_id,kind in (("prepared",high_id,"prepared_mesh"),("quad",quad_id,"quad_mesh")):
        job_id=uid()
        directory=a.project/"artifacts"/artifact_id
        shutil.copytree(a.fixture/folder,directory)
        result=json.loads((directory/"result.json").read_text())
        assert result["state"]=="completed" and result["kind"]==kind
        files={f.relative_to(directory).as_posix():sha(f) for f in directory.rglob("*") if f.is_file()}
        manifest=dict(schema_version=1,kind=kind,artifact_id=artifact_id,job_id=job_id,created_utc=now,
            fixture="Analytic control, no photogrammetry or QuadriFlow; input to actual worker tests",units="unknown",
            physical_scale_known=False,prepared_artifact_id=high_id,lineage={"prepared_artifact_id":high_id},
            processing=result,display=result["display"],files=files,quality_status="passed",validation={"status":"passed","previews":[]})
        if kind=="quad_mesh":
            manifest.update(source_artifact_id=high_id,source_manifest_sha256=high_sha,
                            native_topology=result["native_topology"],triangulation=result["triangulation"])
            manifest["lineage"]["quad_artifact_id"]=quad_id
        write(directory/"manifest.json",manifest)
        manifest_sha=sha(directory/"manifest.json")
        if kind=="prepared_mesh":high_sha=manifest_sha
        job=dict(job_id=job_id,project_id=project_id,state="succeeded",type="fixture_seed",kind="fixture_seed",
                 created_utc=now,updated_utc=now,artifact_id=artifact_id)
        (a.project/"jobs"/job_id).mkdir()
        write(a.project/"jobs"/job_id/"job.json",job)
        db.execute("INSERT INTO jobs VALUES(?,?,?,?)",(job_id,now,"succeeded",json.dumps(job)))
        receipt=dict(artifact_id=artifact_id,job_id=job_id,directory=str(directory),manifest_sha256=manifest_sha,
            kind=kind,created_utc=now,quality_status="passed",actual_triangles=result["statistics"]["triangles"],
            inventory={"files":files,"file_sizes":{name:(directory/name).stat().st_size for name in files}})
        db.execute("INSERT INTO artifacts VALUES(?,?,?)",(artifact_id,"ready",json.dumps(receipt)))
receipt=dict(state="prepared_unregistered_fixture",project_path=str(a.project),project_id=project_id,
             prepared_artifact_id=high_id,quad_artifact_id=quad_id,fixture=str(a.fixture.resolve()))
write(a.project/"fixture-seed.json",receipt)
print(json.dumps(receipt))
