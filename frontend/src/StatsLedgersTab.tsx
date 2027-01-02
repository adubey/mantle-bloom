import { useState } from "react";
import type { WorldStats } from "./api";

type VolumeUnit = "km3" | "m3";

const M3_PER_KM3 = 1e9;

function formatKey(key: string): string {
  const cleaned = key.replace(/_(m3|km3)$/, "");
  const spaced = cleaned.replaceAll("_", " ");
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

function formatVolume(value: number | undefined, sourceUnit: VolumeUnit, displayUnit: VolumeUnit): string {
  if (value == null || !Number.isFinite(value)) return "--";
  const scaled = sourceUnit === displayUnit
    ? value
    : sourceUnit === "m3"
      ? value / M3_PER_KM3
      : value * M3_PER_KM3;
  const suffix = displayUnit === "km3" ? " km³" : " m³";
  if (scaled === 0) return `0${suffix}`;
  const abs = Math.abs(scaled);
  if (abs >= 1e6 || abs < 0.01) {
    return `${scaled.toExponential(3)}${suffix}`;
  }
  return `${scaled.toLocaleString(undefined, { maximumFractionDigits: abs >= 100 ? 0 : 2 })}${suffix}`;
}

function balanceColor(error: number | undefined, reference: number | undefined): string | undefined {
  if (error == null || !Number.isFinite(error)) return undefined;
  const tolerance = Math.max(1, 1e-6 * Math.abs(reference ?? 0));
  return Math.abs(error) <= tolerance ? "#4fd68c" : "#ff9f4f";
}

function LedgerRow({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 12, padding: "2px 0", fontSize: 12 }}>
      <span style={{ color: "#b7bdd0" }}>{label}</span>
      <span style={{ fontVariantNumeric: "tabular-nums", color, whiteSpace: "nowrap" }}>{value}</span>
    </div>
  );
}

function LedgerSection({
  title,
  ledger,
  sourceUnit,
  displayUnit,
  defaultOpen = false,
  balanceKey,
  referenceKey,
}: {
  title: string;
  ledger: Record<string, number>;
  sourceUnit: VolumeUnit;
  displayUnit: VolumeUnit;
  defaultOpen?: boolean;
  balanceKey?: string;
  referenceKey?: string;
}) {
  const entries = Object.entries(ledger);
  const error = balanceKey ? ledger[balanceKey] : undefined;
  const reference = referenceKey ? ledger[referenceKey] : undefined;
  const errColor = balanceColor(error, reference);

  return (
    <details open={defaultOpen} style={{ marginBottom: 10, border: "1px solid #2a3148", borderRadius: 6, padding: "6px 10px" }}>
      <summary style={{ cursor: "pointer", display: "flex", justifyContent: "space-between", alignItems: "center", fontWeight: 600, fontSize: 12 }}>
        <span>{title}</span>
        {error != null && (
          <span style={{ fontWeight: 400, fontVariantNumeric: "tabular-nums", color: errColor }}>
            err {formatVolume(error, sourceUnit, displayUnit)}
          </span>
        )}
      </summary>
      <div style={{ marginTop: 6, paddingTop: 6, borderTop: "1px solid #2a3148" }}>
        {entries.map(([key, value]) => (
          <LedgerRow
            key={key}
            label={formatKey(key)}
            value={formatVolume(value, sourceUnit, displayUnit)}
            color={key === balanceKey ? errColor : undefined}
          />
        ))}
      </div>
    </details>
  );
}

function UnitToggle({ unit, onChange }: { unit: VolumeUnit; onChange: (u: VolumeUnit) => void }) {
  const btn = (value: VolumeUnit, label: string) => (
    <button
      type="button"
      onClick={() => onChange(value)}
      style={{
        padding: "2px 8px",
        fontSize: 11,
        borderRadius: 4,
        border: "1px solid #3a425c",
        background: unit === value ? "#2d4c7a" : "transparent",
        color: unit === value ? "#fff" : "#8b8fa3",
        cursor: "pointer",
      }}
    >
      {label}
    </button>
  );
  return (
    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 10, fontSize: 12 }}>
      <span style={{ color: "#8b8fa3" }}>Volume ledgers (current snapshot)</span>
      <div style={{ display: "flex", gap: 4 }}>
        {btn("km3", "km³")}
        {btn("m3", "m³")}
      </div>
    </div>
  );
}

export default function StatsLedgersTab({ current }: { current: WorldStats }) {
  const [unit, setUnit] = useState<VolumeUnit>("km3");

  const hasAny = Boolean(
    current.continental_material_ledger
    || current.mobile_cover_ledger
    || current.craton_ledger_km3
    || current.orogenic_relief_budget
    || current.buoyant_crust_ledger_km3,
  );

  if (!hasAny) {
    return <div style={{ opacity: 0.6 }}>No ledger data recorded for this snapshot.</div>;
  }

  return (
    <div>
      <UnitToggle unit={unit} onChange={setUnit} />
      {current.continental_material_ledger && (
        <LedgerSection
          title="Continental material"
          ledger={current.continental_material_ledger}
          sourceUnit="m3"
          displayUnit={unit}
          defaultOpen
          balanceKey="balance_error_m3"
          referenceKey="initial_continental_m3"
        />
      )}
      {current.mobile_cover_ledger && (
        <LedgerSection
          title="Mobile cover"
          ledger={current.mobile_cover_ledger}
          sourceUnit="m3"
          displayUnit={unit}
          defaultOpen
          balanceKey="balance_error_m3"
          referenceKey="surface_m3"
        />
      )}
      {current.craton_ledger_km3 && (
        <LedgerSection
          title="Cratons"
          ledger={current.craton_ledger_km3}
          sourceUnit="km3"
          displayUnit={unit}
        />
      )}
      {current.orogenic_relief_budget && (
        <LedgerSection
          title="Orogenic relief budget"
          ledger={current.orogenic_relief_budget}
          sourceUnit="m3"
          displayUnit={unit}
        />
      )}
      {current.buoyant_crust_ledger_km3 && Object.entries(current.buoyant_crust_ledger_km3).map(([source, ledger]) => (
        <LedgerSection
          key={source}
          title={`Buoyant crust — ${formatKey(source)}`}
          ledger={ledger}
          sourceUnit="km3"
          displayUnit={unit}
        />
      ))}
    </div>
  );
}
