"""Actual UV profiles and production bake-key helper, without performing any bake."""
import argparse,ast,copy,hashlib,importlib.util,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy
from artifact_io import clear
from baking import bake_cache_identities
from diagnostics import signature
from geometry import copy_object,require,sha,write
from lod_pipeline import lod_bake_binding
from quad_pipeline import tangent_execution_policy
from uv_profiles import apply_profile


def load_fixture():
    path=Path(__file__).with_name('3b1-uv-clearance-fixtures.py')
    spec=importlib.util.spec_from_file_location('uv_fixture_shapes',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.fixture


def pinned_original_identity(path):
    """Execute the original key-only AST block, with no original bake statements."""
    spec=importlib.util.spec_from_file_location('original_pinned_baking',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    tree=ast.parse(path.read_text());function=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='bake_maps')
    def assigns(node,name):return isinstance(node,ast.Assign) and any(isinstance(target,ast.Name) and target.id==name for target in node.targets)
    begin=next(i for i,node in enumerate(function.body) if assigns(node,'keys_base'))
    end=next(i for i,node in enumerate(function.body) if assigns(node,'map_results'))
    loop=next(node for node in function.body[end:] if isinstance(node,ast.For) and isinstance(node.target,ast.Name) and node.target.id=='kind')
    key_end=next(i for i,node in enumerate(loop.body) if assigns(node,'key'))+1
    wrapper=ast.parse('def original_identity(high,low,parameters,device,binding_identity,binding_kind,scene):\n resolution=int(parameters.get("resolution",2048))\n padding=int(parameters.get("padding_px",8))\n result={}\n').body[0]
    wrapper.body.extend(copy.deepcopy(function.body[begin:end]))
    key_loop=copy.deepcopy(loop);key_loop.body=copy.deepcopy(loop.body[:key_end])
    key_loop.body.extend(ast.parse('result[kind]={"key":key,"key_data":key_data}').body)
    wrapper.body.append(key_loop);wrapper.body.extend(ast.parse('return result').body)
    code=ast.fix_missing_locations(ast.Module(body=[wrapper],type_ignores=[]))
    exec(compile(code,str(path)+'::key-only-ast','exec'),module.__dict__)
    return module.original_identity


def main(output):
    output=Path(output).resolve();require(not output.exists(),'NEW_OUTPUT_REQUIRED');output.mkdir(parents=True);clear()
    criteria=json.loads((ROOT/'src/processing/criteria.json').read_text());report=dict(state='running',cases=[],
        scope='Actual small UV runs and exact production map-key helper only; no bake/cache-hit/device qualification claimed',
        processing_sha256={p.name:sha(p) for p in (ROOT/'src/processing').iterdir() if p.suffix in ('.py','.json')})
    try:
        fixture=load_fixture();high=fixture('Immutable_high',8);high_before=signature(high,False)
        metadata=dict(lod0_artifact_id='fixture-lod0',lod0_manifest_sha256='fixture-lod0-sha',prepared_artifact_id='fixture-high',
            prepared_manifest_sha256='fixture-high-sha',source_surface={'fixture':'analytic source unchanged'})
        request=dict(high_artifact_id='fixture-high',high_manifest_sha256='fixture-high-sha',native_task_threads=1,
            execution_policy={'quad_tangent_policy':'serial-native-mikk-v1'})
        parameters=dict(resolution=256,padding_px=10,ray_distance_ratio=.01,cage_extrusion_ratio=.005,ao_distance_ratio=.05,samples=32,seed=17)
        scene=bpy.context.scene;scene.cycles.samples=32;scene.cycles.seed=17
        old_path=ROOT/'.local/processing-packages/6777c676-76b2-466e-9dc2-c2e320e209ee/baking.py'
        require(sha(old_path)=='589a29df547e5e27d561a8aad0444c3cbf22528d5cba4662a432c3cdc34987df','LEGACY_REFERENCE_CHANGED')
        old_identity=pinned_original_identity(old_path);report['legacy_key_ast_reference']=dict(path=str(old_path),sha256=sha(old_path))
        for label,profile,guard in [('legacy','smart66-concave-v2',None),('guard0','smart66-clearance-v1',0),('guard1','smart66-clearance-v1',1)]:
            obj=copy_object(high,'Low_'+label)
            uv=apply_profile(obj,256,10,criteria,profile,'preserve',packing_guard_px=guard,bake_dilation_px=None if guard is None else 10)
            policy=tangent_execution_policy(request,obj);binding=lod_bake_binding(obj,metadata,request,uv)
            identities=bake_cache_identities(high,obj,parameters,'CUDA',binding,'lod_binding',samples=scene.cycles.samples,seed=scene.cycles.seed)
            if label=='legacy':
                old=old_identity(high,obj,parameters,{'effective':'CUDA'},binding,'lod_binding',scene)
                for kind in identities:
                    normalized=copy.deepcopy(old[kind]['key_data'])
                    # Package hashes intentionally differ; compare the unchanged
                    # legacy construction under the same explicit version binding.
                    normalized['scripts']=identities[kind]['key_data']['scripts']
                    require(normalized==identities[kind]['key_data'],'LEGACY_KEY_DATA_SEMANTICS_CHANGED')
                    require(hashlib.sha256(json.dumps(normalized,sort_keys=True).encode()).hexdigest()==identities[kind]['key'],'LEGACY_KEY_HASH_SEMANTICS_CHANGED')
                report['legacy_key_equivalence']='passed; all original key data fields identical after explicit scripts-version binding normalization; old package hashes are not ignored in actual production keys'
            report['cases'].append(dict(label=label,profile=profile,guard=guard,uv_sha256=signature(obj,False)['uv'],
                geometry_invariants={k:signature(obj,False)[k] for k in ('positions','triangulation','corner_normals','material_assignment')},
                tangent_policy=policy,uv_policy=uv.get('clearance'),map_identities=identities))
            bpy.data.objects.remove(obj,do_unlink=True);write(output/'report.json',report)
        legacy,zero,one=report['cases']
        require(zero['uv_sha256']!=one['uv_sha256'],'GUARD_DID_NOT_CHANGE_UV')
        require(legacy['geometry_invariants']==zero['geometry_invariants']==one['geometry_invariants'],'UV_POLICY_CHANGED_GEOMETRY')
        for kind in ('mask','color','normal','ao'):
            require(legacy['map_identities'][kind]['key']!=one['map_identities'][kind]['key'],'POLICY_DID_NOT_INVALIDATE_MAP_KEY')
            require(zero['map_identities'][kind]['key']!=one['map_identities'][kind]['key'],'GUARD_DID_NOT_INVALIDATE_MAP_KEY')
        require(signature(high,False)==high_before,'HIGH_CHANGED')
        require(all(sha(ROOT/'src/processing'/name)==digest for name,digest in report['processing_sha256'].items()),'PROCESSING_CHANGED_DURING_FIXTURE')
        report.update(state='passed',all_four_map_keys_changed=True,geometry_and_high_unchanged=True,
            guard0_to1_uv_sha_changed=True,legacy_to_new_uv_sha_changed=legacy['uv_sha256']!=one['uv_sha256'])
    except Exception as error:report.update(state='failed',error=repr(error));raise
    finally:write(output/'report.json',report);print(output/'report.json',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True,type=Path)
    main(parser.parse_args(sys.argv[sys.argv.index('--')+1:]).output)
