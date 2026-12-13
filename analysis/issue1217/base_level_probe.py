import time, numpy as np
import app.range_model as m
t=time.time()
r=m.MountainRange(n=500, seed=1, controls=m.RangeControls())  # 2 km
for _ in range(40): r.step(20000.0)
print("built", round(time.time()-t,1),"s; years",r.years, "max z",r.z.max())
# stop tectonics: isolate base-level response
r.set_controls(convergence_mm_per_yr=0.0)
for _ in range(10): r.step(20000.0)
def profile():
    # trace the biggest river upstream from south edge outlet along flow_dir
    q=r.discharge; n=r.n
    row=0; col=int(np.argmax(q[row]))
    # walk upstream: neighbour whose receiver is current with max discharge
    D=[(0,1),(1,1),(1,0),(1,-1),(0,-1),(-1,-1),(-1,0),(-1,1)]
    path=[(row,col)]
    for _ in range(n*2):
        y,x=path[-1]; best=None;bq=0
        for d,(dy,dx) in enumerate(D):
            yy,xx=y+dy,x+dx
            if 0<=yy<n and 0<=xx<n:
                ry,rx=D[r.flow_dir[yy,xx]] if r.flow_dir[yy,xx]<8 else (None,None)
                if ry is not None and (yy+ry,xx+rx)==(y,x) and q[yy,xx]>bq: best=(yy,xx);bq=q[yy,xx]
        if best is None: break
        path.append(best)
    return path
p=profile(); print("river len cells",len(p), "Q mouth",r.discharge[p[0]])
def prof(path): return np.array([r.z[c] for c in path])
sel=[0,10,25,50,100,150,200,len(p)-1]
sel=[s for s in sel if s<len(p)]
print("before", [round(float(prof(p)[s])) for s in sel])
m.BASE_ELEVATION_M=450.0  # base level fall of 500 m (module constant read each step)
for k in range(1,13):
    r.step(20000.0)
    zz=np.array([r.z[c] for c in p]);
    print(k*20,"kyr",[round(float(zz[s])) for s in sel],"lake cells",int((r.lake>0).sum()),"max lake m",round(float(r.lake.max())))
