"""Native typed requests and cached terminal evidence for the 2.1 UV API."""
import argparse, time
from pathlib import Path
from processing_runtime import Run, hashes

def main(a):
    run=Run(a);run.report['scope']='Actual native 2.1 worker on preserved geometry; no new bake or photogrammetry'
    source=run.source(a.source_artifact_id);before=hashes(source)
    try:
        for name,params in [('unknown-profile',{'uv_profile':'invented'}),('unknown-shading',{'shading_policy':'weld'}),
                            ('wrong-profile-type',{'uv_profile':17}),('wrong-shading-type',{'shading_policy':True}),
                            ('arbitrary-python',{'uv_profile':'legacy-smart66-v1','script':'anything.py'})]:
            response=run.cli('unwrap_uv',run.parameters(a.source_artifact_id,{'resolution':4096,'padding_px':16,**params}),error=True)
            assert response['error']['code']==-32602,response
            run.passed(name,code=response['error']['code'])
        uv=run.source(a.uv_artifact_id)
        record=run.job('same-qualified-UV','unwrap_uv',a.source_artifact_id,uv['manifest']['parameters'],idempotency=True)
        assert record['status']['result']['cache_hit'] and record['status']['artifact_id']==a.uv_artifact_id
        assert all(not entry['report']['stages'] for entry in record['status']['reports'] if entry['phase']=='processing')
        quality=record['status']['result']['quality']
        assert quality==record['artifact']['manifest']['quality']
        assert quality['normal_fidelity']['status']=='not_evaluated'
        assert quality['geometry']['status']=='passed'
        run.passed('cache-keeps-structured-quality-without-engine',artifact_id=a.uv_artifact_id)
        run.report['source_unchanged']=hashes(source)==before;assert run.report['source_unchanged']
        run.report['state']='passed'
    except Exception as error:run.report.update(state='failed',error=repr(error));raise
    finally:run.report['finished_unix']=time.time();run.save();print(a.output/'report.json')
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ['runtime','cli','output']:p.add_argument('--'+name,type=Path,required=True)
    for name in ['project-id','source-artifact-id','uv-artifact-id']:p.add_argument('--'+name,required=True)
    p.add_argument('--timeout',type=int,default=300);main(p.parse_args())
