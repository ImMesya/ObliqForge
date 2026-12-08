"""Owned-worker publication crashes and integrity negatives on fresh analytic copies.

Run only in an explicitly coordinated exclusive worker window. Never stops a
pre-existing process, edits a historical artifact, or launches reconstruction/bake.
"""
from __future__ import annotations
import argparse, copy, json, os, shutil, sqlite3, subprocess, time, uuid
from datetime import datetime, timezone
from pathlib import Path
from processing_runtime import sha, read, ACTIVE
from runtime_recovery import HeldProcess

ROOT=Path(__file__).resolve().parents[1]
BAKED='378c4d7b-80ff-4d54-be5e-f7b14054ddc0'
PREPARED='ed8ab6c1-ea26-4fee-a743-368075b73769'
POINTS=('before_payload_complete','after_payload_before_manifest','after_manifest_before_publish',
        'after_publish_before_ready','after_ready_before_response')

def now():return datetime.now(timezone.utc).isoformat()
def atomic_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.new-'+str(uuid.uuid4()))
    with temporary.open('w',encoding='utf-8') as stream:
        json.dump(value,stream,indent=2,ensure_ascii=False,allow_nan=False);stream.flush();os.fsync(stream.fileno())
    os.replace(temporary,path)
def rodb(path):return sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
def checked_inventory(directory,expected_manifest):
    directory=Path(directory).resolve();assert sha(directory/'manifest.json')==expected_manifest
    manifest=read(directory/'manifest.json');result={'manifest.json':expected_manifest}
    for relative,expected in manifest['files'].items():
        path=(directory/relative).resolve(strict=True);assert path.is_relative_to(directory)
        actual=sha(path);assert actual==expected,(path,actual,expected);result[relative]=actual
    return result

