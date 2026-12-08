"""Existing managed-worker entry point for export-only FBX operations."""
import sys
sys.dont_write_bytecode=True
import argparse
import json
from pathlib import Path
import re
import time
import traceback
sys.path.insert(0,str(Path(__file__).resolve().parent))
from fbx_profiles import require, digest, CRITERIA_PATH
from fbx_adapter import export_fbx,validate_fbx,write,inventory


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--request',type=Path,required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:]);request=json.loads(args.request.read_text(encoding='utf-8-sig'))
    out=Path(request['output_directory']).resolve()
    require(not out.exists() or not any(out.iterdir()),'FBX_NEW_OUTPUT_REQUIRED');out.mkdir(parents=True,exist_ok=True)
    started=time.monotonic();operation=request['operation']
    try:
        if operation=='export_fbx':result=export_fbx(request,out)
        elif operation=='validate_fbx':result=validate_fbx(request,out)
        elif operation=='package_fbx_bundle':
            from fbx_package import package_fbx_bundle
            result=package_fbx_bundle(request,out)
        else:raise ValueError('FBX_UNSUPPORTED_OPERATION')
        result.update(schema_version=1,operation=operation,adapter='fbx-static-portable/1',seconds=time.monotonic()-started,
                      criteria_sha256=digest(CRITERIA_PATH),files=inventory(out))
        write(out/'result.json',result)
        print(json.dumps({'state':result['state'],'operation':operation,'seconds':result['seconds']}),flush=True)
    except Exception as error:
        code=str(error).split(':',1)[0]
        if re.fullmatch(r'[A-Z][A-Z0-9_]+',code) is None:code='FBX_PROCESS_FAILED'
        result={'schema_version':1,'state':'failed','operation':operation,'error_code':code,'error':str(error),
                'seconds':time.monotonic()-started,'traceback':traceback.format_exc(),'criteria_sha256':digest(CRITERIA_PATH)}
        write(out/'result.json',result);raise


if __name__=='__main__':main()
