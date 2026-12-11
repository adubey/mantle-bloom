import sys, pickle
import numpy as np
sys.path.insert(0, "/Users/adubey/Projects/Mantle-Bloom/backend")
from app import persistence
from app.hydroclimate import hydrology, breaching, lakes
from scipy.spatial import cKDTree
print("Fu omega", breaching.BUDYKO_FU_OMEGA)
for T in (0,10,20):
    pet=breaching.open_water_evaporation_mm(np.array([T]))[0]
    print("T=%d PET(open-water proxy)=%.0f mm; runoff mm at P=250,500,1000,2000:"%(T,pet), np.round(breaching.runoff_mm(np.array([250,500,1000,2000.]), pet),0))
earth = persistence.load_world_file(open(sys.argv[1],"rb")); E=earth.hydrology_cache
w = persistence.load_world_file(open(sys.argv[2],"rb")); h=w.hydrology_cache
f0=lakes.build_lake_hierarchy(E.elevation,E.is_ocean,E.neighbor_idx)
def leaves(l):
    st=[l]
    while st:
        x=st.pop()
        if x.children: st.extend(x.children)
        else: yield x
L=[lf for r in f0 for lf in leaves(r)]
land=[lf for lf in L if not E.is_ocean[lf.sink_node_idx]]
closed=[lf for lf in land if not lf.drains_at_floor]
print("step-0 land leaves %d; of which closed (do not drain at floor) %d; mean members %.1f nodes"%(len(land),len(closed),np.mean([len(l.members) for l in closed])))
sink=np.array([lf.sink_node_idx for lf in closed])
tree=cKDTree(h.points)
wet=(h.lake_depth>hydrology.LAKE_MIN_VISIBLE_DEPTH_M)&~h.is_ocean
d,idx=cKDTree(h.points).query(E.points[sink])
print("closed step-0 pits whose nearest stepped node is wet: %.0f%% (%d)"%(100*wet[idx].mean(), wet[idx].sum()))
# lake nodes within 1 node of a step-0 closed pit sink
sinkpts=E.points[sink]; dl,_=cKDTree(sinkpts).query(h.points[wet])
print("stepped lake nodes within 100 km of a step-0 closed pit sink: %.0f%%"%(100*(dl*6371<100).mean()))
# pit depth: filled_elevation - elevation at sink
depth=E.filled_elevation[sink]-E.elevation[sink]
print("step-0 closed-pit depth to spill (m): quantiles", np.percentile(depth,[10,50,90]).round(0))
rows=pickle.load(open("/private/tmp/claude-501/s/526302716869/scratchpad/s1_rows.pkl","rb"))
dry=np.array([r["dry"] for r in rows]); area=np.array([r["area_km2"] for r in rows])
