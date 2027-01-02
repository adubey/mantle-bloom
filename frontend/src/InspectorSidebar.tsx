import type { LakeSummary, MapView, PlateSummary, RiverSummary } from "./api";

interface InspectorSidebarProps {
  mapView: MapView;
  selectedPlate: PlateSummary | null;
  showQuakesVolcanoes: boolean;
  onShowQuakesVolcanoesChange: (checked: boolean) => void;
  showFaults: boolean;
  onShowFaultsChange: (checked: boolean) => void;
  showCratons: boolean;
  onShowCratonsChange: (checked: boolean) => void;
  showWater: boolean;
  onShowWaterChange: (checked: boolean) => void;
  selectedRiver: RiverSummary | null;
  hasVisibleRivers: boolean;
  selectedBasin: LakeSummary | null;
  selectedBasinKind: string | null;
  hasLakes: boolean;
}

const fieldsetStyle = { border: "1px solid #333", borderRadius: 6, padding: 8, fontSize: 12 } as const;
const legendStyle = { fontSize: 11 } as const;

function SelectedPlatePanel({ selectedPlate }: { selectedPlate: PlateSummary | null }) {
  return (
    <fieldset style={fieldsetStyle}>
      <legend style={legendStyle}>Selected plate</legend>
      {selectedPlate ? (
        <div style={{ opacity: 0.9 }}>
          <div>id: {selectedPlate.plate_id}</div>
          <div>crust: {selectedPlate.crust_type}</div>
          <div>points: {selectedPlate.num_points}</div>
          <div>age: {(selectedPlate.age_years / 1e6).toFixed(2)} Myr</div>
          <div style={{ color: selectedPlate.at_max_rate ? "#e06c4b" : undefined }}>
            speed: {selectedPlate.speed_cm_per_yr.toFixed(2)} cm/yr{selectedPlate.at_max_rate ? " (railed at MAX)" : ""}
          </div>
          {selectedPlate.euler_pole && (
            <div>
              euler pole: {selectedPlate.euler_pole.lat_deg.toFixed(0)}&deg;, {selectedPlate.euler_pole.lon_deg.toFixed(0)}&deg;
            </div>
          )}
          {selectedPlate.median_elevation_m != null && (
            <div
              style={{
                color:
                  selectedPlate.crust_type === "continental" && selectedPlate.submerged_fraction > 0.5
                    ? "#e06c4b"
                    : undefined,
              }}
            >
              median elev: {selectedPlate.median_elevation_m.toFixed(0)} m &middot;{" "}
              {(selectedPlate.submerged_fraction * 100).toFixed(0)}% submerged
            </div>
          )}
          {selectedPlate.bounding_ellipse && (
            <>
              <div>diameter A: {selectedPlate.bounding_ellipse.diameter_a_km.toFixed(0)} km</div>
              <div>diameter B: {selectedPlate.bounding_ellipse.diameter_b_km.toFixed(0)} km</div>
            </>
          )}
          {selectedPlate.overlaps.length > 0 && (
            <div style={{ marginTop: 4 }}>
              overlaps:{" "}
              {selectedPlate.overlaps
                .filter((o) => o.fraction >= 0.01)
                .map(
                  (o) =>
                    `#${o.plate_id} (${(o.fraction * 100).toFixed(0)}%` +
                    (o.since_years != null
                      ? `, since ${(o.since_years / 1e6).toFixed(0)} My`
                      : "") +
                    ")",
                )
                .join(", ") || "<1% only"}
            </div>
          )}
          {selectedPlate.collisions.length > 0 && (
            <div>
              colliding:{" "}
              {selectedPlate.collisions
                .map((c) => `#${c.plate_id} (${(c.years / 1e6).toFixed(1)} My)`)
                .join(", ")}
            </div>
          )}
        </div>
      ) : (
        <div style={{ opacity: 0.6 }}>Click a plate, or press Tab.</div>
      )}
    </fieldset>
  );
}

function PlatesOverlaysPanel({
  showQuakesVolcanoes,
  onShowQuakesVolcanoesChange,
  showFaults,
  onShowFaultsChange,
  showCratons,
  onShowCratonsChange,
  showWater,
  onShowWaterChange,
}: Pick<
  InspectorSidebarProps,
  | "showQuakesVolcanoes"
  | "onShowQuakesVolcanoesChange"
  | "showFaults"
  | "onShowFaultsChange"
  | "showCratons"
  | "onShowCratonsChange"
  | "showWater"
  | "onShowWaterChange"
>) {
  return (
    <fieldset style={fieldsetStyle}>
      <legend style={legendStyle}>Overlays</legend>
      <label style={{ display: "flex", gap: 6, alignItems: "center" }}>
        <input
          type="checkbox"
          checked={showQuakesVolcanoes}
          onChange={(e) => onShowQuakesVolcanoesChange(e.target.checked)}
        />
        Earthquakes &amp; volcanoes
      </label>
      <label style={{ display: "flex", gap: 6, alignItems: "center" }}>
        <input type="checkbox" checked={showFaults} onChange={(e) => onShowFaultsChange(e.target.checked)} />
        Faults
      </label>
      <label style={{ display: "flex", gap: 6, alignItems: "center" }}>
        <input type="checkbox" checked={showCratons} onChange={(e) => onShowCratonsChange(e.target.checked)} />
        Cratons
      </label>
      <label style={{ display: "flex", gap: 6, alignItems: "center" }}>
        <input type="checkbox" checked={showWater} onChange={(e) => onShowWaterChange(e.target.checked)} />
        Ocean / lake (translucent)
      </label>
    </fieldset>
  );
}

