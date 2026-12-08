"""Small actual native UV calibration, exhaustive-distance and serialization fixtures."""
import argparse,copy,json,math,sys,time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,numpy as np
import uv_clearance as clearance
from artifact_io import clear,color_material,save_state
from diagnostics import padding_measure,signature,uv_metrics
from geometry import active,copy_object,require,sha,uv_check,write


def fixture(name,count=6):
    """Disconnected geometric islands sharing initial UV coordinates intentionally."""
    shapes=[([(0,0),(2,0),(2,.5),(.5,.5),(.5,2),(0,2)],[(0,1,3),(1,2,3),(0,3,5),(3,4,5)]),
            ([(0,0),(3,0),(.2,.2)],[(0,1,2)]),
            ([(0,0),(1.2,0),(1.2,1),(0,1)],[(0,1,2),(0,2,3)]),
            ([(0,0),(1,0),(.8,1.6),(.2,1.6)],[(0,1,2),(0,2,3)])]
    vertices=[];faces=[];coordinates=[];groups=[]
    for index in range(count):
        points,triangles=shapes[index%len(shapes)];start=len(vertices)
        angle=index*.21;rotation=np.array([[math.cos(angle),-math.sin(angle)],[math.sin(angle),math.cos(angle)]])
        points=np.array(points,float)*(1+index*.09);points=points@rotation.T
        vertices.extend((float(p[0]+index*5),float(p[1]),float((index%3)*.25)) for p in points)
        coordinates.extend(points.tolist())
        for triangle in triangles:faces.append(tuple(start+i for i in triangle));groups.append(index)
    mesh=bpy.data.meshes.new(name);mesh.from_pydata(vertices,[],faces);mesh.update()
    obj=bpy.data.objects.new(name,mesh);bpy.context.scene.collection.objects.link(obj)
    for label,color in [('warm',(.6,.15,.03)),('cool',(.03,.15,.6))]:mesh.materials.append(color_material(name+label,color))
    for polygon,index in zip(mesh.polygons,groups):polygon.use_smooth=True;polygon.material_index=index%2
    layer=mesh.uv_layers.new(name='FixtureUV')
    for loop in mesh.loops:layer.data[loop.index].uv=coordinates[loop.vertex_index]
    return obj


def brute_minimum(obj,resolution):
    segments,groups,_,_,_=clearance.boundary_data(obj,resolution);best=None;count=0
    for i in range(len(segments)):
        other=np.array([j for j in range(i+1,len(segments)) if groups[i]!=groups[j]],np.int32)
        if not len(other):continue
        a=np.broadcast_to(segments[i,0],(len(other),2));b=np.broadcast_to(segments[i,1],(len(other),2))
        value=float(clearance.segment_distances(a,b,segments[other,0],segments[other,1]).min())
        best=value if best is None else min(best,value);count+=len(other)
    return best,count


def separated_triangles(gap,resolution=256):
    obj=fixture('Known_gap',2)
    # New simple two-triangle geometry makes each chart unambiguous.
    mesh=bpy.data.meshes.new('Known_gap_mesh');mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0),(2,0,0),(3,0,0),(2,1,0)],[],[(0,1,2),(3,4,5)]);mesh.update();obj.data=mesh
    layer=mesh.uv_layers.new(name='KnownUV')
    pixels=np.array([(10,10),(30,10),(30,30),(30+gap,10),(50+gap,10),(30+gap,30)],float)/resolution
    for loop in mesh.loops:layer.data[loop.index].uv=pixels[loop.vertex_index]
    return obj


