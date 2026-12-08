"""Local coordinate summaries only; never emit mesh or image payloads."""
import argparse, json, statistics
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("obj", type=Path)
p.add_argument("output", type=Path)
a = p.parse_args()
points = []
with a.obj.open() as stream:
    for line in stream:
        if line.startswith("v "):
            points.append(tuple(map(float, line.split()[1:4])))
def summary(points):
    return {"count": len(points), "axes": [{"min": min(v), "max": max(v),
        "quantiles_percent": {str(p): sorted(v)[min(len(v)-1, int(len(v)*p/100))] for p in (1,5,25,50,75,95,99)}}
        for v in zip(*points)]} if points else {"count": 0}
report = {"source": str(a.obj), "whole": summary(points), "x_slabs": []}
for i in range(-24, 32):
    lo, hi = i / 4, (i+1) / 4
    subset = [v for v in points if lo <= v[0] < hi]
    report["x_slabs"].append({"range": [lo, hi], **summary(subset)})
a.output.parent.mkdir(parents=True, exist_ok=True)
a.output.write_text(json.dumps(report, indent=2))
print(a.output)
