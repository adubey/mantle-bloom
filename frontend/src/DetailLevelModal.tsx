import ModalShell from "./ModalShell";

interface Choice {
  value: number;
  label: string;
}

interface Props {
  detail: number;
  climateDensity: number;
  oceanNside: number;
  detailChoices: Choice[];
  climateChoices: Choice[];
  oceanChoices: Choice[];
  onDetailChange: (detail: number) => void;
  onClimateDensityChange: (climateDensity: number) => void;
  onOceanNsideChange: (oceanNside: number) => void;
  onClose: () => void;
}

// Sub-dialog opened from Generate World -> Configure, grouping terrain point density,
// climate solver resolution, and ocean solver resolution in one place.
export default function DetailLevelModal({
  detail,
  climateDensity,
  oceanNside,
  detailChoices,
  climateChoices,
  oceanChoices,
  onDetailChange,
  onClimateDensityChange,
  onOceanNsideChange,
  onClose,
}: Props) {
  return (
    <ModalShell title="Detail Level" onClose={onClose} width={400} maxWidth="90vw" zIndex={205}>
      <div style={{ marginBottom: 16 }}>
        <label style={{ display: "block" }}>
          Detail (terrain &amp; preset)
          <select
            value={detail}
            onChange={(e) => onDetailChange(Number(e.target.value))}
            style={{ width: "100%", marginTop: 4 }}
          >
            {detailChoices.map((d) => (
              <option key={d.value} value={d.value}>
                {d.label}
              </option>
            ))}
          </select>
        </label>
        <div style={{ fontSize: 11, color: "#999", marginTop: 4 }}>
          Sets elevation point density and selects a matching climate solver resolution. Higher
          is sharper with more terrain nodes, but simulation steps and rendering run slower.
        </div>
      </div>

      <div style={{ marginBottom: 16 }}>
        <label style={{ display: "block" }}>
          Climate solver resolution
          <select
            value={climateDensity}
            onChange={(e) => onClimateDensityChange(Number(e.target.value))}
            style={{ width: "100%", marginTop: 4 }}
          >
            {climateChoices.map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </select>
        </label>
        <div style={{ fontSize: 11, color: "#999", marginTop: 4 }}>
          How finely the climate and biome grid resolves temperature, wind, humidity,
          precipitation, and biomes. Independent of terrain node count if changed here.
        </div>
      </div>

      <div style={{ marginBottom: 16 }}>
        <label style={{ display: "block" }}>
          Ocean solver resolution
          <select
            value={oceanNside}
            onChange={(e) => onOceanNsideChange(Number(e.target.value))}
            style={{ width: "100%", marginTop: 4 }}
          >
            {oceanChoices.map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </select>
        </label>
        <div style={{ fontSize: 11, color: "#999", marginTop: 4 }}>
          How finely the ocean solver resolves surface currents and sea temperature. Standard is
          smooth on the climate map and fastest; High solves on a finer ocean grid for sharper
          coastal currents and temperature at a higher climate solve cost.
        </div>
      </div>

      <div style={{ display: "flex", justifyContent: "flex-end" }}>
        <button type="button" onClick={onClose}>
          Done
        </button>
      </div>
    </ModalShell>
  );
}
