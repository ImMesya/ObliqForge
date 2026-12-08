"""Public FBX inventory/ZIP with independently relocated per-level imports."""
import json
import re
import zipfile
from pathlib import Path

from fbx_profiles import require, digest, CRITERIA_PATH
from fbx_io import relative_path, contained
from fbx_adapter import read, inventory, activate, import_portable


def public_strings(value):
    if isinstance(value, str):
        require(not re.search(r'(^|[\s"\'])\b[A-Za-z]:[\\/]', value) and not value.startswith('\\\\'), 'FBX_PUBLIC_ABSOLUTE_PATH')
    elif isinstance(value, dict):
        for key, child in value.items():public_strings(key);public_strings(child)
    elif isinstance(value, list):
        for child in value:public_strings(child)


def package_fbx_bundle(request, out):
    execution=activate(request.get('blender_binding'));source=Path(request['source_directory']);anchor=read(source/'SHA256SUMS.json')
    require(anchor.get('schema_version')==1 and isinstance(anchor.get('files'),dict),'FBX_PACKAGE_INVENTORY_SCHEMA')
    actual=inventory(source);expected=anchor['files']
    require(set(actual)==set(expected)|{'SHA256SUMS.json'},'FBX_PACKAGE_MEMBER_SET_CHANGED')
    for name,value in expected.items():require(digest(contained(source,name))==value,'FBX_PACKAGE_FILE_CHANGED: '+name)
    for path in source.rglob('*'):
        require(not path.is_symlink() and not (hasattr(path,'is_junction') and path.is_junction()),'FBX_PACKAGE_LINK_REJECTED')
        if path.is_file():
            require(path.suffix.lower() not in ('.blend','.py','.ps1','.exe','.dll','.npz','.mvs','.dmap','.sqlite'), 'FBX_PRIVATE_FILE_IN_PACKAGE')
            if path.suffix.lower()=='.json':public_strings(read(path))
    if (source/'fbxlods.json').is_file():
        lods=read(source/'fbxlods.json')
        require(lods.get('schema_version')==1 and lods.get('kind')=='obliqforge_fbx_lod_set','FBX_LOD_SCHEMA')
        levels=lods['levels'];indices=[entry['index'] for entry in levels]
        require(indices==list(range(len(levels))) and all(entry['original_index']==entry['index'] for entry in levels),'FBX_LOD_IDENTITY_CHANGED')
        for entry in levels:
            require(digest(contained(source,entry['viewer_manifest']))==entry['viewer_manifest_sha256'],'FBX_VIEWER_MANIFEST_CHANGED')
            for item in entry['files']:
                path=contained(source,item['path']);require(digest(path)==item['sha256'] and path.stat().st_size==item['bytes'],'FBX_LOD_MEMBER_CHANGED')
    else:
        require((source/'export.json').is_file(),'FBX_PACKAGE_TYPE_REQUIRED')
        levels=[{'index':0,'original_index':0,'paths':{'fbx':'asset.fbx'}}]
    archive=out/'bundle.zip'
    with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6,allowZip64=True) as bundle:
        for name in sorted(actual):bundle.write(contained(source,name),arcname=relative_path(name))
    relocated=out/'Независимая распаковка FBX';relocated.mkdir()
    with zipfile.ZipFile(archive) as bundle:
        require(bundle.testzip() is None,'FBX_ZIP_CRC_FAILED')
        names=bundle.namelist();require(len(names)==len(set(names)) and set(names)==set(actual),'FBX_ZIP_MEMBER_SET_CHANGED')
        for name in names:
            relative_path(name);target=relocated/name;target.parent.mkdir(parents=True,exist_ok=True)
            with bundle.open(name) as incoming, target.open('xb') as outgoing:
                while True:
                    block=incoming.read(8*1024*1024)
                    if not block:break
                    outgoing.write(block)
            require(digest(target)==actual[name],'FBX_ZIP_EXTRACTED_SHA_CHANGED')
    reports=[];criteria=read(CRITERIA_PATH)
    for level in levels:
        fbx=contained(relocated,level['paths']['fbx'])
        result=import_portable(fbx.parent,criteria,create_viewer=False)
        if 'actual_triangles' in level:require(result['statistics']['triangles']==level['actual_triangles'],'FBX_LOD_TRIANGLES_CHANGED')
        reports.append({'index':level['index'],'original_index':level['original_index'],'path':level['paths']['fbx'],**result})
    return {'state':'completed','kind':'fbx_package','archive':'bundle.zip','archive_sha256':digest(archive),
            'archive_bytes':archive.stat().st_size,'members':[{'path':name,'sha256':value,'bytes':(source/name).stat().st_size} for name,value in sorted(actual.items())],
            'validation':{'status':'passed','crc':'passed','exact_member_set':'passed','all_extracted_sha256':'passed',
                'levels':reports,'scope':'New Unicode extraction; every FBX actually imported with external search disabled and checked against raw attributes/material contracts'},
            'execution_policy':execution,'unreal_import':'unverified'}
