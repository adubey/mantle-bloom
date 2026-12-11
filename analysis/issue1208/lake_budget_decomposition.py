import sys
import numpy as np
sys.path.insert(0, "/Users/adubey/Projects/Mantle-Bloom/backend")
from app import persistence
from app.hydroclimate import hydrology, breaching, lakes
earth = persistence.load_world_file(open(sys.argv[1],"rb"))
w = persistence.load_world_file(open(sys.argv[2],"rb"))
h=w.hydrology_cache; c=w.climate_cache
N=len(h.points)
lat=np.degrees(np.arcsin(h.points[:,2])); lon=np.degrees(np.arctan2(h.points[:,1],h.points[:,0]))
ri=np.abs(c.lat_deg[None,:]-lat[:,None]).argmin(1) if False else np.abs(np.subtract.outer(lat,c.lat_deg)).argmin(1)
ci=np.abs(np.subtract.outer(lon,c.lon_deg)).argmin(1)
T=c.air_temperature_c[ri,ci]; P=c.precipitation_mm[ri,ci]
evap=breaching.open_water_evaporation_mm(T)/1000.0  # m/yr, ignores ice-season fraction
area=h.hypsometry.area_m2
# catchment sizes by following flow_target to terminal node
ft=h.flow_target.copy(); root=np.arange(N)
for _ in range(400):
    nxt=np.where(ft[root]>=0, ft[root], root)
    if (nxt==root).all(): break
    root=nxt
catch_nodes=np.bincount(root, minlength=N)
wet=(h.lake_depth>hydrology.LAKE_MIN_VISIBLE_DEPTH_M)&~h.is_ocean
comps=hydrology.lake_components(wet,h.neighbor_idx)
# step-0 pits
f0=lakes.build_lake_hierarchy(earth.hydrology_cache.elevation, earth.hydrology_cache.is_ocean, earth.hydrology_cache.neighbor_idx)
def leaves(l):
    st=[l]
    while st:
        x=st.pop()
        if x.children: st.extend(x.children)
        else: yield x
E=earth.hydrology_cache
NE=len(E.points)
pit0e=np.zeros(NE,bool)
for r in f0:
    for lf in leaves(r): 
        if not lf.drains_at_floor: pit0e[lf.members]=True
from scipy.spatial import cKDTree
pit0=pit0e[cKDTree(E.points).query(h.points)[1]]
print("step-0 closed-pit member nodes on land: %d of %d land nodes"%((pit0e&~E.is_ocean).sum(),(~E.is_ocean).sum()))
rows=[]
for cc in comps:
    sup=h.lake_external_supply_m3_per_yr[cc].sum()
    wetp=h.lake_external_wet_precip_m3_per_yr[cc].sum(); dry=h.lake_external_dry_runoff_m3_per_yr[cc].sum(); melt=h.lake_external_meltwater_m3_per_yr[cc].sum()
    a=area[cc].sum(); ev=(evap[cc]*area[cc]).sum()
    rows.append(dict(n=len(cc),area_km2=a/1e6,supply=sup,wet=wetp,dry=dry,melt=melt,evap=ev,catch=int(catch_nodes[cc].sum()),pit0=float(pit0[cc].mean()),
      vol=float(np.dot(h.lake_depth[cc],area[cc])), P=float(P[cc].mean()), T=float(T[cc].mean()), lat=float(lat[cc].mean()), lon=float(lon[cc].mean()), spill=bool(h.should_spill[cc].any())))
import pickle; pickle.dump(rows,open("/private/tmp/claude-501/s/526302716869/scratchpad/s1_rows.pkl","wb"))
R=np.array([r["supply"]/max(r["evap"],1) for r in rows]); A=np.array([r["area_km2"] for r in rows]); n=np.array([r["n"] for r in rows])
catch=np.array([r["catch"] for r in rows]); p0=np.array([r["pit0"] for r in rows])
print("bodies",len(rows))
for name,m in [("pit at step0 (>=50% nodes)",p0>=.5),("not pit at step0",p0<.5),("catchment<=1 node",catch<=n),("catchment>=10x lake nodes",catch>=10*n),("supply/evap<1 (cannot fill)",R<1),("supply/evap>=1",R>=1),("spilling",np.array([r['spill'] for r in rows]))]:
    print("%-30s count %3d (%.0f%%)  area %.2f Mkm2 (%.0f%%)"%(name,m.sum(),100*m.mean(),A[m].sum()/1e6,100*A[m].sum()/A.sum()))
tot=lambda k: sum(r[k] for r in rows)
print("lake-node supply total %.2e m3/yr: wet-rain %.1f%% dry-runoff %.1f%% melt %.1f%%; evap capacity %.2e"%(tot("supply"),100*tot("wet")/tot("supply"),100*tot("dry")/tot("supply"),100*tot("melt")/tot("supply"),tot("evap")))
print("median ratio supply/evap %.2f; P mean over lakes %.0f mm"%(np.median(R),np.mean([r['P'] for r in rows])))
for r in sorted(rows,key=lambda r:-r["area_km2"])[:8]:
    print("  %.0f,%.0f n=%d A=%.0f km2 catch=%d supply/evap=%.2f P=%.0f T=%.0f pit0=%.1f spill=%s"%(r["lat"],r["lon"],r["n"],r["area_km2"],r["catch"],r["supply"]/max(r["evap"],1),r["P"],r["T"],r["pit0"],r["spill"]))
