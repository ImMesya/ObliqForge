"""Bind measured mask-stage evidence to this LOCAL runtime without promoting overall geometry."""
import hashlib,json,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def evidence(relative):
    path=ROOT/relative;assert path.is_file();return {'path':str(path),'sha256':sha(path)}
def main():
    runtime=ROOT/'.local/runtime-3C';config=read(runtime/'config.json')
    assert 'photo_mask_qualification' not in config,'Existing qualification must be preserved'
    main=ROOT/'.local/staging-3C/451f10d2-b562-402f-9740-128b5113c367'
    cpu=ROOT/'.local/qualification-3C/cpu-shared-7f4c2477-5366-486c-8686-32fc11c7a922'
    sparse=read(main/'prepare/report.json');gpu=read(main/'dense/report.json');host=read(cpu/'report.json')
    assert sparse['state']==gpu['state']==host['state']=='completed' and sparse['registered_images']==24
    assert gpu['input_fingerprint']==host['input_fingerprint']==sparse['input_fingerprint']
    for report,device in [(gpu,'cuda:0'),(host,'cpu')]:
        assert report['effective_device']==device and report['device_evidence']['distinct_images']==24
        assert report['mask_depth']['status']=='passed' and report['mask_depth']['images_with_depth']==24
        assert report['mask_scene_dense']['status']==report['mask_scene_texture_input']['status']=='passed'
        assert report['mask_texturing']['status']=='executed' and report['validation']['status']=='passed'
    assert sparse['mask_keypoints']['excluded_centers']==0 and sparse['mask_warp']['status']=='passed'
    directory=ROOT/'.local/qualification-3C'/('stage-evidence-'+str(uuid.uuid4()));directory.mkdir(parents=True)
    original=directory/'runtime-config-before.json';original.write_bytes((runtime/'config.json').read_bytes())
    def stage(scope,paths):return {'execution_status':'passed','scope':scope,'checks':[evidence(p) for p in paths]}
    support={'schema_version':1,'state':'qualified_on_declared_synthetic_fixture','created_utc':datetime.now(timezone.utc).isoformat(),
        'overall_geometry':'Separate frozen evaluation; thin/open surface coverage remains limited; no arbitrary real-photo qualification',
        'stages':{
            'feature_cpu':stage('24-view synthetic main:107734 saved centers,0 excluded; independent white/black/half-plane probes. Descriptor footprints are not qualified.',[
                main/'prepare/mask-keypoints.json',ROOT/'.local/tests-3C/features-native-728b2ee4-833c-4606-aed0-a5200a07d524/report.json']),
            'orientation_warp_cpu':stage('All8 EXIF cases and actual COLMAP controls; main24 final-camera masks. Pinhole forced-resize mismatch is rejected.',[
                ROOT/'.local/tests-3C/editor-cpu-d29f1f7a-4d86-4f41-be56-ff87f806f3ae/report.json',ROOT/'.local/tests-3C/colmap-warp-controls-2c43b3ef-848d-4e8d-b2fc-6700d95ae751/report.json',main/'prepare/undistorted/masks/mask-warp-report.json']),
            'dense_cpu':stage('Actual CPU depth/fusion on the same accepted sparse preparation,24 saved maps; ignored depth/normal/confidence exactly0. Reference pixel scope.',[
                cpu/'report.json',cpu/'mask-depth-report.json',cpu/'mask-scene-dense.json']),
            'dense_cuda':stage('Actual RTX3080 CUDA depth/fusion,24 saved maps; ignored depth/normal/confidence exactly0. Filtering after GPU computation, not skipped GPU work.',[
                main/'dense/report.json',main/'dense/mask-depth-report.json',main/'dense/mask-scene-dense.json']),
            'texturing_cpu':stage('Both actual textured masters plus controlled exclusion/color tests; true black is valid RGB and missing required masks fail.',[
                main/'dense/report.json',cpu/'report.json',ROOT/'.local/tests-3C/backend-mask-audit-c3aba72b-0f5d-4433-86e8-788b123b3e9b/report.json'])}}
    path=directory/'stage-support.json';path.write_text(json.dumps(support,indent=2),encoding='utf-8')
    config['photo_mask_qualification']={'path':str(path),'sha256':sha(path)}
    (runtime/'config.json').write_text(json.dumps(config,indent=2),encoding='utf-8')
    (directory/'binding-receipt.json').write_text(json.dumps({'previous_runtime_sha256':sha(original),'runtime_sha256':sha(runtime/'config.json'),'qualification':config['photo_mask_qualification'],'global_configuration_modified':False},indent=2),encoding='utf-8')
    print(path)
if __name__=='__main__':main()
