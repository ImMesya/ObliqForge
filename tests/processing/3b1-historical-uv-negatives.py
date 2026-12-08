"""Read-only legacy failed UV snapshots remain negative under unchanged gates."""
import argparse,json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy
from artifact_io import clear
from diagnostics import padding_measure,signature
from geometry import require,sha,uv_check,write
from uv_clearance import full_clearance


def main(output):
    output=Path(output).resolve();require(not output.exists(),'NEW_OUTPUT_REQUIRED');output.mkdir(parents=True)
    criteria_path=ROOT/'src/processing/criteria.json';require(sha(criteria_path)=='b02bf6c42fd115b0d8adb75fe23842a98ed75a5a0a1c5a4a571212351c72989d','CRITERIA_CHANGED')
    criteria=json.loads(criteria_path.read_text());report=dict(state='running',criteria_sha256=sha(criteria_path),cases=[],
        scope='Read-only historical failed UV; no SmartProject/packing/bake or new geometry; olddistance method retained')
    try:
        for job,padding,expected in [('dc4b0675-22bf-45bd-af3e-cbf4f6240608',8,15.92760903959754),('7e295de0-d058-4f82-ae57-d1c48e19e5ee',10,19.84764795188132)]:
            clear();source=ROOT/'.local/staging-3B'/job/'output';before={p.name:sha(p) for p in source.iterdir() if p.is_file()}
            prior=json.loads((source/'result.json').read_text());require(prior['state']=='failed' and prior['error_code']=='UV_ISLAND_PADDING','HISTORICAL_CASE_CHANGED')
            with bpy.data.libraries.load(str(source/'state.blend'),link=False) as (available,selected):selected.objects=['asset']
            obj=selected.objects[0];bpy.context.scene.collection.objects.link(obj);attributes=signature(obj,False);started=time.monotonic()
            raster=uv_check(obj,1024,padding,criteria);legacy=padding_measure(obj,1024,padding);complete=full_clearance(obj,1024,padding,0)
            require(legacy['status']=='failed' and complete['status']=='failed','HISTORICAL_NEGATIVE_ACCEPTED')
            require(abs(legacy['observed_minimum_gap_pixels']-expected)<1e-9 and abs(complete['observed_minimum_gap_pixels']-expected)<1e-9,'HISTORICAL_GAP_CHANGED')
            require(signature(obj,False)==attributes,'READ_ONLY_DIAGNOSTIC_MUTATED_ATTRIBUTES')
            require(all(sha(source/name)==digest for name,digest in before.items()),'HISTORICAL_FILES_CHANGED')
            report['cases'].append(dict(job_id=job,padding_px=padding,status='negative_preserved',input_hashes=before,
                attributes=attributes,uv_validation=raster,historical_padding=legacy,global_clearance=complete,wall_seconds=time.monotonic()-started))
            write(output/'report.json',report)
        report['state']='passed'
    except Exception as error:report.update(state='failed',error=repr(error));raise
    finally:write(output/'report.json',report);print(output/'report.json',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True,type=Path)
    main(parser.parse_args(sys.argv[sys.argv.index('--')+1:]).output)