function SelectedRiverPanel({ selectedRiver, hasVisibleRivers }: { selectedRiver: RiverSummary | null; hasVisibleRivers: boolean }) {
  return (
    <fieldset style={fieldsetStyle}>
      <legend style={legendStyle}>Selected river</legend>
      {selectedRiver ? (
        <div style={{ opacity: 0.9 }}>
          <div>id: {selectedRiver.river_id}</div>
          <div>ends at: {selectedRiver.mouth_type}</div>
          <div>flow rate: {selectedRiver.flow_rate.toFixed(1)} m³/s</div>
          <div>speed (model): {selectedRiver.speed.toFixed(2)}</div>
          <div>tributaries: {selectedRiver.num_tributaries}</div>
          <div>nodes: {selectedRiver.num_nodes}</div>
        </div>
      ) : (
        <div style={{ opacity: 0.6 }}>
          {hasVisibleRivers ? "Click a river, or press Tab." : "No rivers yet -- step the world forward."}
        </div>
      )}
    </fieldset>
  );
}

function SelectedBasinPanel({
  selectedBasin,
  selectedBasinKind,
  hasLakes,
}: {
  selectedBasin: LakeSummary | null;
  selectedBasinKind: string | null;
  hasLakes: boolean;
}) {
  return (
    <fieldset style={fieldsetStyle}>
      <legend style={legendStyle}>Selected basin</legend>
      {selectedBasin ? (
        <div style={{ opacity: 0.9 }}>
          <div>{selectedBasin.is_lake ? `lake id: ${selectedBasin.lake_id}` : "dry basin (no standing water)"}</div>
          <div>nodes: {selectedBasin.member_count}</div>
          <div>lowest point: {selectedBasin.floor_elevation_m.toFixed(0)} m</div>
          {selectedBasin.is_lake && (
            <>
              <div>water level: {selectedBasin.water_elevation_m?.toFixed(0)} m</div>
              <div>{selectedBasin.is_spilling ? "spilling over its outlet" : "not currently spilling"}</div>
            </>
          )}
          <div>
            exit (edge low point):{" "}
            {selectedBasin.outlet_elevation_m != null ? `${selectedBasin.outlet_elevation_m.toFixed(0)} m` : "none known -- closed basin"}
          </div>
          <div style={{ marginTop: 6 }}>
            inflowing rivers: {selectedBasin.inflow_rivers.length === 0 ? "none" : ""}
          </div>
          {selectedBasin.inflow_rivers.map((r, i) => (
            <div key={i} style={{ paddingLeft: 8, opacity: 0.8 }}>
              - flow {r.flow_rate.toFixed(1)} m³/s, {r.num_nodes} nodes
            </div>
          ))}
          <div style={{ marginTop: 6 }}>
            outflowing river:{" "}
            {selectedBasin.outflow_river
              ? ""
              : selectedBasin.is_spilling
                ? "not yet a real channel"
                : "none -- not currently spilling"}
          </div>
          {selectedBasin.outflow_river && (
            <div style={{ paddingLeft: 8, opacity: 0.8 }}>
              - ends at {selectedBasin.outflow_river.mouth_type}, flow{" "}
              {selectedBasin.outflow_river.flow_rate.toFixed(1)} m³/s, {selectedBasin.outflow_river.num_nodes} nodes
            </div>
          )}
        </div>
      ) : selectedBasinKind === "ocean" ? (
        <div style={{ opacity: 0.6 }}>That's open ocean.</div>
      ) : selectedBasinKind === "no_basin" ? (
        <div style={{ opacity: 0.6 }}>This point drains straight to the ocean -- no enclosed basin here.</div>
      ) : (
        <div style={{ opacity: 0.6 }}>
          {hasLakes ? "Click a lake or basin, or press Tab." : "Click any point on land to inspect its basin."}
        </div>
      )}
    </fieldset>
  );
}

export default function InspectorSidebar(props: InspectorSidebarProps) {
  const { mapView } = props;
  return (
    <>
      {(mapView === "plateInspector" || mapView === "platesAndFaults") && (
        <SelectedPlatePanel selectedPlate={props.selectedPlate} />
      )}
      {mapView === "platesAndFaults" && (
        <PlatesOverlaysPanel
          showQuakesVolcanoes={props.showQuakesVolcanoes}
          onShowQuakesVolcanoesChange={props.onShowQuakesVolcanoesChange}
          showFaults={props.showFaults}
          onShowFaultsChange={props.onShowFaultsChange}
          showCratons={props.showCratons}
          onShowCratonsChange={props.onShowCratonsChange}
          showWater={props.showWater}
          onShowWaterChange={props.onShowWaterChange}
        />
      )}
      {mapView === "riverInspector" && (
        <SelectedRiverPanel selectedRiver={props.selectedRiver} hasVisibleRivers={props.hasVisibleRivers} />
      )}
      {mapView === "lakeInspector" && (
        <SelectedBasinPanel
          selectedBasin={props.selectedBasin}
          selectedBasinKind={props.selectedBasinKind}
          hasLakes={props.hasLakes}
        />
      )}
    </>
  );
}
