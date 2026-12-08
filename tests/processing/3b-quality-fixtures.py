"""LOD quality independence: parent quad limits are provenance, not new tri gates."""
import argparse,copy,json,sys,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
from quality import build_quality

def main(output):
    output=Path(output);assert not output.exists();output.mkdir(parents=True)
    source={'quality':{'geometry':{'status':'quality_limited'},'normal_transfer':{'status':'passed'},
        'normal_fidelity':{'status':'quality_limited'},'uv_validity':{'status':'passed'},'uv_efficiency':{'status':'measured'},
        'export_structure':{'status':'passed'},'limitations':[
            {'code':'QUAD_PRODUCT_GUIDANCE','stage':'geometry','severity':'quality_limited'},
            {'code':'NORMAL_DETAIL_ALIASING','stage':'normal','severity':'quality_limited'}]}}
    untouched=copy.deepcopy(source);cases=[]
    error={'passed':True,'source_diagonal':4.5,'high_to_low':{'p95':.001,'maximum_sampled':.003},'low_to_high':{'p95':.001,'maximum_sampled':.003}}
    new={'optimization':{'surface_error':error,'quality_status':'passed'},'lod_metadata':{'source_quality':copy.deepcopy(source['quality'])}}
    own=build_quality('lod_optimize',new,source,'LOD0')
    assert own['geometry']['status']=='passed' and own['normal_fidelity']['status']=='not_evaluated'
    assert own['uv_validity']['status']=='not_evaluated' and own['export_structure']['status']=='not_evaluated'
    assert not any(x['code'] in ('QUAD_PRODUCT_GUIDANCE','NORMAL_DETAIL_ALIASING') for x in own['limitations'])
    assert source==untouched and new['lod_metadata']['source_quality']==source['quality']
    cases.append({'case':'new_triangle_level_does_not_inherit_quad_budget_or_old_maps','passed':True})
    limited=copy.deepcopy(new);limited['optimization']['surface_error']['passed']=False;limited['optimization']['surface_error']['high_to_low']['p95']=.003
    limited['optimization']['quality_status']='quality_limited';geometry=build_quality('lod_optimize',limited,source,'LOD0')
    uv=build_quality('unwrap_uv',{'uv':{'status':'passed','raster_overlap_fraction':0,'raster_coverage_fraction':.45}},
                     {'quality':geometry},'new_geometry')
    assert uv['geometry']['status']=='quality_limited' and uv['uv_validity']['status']=='passed'
    cases.append({'case':'high_reference_geometry_limit_survives_fresh_uv','passed':True})
    baked=build_quality('bake_textures',{'bake':{'normal_validation':{'p95_degrees':.5,'samples':8192,
        'continuous_surface_aliasing':{'p95_degrees':20,'samples':8192}}}}, {'quality':uv},'new_uv')
    assert baked['geometry']['status']=='quality_limited' and baked['normal_fidelity']['status']=='passed'
    assert not any(x['code']=='NORMAL_DETAIL_ALIASING' for x in baked['limitations'])
    cases.append({'case':'fresh_normal_metrics_replace_only_map_lane','passed':True})
    (output/'report.json').write_text(json.dumps({'state':'passed','cases':cases,'result_quality':baked},indent=2),encoding='utf-8')
    print(output/'report.json')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);a=p.parse_args();main(a.output)
