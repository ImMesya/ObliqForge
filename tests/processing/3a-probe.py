"""Pinned QuadriFlow RNA and bounded real native operator probe."""
import argparse,json,sys,time
from pathlib import Path
import bpy,bmesh

def main(out):
    out=Path(out);assert not out.exists();out.mkdir(parents=True)
    op=bpy.ops.object.quadriflow_remesh
    properties={}
    for p in op.get_rna_type().properties:
        if p.identifier=='rna_type':continue
        item={'type':p.type,'description':p.description}
        if hasattr(p,'default'):item['default']=p.default
        if p.type=='ENUM':item['items']=[x.identifier for x in p.enum_items]
        if hasattr(p,'hard_min'):item.update(min=p.hard_min,max=p.hard_max)
        properties[p.identifier]=item
    report={'blender':bpy.app.version_string,'rna':properties,'fixtures':{}}
    (out/'probe.json').write_text(json.dumps(report,indent=2))
    for kind in ('closed_asymmetric','open_surface'):
        bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
        if kind=='closed_asymmetric':
            bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3,radius=1)
            obj=bpy.context.object
            for v in obj.data.vertices:v.co.x*=1+.18*v.co.z;v.co.z*=1.3
        else:
            mesh=bpy.data.meshes.new('open');obj=bpy.data.objects.new('open',mesh);bpy.context.collection.objects.link(obj)
            bm=bmesh.new();bmesh.ops.create_grid(bm,x_segments=20,y_segments=20,size=1)
            for v in bm.verts:v.co.z=.1*v.co.x*v.co.x+.07*v.co.y
            bm.to_mesh(mesh);bm.free();bpy.context.view_layer.objects.active=obj;obj.select_set(True)
        obj.data.use_mirror_x=False;obj.data.use_mirror_y=False;obj.data.use_mirror_z=False
        before={'vertices':len(obj.data.vertices),'faces':len(obj.data.polygons)};start=time.monotonic()
        result=op(use_mesh_symmetry=False,use_preserve_sharp=False,use_preserve_boundary=True,
                  preserve_attributes=False,mode='FACES',target_faces=120,seed=17)
        bm=bmesh.new();bm.from_mesh(obj.data)
        report['fixtures'][kind]={'operator_return':sorted(result),'before':before,'vertices':len(obj.data.vertices),
            'faces':len(obj.data.polygons),'quads':sum(len(f.vertices)==4 for f in obj.data.polygons),
            'boundary_edges':sum(e.is_boundary for e in bm.edges),'wall_seconds':time.monotonic()-start}
        bm.free();(out/'probe.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.output)