def main(output):
    output=Path(output).resolve();require(not output.exists(),'NEW_OUTPUT_REQUIRED');output.mkdir(parents=True);clear()
    criteria=json.loads((ROOT/'src/processing/criteria.json').read_text())
    report=dict(state='running',blender_version=bpy.app.version_string,blender_build_hash=bpy.app.build_hash.decode(),
        criteria_sha256=sha(ROOT/'src/processing/criteria.json'),cases=[],packing=[],scope='Small analytic UV fixtures only; no Buddha geometry, Decimate or bake')
    report['processing_sha256']={p.name:sha(p) for p in (ROOT/'src/processing').iterdir() if p.suffix in ('.py','.json')}
    def save():write(output/'report.json',report)
    save()
    try:
        rna=bpy.ops.uv.pack_islands.get_rna_type();properties={}
        for name in ('shape_method','margin_method','margin','rotate','rotate_method','scale','merge_overlap'):
            p=rna.properties[name];properties[name]=dict(type=p.type,description=p.description)
            if p.type=='ENUM':properties[name]['enum']=[dict(id=item.identifier,name=item.name,description=item.description) for item in p.enum_items]
        report['rna']=properties
        require('AABB' in [item['id'] for item in properties['shape_method']['enum']],'NATIVE_BOX_UNAVAILABLE')
        for count in (3,8,15):
            source=fixture('Concave_control_'+str(count),count);snapshot=clearance.chart_snapshot(source)
            for strategy in ('guarded_native_concave','guarded_native_box'):
                for guard in (0,1):
                    obj=copy_object(source,'Packing_control');clearance.restore_charts(obj,snapshot)
                    before=signature(obj,False);arguments=clearance.native_pack(obj,256,10,guard,strategy)
                    invariants=clearance.chart_invariants(obj,snapshot,256)
                    validation=uv_check(obj,256,10,criteria);measured=clearance.full_clearance(obj,256,10,guard)
                    brute,pairs=brute_minimum(obj,256)
                    require(abs(measured['observed_minimum_gap_pixels']-brute)<1e-9,'BROAD_PHASE_WRONG_MINIMUM')
                    require(measured['broad_phase']['all_possible_pairs']==pairs,'BROAD_PHASE_PAIR_ACCOUNTING')
                    for key in ('positions','triangulation','corner_normals','material_assignment'):require(signature(obj,False)[key]==before[key],'PACK_CHANGED_'+key)
                    if guard==1:require(measured['status']=='passed','GUARDED_NATIVE_PACK_FIXTURE_FAILED')
                    report['packing'].append(dict(charts=count,strategy=strategy,guard=guard,required_padding_px=10,bake_dilation_px=10,
                        native_arguments=arguments,validation=validation,clearance=measured,brute_force_minimum=brute,brute_force_pairs=pairs,
                        chart_invariants=invariants,uv_metrics=uv_metrics(obj,256)))
                    bpy.data.objects.remove(obj,do_unlink=True);save()
            bpy.data.objects.remove(source,do_unlink=True)
        report['chosen_fallback']='guarded_native_box';save()
        # Exact threshold remains19.95px; guard is not part of this postcondition.
        for gap,accepted in ((19.94,False),(19.96,True)):
            obj=separated_triangles(gap);measured=clearance.full_clearance(obj,256,10,1)
            require((measured['status']=='passed')==accepted,'GAP_THRESHOLD_CHANGED')
            report['cases'].append(dict(case='gap_'+str(gap),passed=True,clearance=measured));bpy.data.objects.remove(obj,do_unlink=True)
        for name,expected in [('out_of_bounds','UV_OUT_OF_BOUNDS'),('invalid_nan','UV_NONFINITE'),('zero_area','UV_ZERO_AREA'),('overlap','UV_OVERLAP')]:
            obj=separated_triangles(22);uv=obj.data.uv_layers.active.data
            if name=='out_of_bounds':uv[0].uv=(-.1,.1)
            elif name=='invalid_nan':uv[0].uv=(float('nan'),.1)
            elif name=='zero_area':
                for i in range(3):uv[i].uv=(.1,.1)
            else:
                for i in range(3):uv[i+3].uv=uv[i].uv.copy()
            try:uv_check(obj,256,10,criteria)
            except ValueError as error:require(str(error)==expected,'UNEXPECTED_NEGATIVE_ERROR');report['cases'].append(dict(case=name,passed=True,error=str(error)))
            else:raise AssertionError('Negative accepted: '+name)
            bpy.data.objects.remove(obj,do_unlink=True)
        for fallback in (False,True):
            obj=fixture('Full_profile',8);original=clearance.native_pack
            if fallback:
                def injected(obj,resolution,required,guard,strategy):
                    arguments=original(obj,resolution,required,guard,strategy)
                    if strategy=='guarded_native_concave':
                        values=np.empty(len(obj.data.loops)*2,np.float32);obj.data.uv_layers.active.data.foreach_get('uv',values)
                        obj.data.uv_layers.active.data.foreach_set('uv',values*.9+.05);obj.data.update()
                    return arguments
                clearance.native_pack=injected
            try:result=clearance.apply_clearance(obj,256,10,criteria,'preserve',1,10)
            finally:clearance.native_pack=original
            require(result['clearance']['applied_strategy']==('guarded_native_box' if fallback else 'guarded_native_concave'),'FALLBACK_ROUTE_UNEXPECTED')
            folder=output/('injected-clearance-fallback' if fallback else 'native-primary');folder.mkdir();save_state(obj,folder)
            serialized=clearance.verify_serialized(obj,folder,result,criteria)
            write(folder/'uv-result.json',result)
            report['cases'].append(dict(case='fallback_after_injected_uniform_shrink' if fallback else 'new_profile_primary',passed=True,
                serialization=serialized,uv_result_path=str(folder/'uv-result.json'),attempts=len(result['clearance']['attempts'])))
            bpy.data.objects.remove(obj,do_unlink=True);save()
        require(all(sha(ROOT/'src/processing'/name)==digest for name,digest in report['processing_sha256'].items()),'PROCESSING_CHANGED_DURING_FIXTURE')
        report['state']='passed'
    except Exception as error:
        report.update(state='failed',error=repr(error));raise
    finally:save();print(output/'report.json',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True,type=Path)
    main(parser.parse_args(sys.argv[sys.argv.index('--')+1:]).output)
