"""Float-preserving display files from independently imported FBX topology."""
import hashlib
from pathlib import Path
import numpy as np
from fbx_profiles import require, digest


POLICY='serialized-fbx-basis-on-verified-imported-corners/1'


def preserve_basis(raw_reference, imported, mapping):
    result={key:value.copy() for key,value in imported.items()}
    order=(np.arange(3)[None,:]+mapping[:,1,None])%3
    for key in ('normals','tangents','bitangents'):
        result[key]=np.take_along_axis(raw_reference[key][mapping[:,0]],order[:,:,None],axis=1)
    return result


def measure_native_basis(raw_reference, imported, mapping, criteria):
    expected=preserve_basis(raw_reference,imported,mapping);fields={};errors={};valid=np.ones(imported['uv'].shape[:2],bool)
    for key in ('normals','tangents','bitangents'):
        values=imported[key];finite=np.isfinite(values).all(axis=-1);length=np.linalg.norm(values,axis=-1)
        bad=~finite|(length<=1e-12);valid&=~bad
        fields[key]={'invalid_corners':int(np.count_nonzero(bad)),'nonfinite_corners':int(np.count_nonzero(~finite)),
            'zero_or_nearzero_corners':int(np.count_nonzero(finite&(length<=1e-12))),
            'examples_triangle_corner':np.argwhere(bad)[:16].tolist()}
        errors[key+'_l2']=float(np.linalg.norm(values-expected[key],axis=-1).max()) if finite.all() else None
    native_sign=np.sign(np.sum(np.cross(imported['normals'],imported['tangents'])*imported['bitangents'],axis=-1))
    expected_sign=np.sign(np.sum(np.cross(expected['normals'],expected['tangents'])*expected['bitangents'],axis=-1))
    valid&=np.isfinite(native_sign)&(np.abs(native_sign)==1)
    invalid=int(np.count_nonzero(~valid));mismatch=int(np.count_nonzero(valid&(native_sign!=expected_sign)))
    passed=not invalid and not mismatch and errors['normals_l2']<=criteria['corner_normal_l2_max'] and max(errors['tangents_l2'],errors['bitangents_l2'])<=criteria['corner_tangent_l2_max']
    return {'status':'failed_invalid_basis' if invalid else 'passed' if passed else 'failed_tolerance',
        'maximum_errors':errors,'invalid_basis_corners':invalid,'fields':fields,
        'handedness':{'checked_corners':int(np.count_nonzero(valid)),'unavailable_corners':invalid,'mismatched_corners':mismatch},
        'normal_threshold_l2':criteria['corner_normal_l2_max'],'tangent_threshold_l2':criteria['corner_tangent_l2_max'],
        'scope':'Actual independent legacy Blender import before preservation; invalid values remain invalid, never synthesized; max errors null if any native values are nonfinite'}


def export_float_viewer(data, out, materials, criteria):
    """No mesh normals setter, topology operation or Blender recomputation."""
    names=[f'material_{index:03d}' for index in range(len(materials))]
    mtl=[]
    for name,item in zip(names,materials):
        color=Path(item['maps']['color']['path']).name
        mtl.extend([f'newmtl {name}','Ka 0 0 0','Kd 1 1 1','Ks 0 0 0','d 1.000000',f'map_Kd {color}',''])
    (out/'model.mtl').write_text('\n'.join(mtl),encoding='utf-8')
    with (out/'model.obj').open('w',encoding='ascii',newline='\n',buffering=1024*1024) as stream:
        stream.write('# Independently imported FBX geometry with mapped serialized FBX basis\nmtllib model.mtl\n')
        np.savetxt(stream,data['vertices'],fmt='v %.9g %.9g %.9g')
        np.savetxt(stream,data['uv'].reshape(-1,2),fmt='vt %.9g %.9g')
        np.savetxt(stream,data['normals'].reshape(-1,3),fmt='vn %.9g %.9g %.9g')
        current=-1
        for index,face in enumerate(data['triangles']):
            material=int(data['materials'][index]);require(0<=material<len(names),'FBX_VIEWER_MATERIAL_INDEX')
            if material!=current:stream.write('usemtl '+names[material]+'\n');current=material
            first=index*3+1
            stream.write('f '+' '.join(f'{int(vertex)+1}/{first+corner}/{first+corner}' for corner,vertex in enumerate(face))+'\n')
    signs=np.sign(np.sum(np.cross(data['normals'],data['tangents'])*data['bitangents'],axis=-1))
    require(np.all(np.abs(signs)==1),'FBX_VIEWER_TANGENT_SIGN')
    packed=np.column_stack((data['tangents'].reshape(-1,3),signs.ravel())).astype('<f4')
    packed.tofile(out/'viewer-tangents.bin')
    # Read the actual written text/bytes back without custom-normal compression.
    parsed={'v':[],'vt':[],'vn':[]};faces=[];face_materials=[];active=None
    for line in (out/'model.obj').read_text(encoding='ascii').splitlines():
        fields=line.split()
        if not fields:continue
        if fields[0] in parsed:parsed[fields[0]].append([float(value) for value in fields[1:]])
        elif fields[0]=='usemtl':active=names.index(fields[1])
        elif fields[0]=='f':
            faces.append([[int(value)-1 for value in corner.split('/')] for corner in fields[1:]])
            face_materials.append(active)
    faces=np.asarray(faces,np.int32);corners=np.arange(len(faces)*3).reshape(-1,3)
    require(np.array_equal(faces[:,:,0],data['triangles']) and np.array_equal(faces[:,:,1],corners) and
            np.array_equal(faces[:,:,2],corners) and np.array_equal(face_materials,data['materials']), 'FBX_VIEWER_CORNER_MAPPING_CHANGED')
    xyz=np.asarray(parsed['v']);uv=np.asarray(parsed['vt']);normal=np.asarray(parsed['vn'])
    tangent=np.fromfile(out/'viewer-tangents.bin',dtype='<f4').reshape(-1,4)
    diagonal=float(np.linalg.norm(np.ptp(data['vertices'],axis=0)))
    measured={'positions_diagonal':float(np.linalg.norm(xyz-data['vertices'],axis=1).max()/diagonal),
        'uv':float(np.max(np.abs(uv-data['uv'].reshape(-1,2)))),
        'normals_l2':float(np.linalg.norm(normal-data['normals'].reshape(-1,3),axis=1).max()),
        'tangents_l2':float(np.linalg.norm(tangent[:,:3]-data['tangents'].reshape(-1,3),axis=1).max())}
    require(measured['positions_diagonal']<=criteria['direct_expected_position_diagonal_max'] and
            measured['uv']<=criteria['corner_uv_absolute_max'] and
            measured['normals_l2']<=criteria['corner_normal_l2_max'] and
            measured['tangents_l2']<=criteria['corner_tangent_l2_max'] and
            np.array_equal(tangent[:,3],signs.ravel()),'FBX_VIEWER_SERIALIZATION_CHANGED')
    return {'obj':'model.obj','tangents':'viewer-tangents.bin',
        'tangent_format':'float32le xyzw per OBJ face corner; w=bitangent_sign','physical_scale_known':False}, {
        'status':'passed','policy':POLICY,'maximum_errors':measured,'triangles':len(faces),
        'obj_sha256':digest(out/'model.obj'),'tangents_sha256':digest(out/'viewer-tangents.bin'),
        'corner_basis_sha256':hashlib.sha256(data['normals'].tobytes()+data['tangents'].tobytes()+data['bitangents'].tobytes()).hexdigest()}
