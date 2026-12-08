"""One preregistered unmasked common-worker control with incremental local resource samples."""
import argparse,hashlib,json
from pathlib import Path
from lod_runtime_3b1 import Run

def main(a):
    run=Run(a.runtime,a.output);run.cli=Path(__file__).resolve().parents[1]/'out/build-3C/obliqforge-cli.exe'
    run.report['cli_sha256']=hashlib.sha256(run.cli.read_bytes()).hexdigest()
    try:
        params=json.loads(a.request.read_text(encoding='utf-8-sig'))
        assert params['profile']=='cuda-masks-v1' and params['mask_mode']=='unmasked' and 'mask_set' not in params
        run.step('reconstruct',params);run.report['state']='passed'
    except Exception as error:run.report.update(state='failed',error=repr(error));raise
    finally:run.save();print(run.output/'report.json')
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for key in ('runtime','request','output'):parser.add_argument('--'+key,type=Path,required=True)
    main(parser.parse_args())
