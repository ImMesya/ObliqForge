"""Record a numeric plane fit for the manually selected demonstration background region."""
import argparse, json
from pathlib import Path
import numpy as np
p=argparse.ArgumentParser();p.add_argument("obj",type=Path);p.add_argument("output",type=Path);a=p.parse_args()
with a.obj.open() as stream:
    xyz=np.array([list(map(float,line.split()[1:4])) for line in stream if line.startswith("v ")])
region=(xyz[:,0]>2.75)&(xyz[:,0]<3.5)&((xyz[:,1]<-1.5)|(xyz[:,1]>2)|(xyz[:,2]<-1)|(xyz[:,2]>2.5))
v=xyz[region];A=np.column_stack((v[:,1],v[:,2],np.ones(len(v))));mask=np.ones(len(v),bool)
for _ in range(5):
    coefficients=np.linalg.lstsq(A[mask],v[mask,0],rcond=None)[0]
    residual=v[:,0]-A@coefficients
    mask=np.abs(residual)<.02
normal=np.array([1,-coefficients[0],-coefficients[1]])
height=(xyz@normal-coefficients[2])/np.linalg.norm(normal)
report={"source":str(a.obj),"method":"least squares with fixed 0.02 source-unit residual rejection, manually selected outer region",
        "region":"2.75<x<3.5 and (y<-1.5 or y>2 or z<-1 or z>2.5)",
        "points":len(v),"inliers":int(mask.sum()),"plane_normal":normal.tolist(),"offset":float(coefficients[2]),
        "residual_percentiles":np.percentile(residual[mask],[0,1,50,99,100]).tolist(),
        "whole_signed_height_percentiles":np.percentile(height,[0,1,5,25,50,75,95,99,100]).tolist()}
a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(report,indent=2));print(json.dumps(report))
