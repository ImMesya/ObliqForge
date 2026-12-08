"""Create an unregistered isolated test project; never write an open application DB."""
import argparse, hashlib, json, shutil, sqlite3, uuid
from datetime import datetime, timezone
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument("--fixture",type=Path,required=True);p.add_argument("--project",type=Path,required=True);a=p.parse_args()
assert not a.project.exists();a.project.mkdir(parents=True)
uid=lambda:str(uuid.uuid4());project_id,artifact_id,job_id=uid(),uid(),uid();now=datetime.now(timezone.utc).isoformat()
def write(path,value):path.write_text(json.dumps(value,indent=2),encoding="utf-8")
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
for name in ("artifacts","jobs","photos"):(a.project/name).mkdir()
directory=a.project/"artifacts"/artifact_id;shutil.copytree(a.fixture,directory)
result=json.loads((directory/"result.json").read_text());assert result["state"]=="completed" and result["kind"]=="prepared_mesh"
files={p.relative_to(directory).as_posix():sha(p) for p in directory.rglob("*") if p.is_file()}
manifest={"schema_version":1,"kind":"prepared_mesh","artifact_id":artifact_id,"job_id":job_id,"created_utc":now,
    "fixture":"Analytic controlled test asset, never photogrammetry","units":"unknown","physical_scale_known":False,
    "lineage":{"prepared_artifact_id":artifact_id},"prepared_artifact_id":artifact_id,"quality_status":"passed",
    "processing":result,"display":result["display"],"files":files,"validation":{"status":"passed","previews":[]}}
write(directory/"manifest.json",manifest)
write(a.project/"project.json",{"schema_version":1,"project_id":project_id,"name":"Stage 3A remesh controlled fixture","created_utc":now,"units":"unknown"})
with sqlite3.connect(a.project/"obliqforge.sqlite") as db:
    db.executescript('''CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE photos(hash TEXT PRIMARY KEY,data TEXT NOT NULL);
CREATE TABLE jobs(id TEXT PRIMARY KEY,created TEXT NOT NULL,state TEXT NOT NULL,data TEXT NOT NULL);
CREATE TABLE requests(key TEXT PRIMARY KEY,signature TEXT NOT NULL,result TEXT NOT NULL);
CREATE TABLE artifacts(id TEXT PRIMARY KEY,state TEXT NOT NULL,data TEXT NOT NULL);
CREATE TABLE events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,timestamp TEXT NOT NULL,type TEXT NOT NULL,job_id TEXT NOT NULL,payload TEXT NOT NULL);''')
    db.executemany("INSERT INTO metadata VALUES(?,?)",[("project_id",project_id),("schema_version","1")])
    job={"job_id":job_id,"project_id":project_id,"state":"succeeded","type":"fixture_seed","created_utc":now,"updated_utc":now,"artifact_id":artifact_id}
    db.execute("INSERT INTO jobs VALUES(?,?,?,?)",(job_id,now,"succeeded",json.dumps(job)))
    entry={"artifact_id":artifact_id,"job_id":job_id,"directory":str(directory.resolve()),"manifest_sha256":sha(directory/"manifest.json"),"kind":"prepared_mesh","created_utc":now,"quality_status":"passed","actual_triangles":result["statistics"]["triangles"]}
    db.execute("INSERT INTO artifacts VALUES(?,?,?)",(artifact_id,"ready",json.dumps(entry)))
receipt={"state":"prepared_unregistered_fixture","project_path":str(a.project.resolve()),"project_id":project_id,"artifact_id":artifact_id,"fixture":str(a.fixture.resolve())}
write(a.project/"fixture-seed.json",receipt);print(json.dumps(receipt))
