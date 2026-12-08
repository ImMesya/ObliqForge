"""Analytic open two-atlas crease fixture; no reconstruction or QuadriFlow claim."""
import argparse,math,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,numpy as np
from geometry import arrays,active,compare,copy_object,hash_geometry,hash_uv,require,sha,stats,triangulate,write
from artifact_io import clear,color_material,export_obj,material_inventory,save_state
from quad_geometry import native_signature,native_topology,render_copy,save_quad_state,native_wire
from lod_pipeline import sharp_segments,enforce_shading
from engine import optimize

def surface(n,name):
    xyz=[]
    for j in range(n+1):
        y=-1+2*j/n
        for i in range(n+1):
            x=-1+2*i/n;z=.22*abs(x)+.04*math.sin(math.pi*x)*math.cos(math.pi*y)+.02*y*y
            xyz.append((x,y,z))
    faces=[]
    for j in range(n):
        for i in range(n):
            a=j*(n+1)+i;faces.append((a,a+1,a+n+2,a+n+1))
    mesh=bpy.data.meshes.new(name);mesh.from_pydata(xyz,[],faces);mesh.update();obj=bpy.data.objects.new(name,mesh);bpy.context.scene.collection.objects.link(obj)
    for color,label in [((.65,.05,.025),'red'),((.025,.08,.65),'blue')]:mesh.materials.append(color_material('analytic_'+label,color))
    for polygon in mesh.polygons:polygon.use_smooth=True;polygon.material_index=int(polygon.center.y>=0)
    for edge in mesh.edges:
        a,b=(mesh.vertices[k].co for k in edge.vertices)
        edge.use_edge_sharp=abs(a.x)<1e-7 and abs(b.x)<1e-7
    uv=mesh.uv_layers.new(name='AnalyticUV')
    for loop in mesh.loops:
        co=mesh.vertices[loop.vertex_index].co;uv.data[loop.index].uv=((co.x+1)/2,(co.y+1)/2)
    mesh.update();return obj

def main(out):
    out=Path(out).resolve();require(not out.exists(),'NEW_OUTPUT_REQUIRED');out.mkdir(parents=True);clear()
    criteria=__import__('json').loads((ROOT/'src/processing/criteria.json').read_text())
    high=surface(48,'prepared_high');triangulate(high);highdir=out/'prepared';highdir.mkdir()
    display=export_obj(high,highdir);save_state(high,highdir)
    result={'schema_version':1,'state':'completed','kind':'prepared_mesh','physical_scale_known':False,
        'fixture':'Analytic open folded surface, two colored atlases, smooth faces and explicit central sharp crease; not a photogrammetry scan',
        'statistics':stats(high,True),'source_materials':material_inventory(high),'display':display,'quality_status':'passed',
        'geometry_sha256':hash_geometry(high),'uv_sha256':hash_uv(high),'validation':{'status':'passed','previews':[]}}
    result['files']={p.name:sha(p) for p in highdir.iterdir() if p.is_file()};write(highdir/'result.json',result)
    high.name='prepared_high'
    native=surface(24,'native_control');render,mapping,contract=render_copy(native);quad=out/'quad';quad.mkdir()
    display=export_obj(render,quad);display['native_wire']=native_wire(native,quad);save_quad_state(native,render,mapping,quad)
    result={'schema_version':1,'state':'completed','kind':'quad_mesh','fixture':'Analytically authored LOD0 native control; QuadriFlow was not run',
        'physical_scale_known':False,'quality_status':'passed','native_topology':native_topology(native),'triangulation':contract,
        'statistics':stats(render),'geometry_sha256':hash_geometry(render),'uv_sha256':hash_uv(render),'display':display,
        'remesh':{},'source_materials':material_inventory(native),'validation':{'status':'passed','previews':[]}}
    result['files']={p.name:sha(p) for p in quad.iterdir() if p.is_file()};write(quad/'result.json',result)
    # Actual pinned RNA and zero-weight behavior, not a property-name assertion.
    test=copy_object(render,'collapse_behavior');modifier=test.modifiers.new('RNA_probe','DECIMATE')
    props={}
    for name in ('decimate_type','ratio','use_collapse_triangulate','use_symmetry','vertex_group','invert_vertex_group','vertex_group_factor','delimit'):
        p=modifier.bl_rna.properties[name];props[name]={'type':p.type,'description':p.description}
        if p.type=='ENUM':props[name]['enum']=[x.identifier for x in p.enum_items]
    test.modifiers.remove(modifier);edges,segments=sharp_segments(native)
    optimization=optimize(test,600,criteria,set(map(int,edges.ravel())))
    shading=enforce_shading(test,segments);require(shading['protected_coordinates_exact'],'SHARP_FIXTURE_FAILED')
    topology=native_topology(test);require(topology['closed_boundary_loops']==1 and topology['components']==1 and topology['structurally_valid'],'OPEN_FIXTURE_CHANGED')
    normals=np.empty(len(test.data.corner_normals)*3,np.float32);test.data.corner_normals.foreach_get('vector',normals)
    require(np.isfinite(normals).all(),'FIXTURE_NORMALS_NONFINITE')
    from diagnostics import adjacency
    graph=adjacency(test);marked_keys={tuple(sorted(e.vertices)) for e in test.data.edges if e.use_edge_sharp}
    crease_rows=[i for i,pair in enumerate(graph['vertex_pairs']) if tuple(pair) in marked_keys]
    require(len(crease_rows)==24 and not graph['normal_equal'][crease_rows].any(),'FIXTURE_SHARP_NORMALS_LOST')
    report={'state':'passed','blender_version':bpy.app.version_string,'blender_build_hash':bpy.app.build_hash.decode(),
        'scope':'Actual pinned COLLAPSE RNA/behavior plus analytic source creation; full UV/bake/export route is a separate test',
        'rna':props,'geometry_source_triangles':stats(render)['triangles'],'optimization':optimization,'shading':shading,
        'marked_edges_with_verified_corner_normal_discontinuity':len(crease_rows),
        'topology':topology,'prepared':str(highdir),'native_control':str(quad),'criteria_sha256':sha(ROOT/'src/processing/criteria.json'),
        'hard_boundary_policy':'Explicit sharp crease endpoints have0 collapse group weight; verify exact surviving segments, smooth new faces with crease sharp',
        'closed_hard_boundary_guarantee':'Fixture-specific locked marked segments; unmarked thin details may be quality_limited'}
    write(out/'report.json',report);print(out/'report.json')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.output)
