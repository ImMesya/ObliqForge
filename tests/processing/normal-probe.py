"""Normal correspondence diagnostics; never changes adapter acceptance criteria."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/"src/processing"))
from geometry import require,write
from artifact_io import clear,load
from baking import normal_check

def main(request_path,out):
    request=json.loads(Path(request_path).read_text(encoding="utf-8-sig"));out=Path(out);out.mkdir(parents=True,exist_ok=False)
    clear();high=load(request["high_directory"],"high");low=load(request["source_directory"],"low")
    criteria=json.loads((ROOT/"src/processing/criteria.json").read_text())
    report=normal_check(high,low,Path(request["output_directory"])/"normal.png",request["params"],criteria)
    write(out/"normal-probe.json",report);print(json.dumps(report))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--request",required=True);p.add_argument("--output",required=True)
    a=p.parse_args(sys.argv[sys.argv.index("--")+1:]);main(a.request,a.output)
