"""Create application DTOs in a NEW folder from an immutable render receipt."""
import argparse
import hashlib
import json
from pathlib import Path


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--fixture',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    fixture=args.fixture.resolve();output=args.output.resolve();output.mkdir(parents=True,exist_ok=False)
    receipt=json.loads((fixture/'render-receipt.json').read_text())
    if receipt['status']!='passed' or receipt['views']!=24:raise ValueError('Render is not complete')
    entries=[];mapping={};hashes={}
    for item in receipt['images']:
        image=fixture/'images'/item['name'];mask=fixture/'masks'/item['name']
        if sha(image)!=item['image_sha256'] or sha(mask)!=item['mask_sha256']:raise ValueError('Fixture bytes changed')
        entries.append({'image_id':item['image_sha256'],'state':'masked','mask_path':str(mask),
                        'mask_sha256':item['mask_sha256'],'binary_policy':'strict'})
        mapping[item['image_sha256']+'.png']=item['name']
    documents={'mask-import.json':{'schema_version':1,'coordinate_frame':'exif-upright-v1','name':'Synthetic object masks v1','images':entries},
               'unmasked-import.json':{'schema_version':1,'coordinate_frame':'exif-upright-v1','name':'Synthetic explicit unmasked control v1',
                   'images':[{'image_id':item['image_id'],'state':'unmasked'} for item in entries]},
               'computational-to-fixture.json':mapping}
    for name,data in documents.items():
        path=output/name;path.write_text(json.dumps(data,indent=2)+'\n');hashes[name]=sha(path)
    report={'schema_version':1,'status':'passed','render_receipt_sha256':sha(fixture/'render-receipt.json'),
            'adapter_sha256':sha(__file__),'images':len(entries),'files':hashes,
            'change':'Application DTO envelope only; source RGB, binary masks, cameras, criteria and historical fixture metadata unchanged'}
    (output/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'status':'passed','output':str(output),'mask_manifest_sha256':hashes['mask-import.json']}))


if __name__=='__main__':main()