class Harness:
    def __init__(self,a):
        self.a=a;self.output=a.output.resolve();self.output.mkdir(parents=True,exist_ok=False)
        self.runtime=self.output/'runtime';self.projects=self.output/'projects';self.staging=self.output/'staging'
        for path in (self.runtime,self.projects,self.staging):path.mkdir()
        self.config=read(a.config_template);self.config.update(runtime_dir=str(self.runtime),staging_root=str(self.staging),
            read_roots=[str(self.projects)],write_roots=[str(self.projects)])
        self.config.pop('test_publication_hook',None)
        self.source=a.source_project.resolve();self.original={};self.manifests={};self.source_receipts={}
        with rodb(self.source/'obliqforge.sqlite') as db:
            for artifact in (PREPARED,BAKED):
                row=db.execute('select state,data from artifacts where id=?',(artifact,)).fetchone()
                assert row and row[0]=='ready';entry=json.loads(row[1]);directory=self.source/'artifacts'/artifact
                self.original[artifact]=checked_inventory(directory,entry['manifest_sha256'])
                self.source_receipts[artifact]=entry;self.manifests[artifact]=read(directory/'manifest.json')
        assert self.manifests[BAKED]['lineage']['prepared_artifact_id']==PREPARED
        assert self.manifests[PREPARED].get('fixture'),'Only the labelled analytic source is allowed'
        self.binding=copy.deepcopy(self.config['processing']);original_package=Path(self.binding['scripts_root']).resolve()
        self.package=self.output/'original-pinned-copy';self.package.mkdir()
        for relative,expected in self.binding['script_sha256'].items():
            src=(original_package/relative).resolve(strict=True);assert src.is_relative_to(original_package) and sha(src)==expected
            target=self.package/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,target);assert sha(target)==expected
        self.binding['scripts_root']=str(self.package);self.config['processing']=self.binding
        assert sha(self.binding['blender']['path'])==self.binding['blender']['sha256']
        self.process=None;self.owner=None;self.launches=0;self.calls=0;self.project_records=[]
        self.report={'schema_version':1,'state':'running','started_utc':now(),'scope':'Owned software-crash tests; analytic copied legacy bake; no power-loss, remesh, UV, bake or user-input test',
            'source_project':str(self.source),'source_hashes':self.original,'runtime':str(self.runtime),'cases':[],
            'worker_sha256':sha(a.worker),'cli_sha256':sha(a.cli),'processing_binding':self.binding,'projects':self.project_records}
        self.save()
    def save(self):atomic_json(self.output/'report.json',self.report)
    def passed(self,name,**details):
        record={'name':name,'state':'passed','timestamp_utc':now(),**details};self.report['cases'].append(record);self.save()
        with (self.output/'completed-cases.jsonl').open('a',encoding='utf-8') as stream:
            stream.write(json.dumps(record,ensure_ascii=False)+'\n');stream.flush();os.fsync(stream.fileno())
        print(json.dumps({'case':name,'state':'passed'}),flush=True)
    def cli(self,method,params,error=False):
        self.calls+=1;stem=self.output/f'{self.calls:05d}-{method}';request=stem.with_suffix('.request.json');atomic_json(request,params)
        result=subprocess.run([str(self.a.cli.resolve()),'--runtime',str(self.runtime),method,'--params-file',str(request),'--json'],
            capture_output=True,text=True,encoding='utf-8',timeout=60,creationflags=subprocess.CREATE_NO_WINDOW)
        stem.with_suffix('.stdout.json').write_text(result.stdout,encoding='utf-8');stem.with_suffix('.stderr.log').write_text(result.stderr,encoding='utf-8')
        assert result.returncode==(1 if error else 0),{'method':method,'code':result.returncode,'stdout':result.stdout,'stderr':result.stderr}
        value=json.loads(result.stdout)
        if error:assert isinstance(value.get('error'),dict) and 'code' in value['error'],value
        return value
    def seed_project(self,label):
        assert self.process is None,'DB seeding only while own worker is stopped'
        project=self.projects/(label+'-'+str(uuid.uuid4()));project.mkdir();project_id=str(uuid.uuid4())
        for name in ('artifacts','jobs','photos'):(project/name).mkdir()
        atomic_json(project/'project.json',{'schema_version':1,'project_id':project_id,'name':'3A.1 isolated '+label,'created_utc':now(),'units':'unknown'})
        with sqlite3.connect(project/'obliqforge.sqlite') as db:
            db.executescript('''CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE photos(hash TEXT PRIMARY KEY,data TEXT NOT NULL);
CREATE TABLE jobs(id TEXT PRIMARY KEY,created TEXT NOT NULL,state TEXT NOT NULL,data TEXT NOT NULL);
CREATE TABLE requests(key TEXT PRIMARY KEY,signature TEXT NOT NULL,result TEXT NOT NULL);
CREATE TABLE artifacts(id TEXT PRIMARY KEY,state TEXT NOT NULL,data TEXT NOT NULL);
CREATE TABLE events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,timestamp TEXT NOT NULL,type TEXT NOT NULL,job_id TEXT NOT NULL,payload TEXT NOT NULL);''')
            db.executemany('insert into metadata values(?,?)',[('project_id',project_id),('schema_version','1')])
            for artifact in (PREPARED,BAKED):
                target=project/'artifacts'/artifact;shutil.copytree(self.source/'artifacts'/artifact,target)
                assert checked_inventory(target,self.original[artifact]['manifest.json'])==self.original[artifact]
                manifest=self.manifests[artifact];job_id=manifest['job_id']
                job={'job_id':job_id,'project_id':project_id,'state':'succeeded','type':'fixture_seed','created_utc':now(),'updated_utc':now(),
                    'artifact_id':artifact,'scope':'Verified immutable analytic artifact copy; no new computation claimed'}
                db.execute('insert into jobs values(?,?,?,?)',(job_id,job['created_utc'],'succeeded',json.dumps(job)))
                entry={'artifact_id':artifact,'job_id':job_id,'directory':str(target),'manifest_sha256':self.original[artifact]['manifest.json'],
                    'kind':manifest['kind'],'created_utc':now(),'quality_status':manifest.get('quality_status'),
                    'inventory':{'files':manifest['files'],'file_sizes':{key:(target/key).stat().st_size for key in manifest['files']}}}
                db.execute('insert into artifacts values(?,?,?)',(artifact,'ready',json.dumps(entry)))
        record={'project_id':project_id,'path':str(project),'label':label};self.project_records.append(record);self.save();return record
    def start(self,hook=None):
        assert self.process is None
        config=copy.deepcopy(self.config)
        if hook:config['test_publication_hook']={'enabled':True,**hook}
        config_path=self.runtime/'config.json';atomic_json(config_path,config);self.launches+=1
        with (self.output/f'worker-{self.launches:02d}.stdout.log').open('wb') as out,(self.output/f'worker-{self.launches:02d}.stderr.log').open('wb') as err:
            self.process=subprocess.Popen([str(self.a.worker.resolve()),'--config',str(config_path)],cwd=str(self.a.worker.resolve().parent),
                stdout=out,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW)
        # A pre-existing worker makes this new process exit at the user mutex;
        # no external PID is ever adopted or terminated by this harness.
        self.owner=HeldProcess(self.process.pid,executable=self.a.worker)
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            assert self.process.poll() is None,'Owned worker failed startup; see own logs (possibly another worker owns the user mutex)'
            try:
                discovery=read(self.runtime/'discovery.json')
                if discovery['pid']==self.process.pid:
                    self.cli('get_capabilities',{});return
            except (FileNotFoundError,json.JSONDecodeError):pass
            time.sleep(.2)
        raise TimeoutError('Own worker readiness')
    def stop(self,allowed_job=None):
        if self.process is None:return
        if self.process.poll() is None:
            for item in self.project_records:
                with rodb(Path(item['path'])/'obliqforge.sqlite') as db:
                    active=[r[0] for r in db.execute("select id from jobs where state in ('queued','running','cancel_requested')")]
                assert all(job==allowed_job for job in active),('Unexpected active job; refusing stop',active,allowed_job)
            assert self.owner.info['pid']==self.process.pid and not self.owner.stopped(0)
            self.owner.kill();assert self.owner.stopped(10000),'Own worker did not terminate';self.process.wait(timeout=10)
        self.owner.close();self.owner=None;self.process=None
    def open(self,project):return self.cli('open_project',{'path':project['path']})
    def status(self,project,job):return self.cli('job_status',{'project_id':project['project_id'],'job_id':job})
    def terminal(self,project,job):
        deadline=time.monotonic()+self.a.timeout
        while time.monotonic()<deadline:
            value=self.status(project,job)
            if value['state'] not in ACTIVE:return value
            time.sleep(.5)
        raise TimeoutError('Owned test job remains active: '+job)
    def request(self,project,source=BAKED):
        return {'project_id':project['project_id'],'source_artifact_id':source,
            'parameters':{'format':'both','scale':1,'allow_unknown_scale':True,'roughness':.8,'metallic':0},'idempotency_key':str(uuid.uuid4())}
    def descriptor(self,project,artifact):return self.cli('artifact_info',{'project_id':project['project_id'],'artifact_id':artifact})
    def verify(self,project,artifact):
        accepted=self.cli('verify_artifact',{'project_id':project['project_id'],'artifact_id':artifact,'idempotency_key':str(uuid.uuid4())})
        final=self.terminal(project,accepted['job_id']);assert final['state']=='succeeded',final
        return final['result']['integrity']
    def assert_export_only(self,project,job):
        report=read(Path(project['path'])/'jobs'/job/'processing-report.json')
        assert [stage['stage'] for stage in report['stages']]==['export_asset','validate_export'],report['stages']
        assert all(stage['state']=='completed' for stage in report['stages'])
        return report
    def crashes(self):
        last=None
        for point in POINTS:
            project=self.seed_project(point);self.start({'point':point,'project_id':project['project_id']});self.open(project)
            request=self.request(project);accepted=self.cli('export_asset',request);job=accepted['job_id']
            self.report['active_test_job']={'project':project,'job_id':job,'point':point};self.save()
            pause=Path(project['path'])/'jobs'/job/'publication-pause.json';deadline=time.monotonic()+self.a.timeout
            while time.monotonic()<deadline:
                if pause.exists():
                    marker=read(pause);assert marker['job_id']==job and marker['point']==point and marker['pid']==self.process.pid
                    break
                value=self.status(project,job)
                # The ready transaction may become visible just before the marker
                # file at this last boundary; that is the condition under test.
                assert value['state'] in ACTIVE or (point=='after_ready_before_response' and value['state']=='succeeded'),value
                time.sleep(.1)
            else:raise TimeoutError('Publication hook not reached')
            before=self.status(project,job);assert not before.get('processes'),'Publisher still has backend writers'
            owner=dict(self.owner.info);self.stop(job);self.start();self.open(project)
            recovered=self.status(project,job);late=point in POINTS[3:]
            assert recovered['state']==('succeeded' if late else 'interrupted'),recovered
            same=self.cli('export_asset',request);assert same['job_id']==job,'Same idempotency key created duplicate'
            with rodb(Path(project['path'])/'obliqforge.sqlite') as db:
                rows=db.execute('select id,state,data from artifacts').fetchall()
                outputs=[(i,s,json.loads(d)) for i,s,d in rows if i not in (BAKED,PREPARED)]
                assert len([r for r in outputs if r[1]=='ready'])==(1 if late else 0),outputs
            if not late:
                retry_request={'project_id':project['project_id'],'job_id':job,'resume':True,'idempotency_key':str(uuid.uuid4())}
                retry=self.cli('retry_job',retry_request);assert self.cli('retry_job',retry_request)['job_id']==retry['job_id']
                final=self.terminal(project,retry['job_id']);assert final['state']=='succeeded',final
                job_used=retry['job_id'];original=read(Path(project['path'])/'jobs'/job/'job.json')
                repeated=read(Path(project['path'])/'jobs'/job_used/'job.json')
                assert original['params']==repeated['params'] and original['processing_binding']['script_sha256']==repeated['processing_binding']['script_sha256']
            else:final=recovered;job_used=job
            artifact=self.descriptor(project,final['artifact_id']);assert artifact['effective_usability'] is True
            checked_inventory(artifact['directory'],artifact['manifest_sha256']);self.assert_export_only(project,job_used)
            self.passed(point,project=project,original_job=job,recovered_state=recovered['state'],final_job=job_used,
                artifact_id=artifact['artifact_id'],worker=owner,marker=marker,idempotency_preserved=True)
            last=(project,job_used,artifact);self.report['desktop_good']={'project':project,'artifact_id':artifact['artifact_id']};self.save();self.stop()
        return last
    def negatives(self):
        for mode in ('one-byte','truncate','missing-map'):
            project=self.seed_project(mode);self.start();self.open(project);self.descriptor(project,BAKED);self.stop()
            target=Path(project['path'])/'artifacts'/BAKED/('model.obj' if mode=='truncate' else 'color.png')
            evidence=self.output/'mutation-evidence'/project['project_id'];evidence.mkdir(parents=True)
            shutil.copy2(target,evidence/(target.name+'.before'));original=sha(target)
            if mode=='one-byte':
                with target.open('r+b') as stream:
                    byte=stream.read(1);stream.seek(0);stream.write(bytes([byte[0]^1]));stream.flush();os.fsync(stream.fileno())
            elif mode=='truncate':
                with target.open('r+b') as stream:stream.truncate(8);stream.flush();os.fsync(stream.fileno())
            else:target.rename(evidence/(target.name+'.removed'))
            self.start();self.open(project);report=self.verify(project,BAKED)
            assert report['state']=='corrupt' and report['effective_usability'] is False,report
            self.cli('artifact_info',{'project_id':project['project_id'],'artifact_id':BAKED},error=True)
            self.cli('export_asset',self.request(project),error=True)
            with rodb(Path(project['path'])/'obliqforge.sqlite') as db:
                assert db.execute('select state from artifacts where id=?',(BAKED,)).fetchone()[0]=='ready'
                assert db.execute('select state from jobs where id=?',(self.manifests[BAKED]['job_id'],)).fetchone()[0]=='succeeded'
            assert sha(Path(project['path'])/'artifacts'/BAKED/'manifest.json')==self.original[BAKED]['manifest.json']
            self.passed('corrupt-'+mode,project=project,artifact_id=BAKED,expected_original_sha=original,integrity=report,
                historical_success_preserved=True,processing_rejected=True)
            self.report['desktop_corrupt']={'project':project,'artifact_id':BAKED,'good_artifact_id':PREPARED};self.save();self.stop()
    def snapshots(self,last):
        project,job,artifact=last;job_path=Path(project['path'])/'jobs'/job
        assert self.process is None
        script=job_path/'processing-scripts/engine.py';before=sha(script);shutil.copy2(script,self.output/'engine-before-corruption.py')
        with script.open('ab') as stream:stream.write(b'\n# deliberate private corrupted job copy\n');stream.flush();os.fsync(stream.fileno())
        self.start();self.open(project)
        accepted=self.cli('retry_job',{'project_id':project['project_id'],'job_id':job,'resume':True,'idempotency_key':str(uuid.uuid4())})
        final=self.terminal(project,accepted['job_id']);assert final['state']=='succeeded',final
        with rodb(Path(project['path'])/'obliqforge.sqlite') as db:
            events=[json.loads(row[0]) for row in db.execute("select payload from events where job_id=? and type='processing.snapshot_fallback'",(accepted['job_id'],))]
        assert events and events[-1]['original_hashes_preserved'] is True,events
        assert sha(script)!=before and sha(self.package/'engine.py')==before
        self.passed('corrupt-job-script-original-pinned-fallback',job_id=accepted['job_id'],events=events,damaged_copy_preserved=True)
        self.stop()
        # A separately seeded failed test job has neither an intact local copy nor
        # its own originally declared package. Never alter the actual pinned package.
        synthetic=str(uuid.uuid4());synthetic_dir=Path(project['path'])/'jobs'/synthetic;synthetic_dir.mkdir()
        shutil.copytree(job_path/'processing-scripts',synthetic_dir/'processing-scripts')
        with sqlite3.connect(Path(project['path'])/'obliqforge.sqlite') as db:
            old=json.loads(db.execute('select data from jobs where id=?',(job,)).fetchone()[0])
            old.update(job_id=synthetic,state='failed',created_utc=now(),updated_utc=now(),scope='Own negative fixture; no computation claimed')
            old.pop('artifact_id',None);old.pop('result',None);old['processing_binding']['scripts_root']=str(self.output/'intentionally-absent-original-package')
            db.execute('insert into jobs values(?,?,?,?)',(synthetic,old['created_utc'],'failed',json.dumps(old)))
        self.start();self.open(project)
        error=self.cli('retry_job',{'project_id':project['project_id'],'job_id':synthetic,'resume':True,'idempotency_key':str(uuid.uuid4())},error=True)
        self.passed('corrupt-job-script-no-valid-original-refused',source_job_id=synthetic,error=error,real_original_package_unchanged=True)
        self.stop()
    def run(self):
        try:
            last=self.crashes();self.negatives();self.snapshots(last);self.report['state']='passed'
        except Exception as error:
            self.report.update(state='failed',error=repr(error));raise
        finally:
            # On failure do not force-stop an active job: retain its identity and
            # evidence for the coordinating owner. Idle owned workers can close.
            if self.process is not None:
                try:self.stop()
                except Exception as error:self.report['worker_cleanup_pending']={'error':repr(error),'owner':self.owner.info if self.owner else None}
            self.report['source_unchanged']=all(checked_inventory(self.source/'artifacts'/a,self.original[a]['manifest.json'])==self.original[a] for a in self.original)
            self.report['finished_utc']=now();self.save();print(self.output/'report.json',flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for key in ('worker','cli','config-template','output'):p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--source-project',type=Path,default=ROOT/'.local/projects-2/Control 4e5d6514-6fed-4f66-acff-403f407d0b7c')
    p.add_argument('--timeout',type=int,default=300);p.add_argument('--run-owned-worker',action='store_true')
    args=p.parse_args();assert args.run_owned_worker,'Explicit coordinated owned-worker execution flag required'
    Harness(args).run()
