import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

here = Path(__file__).parent
d = json.loads((here / "profile.json").read_text())
x = np.array(d["bins_km"]) + 5
fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), sharey=True)
for ax, key, title in ((axes[0], "suture", "distance north of suture (km)"), (axes[1], "front", "distance north of frontal thrust (km)")):
    for myr in ("2", "5", "10", "20"):
        z = np.array([np.nan if v is None else v for v in d[myr][key]])
        ax.plot(x, z, label=f"{myr} Myr (wedge {d[myr]['width_km']:.0f} km)")
    ax.axvline(0, color="k", ls="--" if key == "suture" else "-", lw=0.8)
    ax.set_xlabel(title); ax.grid(alpha=0.3)
# Himalaya, approximate: Siwaliks ~0.5 km at the MFT, Lesser Himalaya ~2 km at ~50 km,
# High Himalaya crest ~5-6 km at ~100-150 km, Tibetan plateau ~4.5-5 km beyond ~250 km.
hx = [0, 25, 50, 100, 150, 250, 350]; hz = [500, 1200, 2000, 4500, 5500, 4800, 4800]
axes[1].plot(hx, hz, "k:o", ms=3, label="Himalaya (approx. from MFT)")
axes[0].set_ylabel("mean elevation (m)"); axes[0].legend(fontsize=8); axes[1].legend(fontsize=8)
fig.suptitle("/range model: elevation across the belt, 20 mm/yr, seed 1 (column-averaged)")
fig.tight_layout(); fig.savefig(here / "profile.png", dpi=130)
