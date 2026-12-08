"""Completed masked-job retry after one changed mask, with real checkpoint/scene checks."""
import argparse,hashlib,json,uuid
from pathlib import Path
from lod_runtime_3b1 import Run
ROOT=Path(__file__).resolve().parents[1]
def main(a):
    run=Run(a.runtime,a.output);run.cli=ROOT/'out/build-3C/obliqforge-cli.exe';run.report['cli_sha256']=hashlib.sha256(run.cli.read_bytes()).hexdigest()
    try:
        setup=json.loads(a.setup.read_text(encoding='utf-8'));submission=json.loads(a.submission.read_text(encoding='utf-8'))
        project=setup['project_id'];original=run.call('job_status',{'project_id':project,'job_id':submission['job_id']});assert original['state']=='succeeded'
        source=run.call('artifact_info',{'project_id':project,'artifact_id':original['artifact_id']})
        mask=run.call('mask_set_info',{'project_id':project,**setup['mask_set'],'limit':1})
        params={'project_id':project,'profile':'cuda-masks-v1','fixture':'custom','mask_set':setup['mask_set']}
        old_plan=run.call('plan_pipeline',params)
        edited=run.step('edit_mask_set',{'project_id':project,'parent':setup['mask_set'],'name':'Cache probe: restore one corner pixel; not reconstructed',
            'edits':[{'image_id':mask['images'][0]['image_id'],'operation':'brush','mode':'restore','radius_px':.5,'points':[[.5,.5]]}],'idempotency_key':str(uuid.uuid4())})
        new_ref={k:edited[k] for k in ('artifact_id','manifest_sha256')}
        new_plan=run.call('plan_pipeline',{**params,'mask_set':new_ref})
        assert old_plan['photo_masks']['dependency_sha256']!=new_plan['photo_masks']['dependency_sha256']
        result=run.step('retry_job',{'project_id':project,'job_id':submission['job_id'],'resume':True,'idempotency_key':str(uuid.uuid4())})
        assert result['manifest']['parameters']['photo_mask_inputs']['mask_set']==setup['mask_set']
        stages=[s for phase in result['manifest']['reports'].values() for s in phase['stages']]
        assert len(stages)==10 and all(s.get('reused') for s in stages if s['stage']!='validate'),stages
        assert not next(s for s in stages if s['stage']=='validate').get('reused',False)
        files=source['manifest']['files'];same=[name for name in files if name.lower().endswith(('.obj','.mtl','.jpg','.jpeg'))]
        assert same and all(result['manifest']['files'][name]==files[name] for name in same)
        for field in ('mask_scene_dense','mask_scene_texture_input','mask_depth'):assert result['manifest']['reports']['dense'][field]['status']=='passed'
        run.report.update(state='passed',original_job_id=submission['job_id'],changed_mask_set=new_ref,retry_artifact_id=result['artifact_id'],
            old_mask_set_pinned=True,all_nine_native_stages_reused=True,only_blender_validation_reexecuted=True,identical_native_model_and_textures=same,
            new_mask_dependency=new_plan['photo_masks']['dependency_sha256'],old_mask_dependency=old_plan['photo_masks']['dependency_sha256'])
    except Exception as error:run.report.update(state='failed',error=repr(error));raise
    finally:run.save();print(run.output/'report.json')
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for key in ('runtime','setup','submission','output'):parser.add_argument('--'+key,type=Path,required=True)
    main(parser.parse_args())
