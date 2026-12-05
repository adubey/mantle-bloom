import { useRef, useState } from "react";
import { importPaintImage } from "./api";
import GenerateOptionCheckbox from "./GenerateOptionCheckbox";
import PlanetPainter from "./PlanetPainter";

// The Generate World dialog's "Human-made" tab (#1161): paint a planet, or load an image
// from another program and convert it to a painted map (backend painted_world.py) that the
// painter can then edit. The painted map is a PNG data URL held by App.tsx.

interface Props {
  imageDataUrl: string | null;
  onImageChange: (dataUrl: string | null) => void;
  cratons: boolean;
  onCratonsChange: (cratons: boolean) => void;
  busy: boolean;
}

function readFileBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => (typeof reader.result === "string" ? resolve(reader.result.split(",", 2)[1] ?? "") : reject(new Error("could not read the file")));
    reader.onerror = () => reject(reader.error ?? new Error("could not read the file"));
    reader.readAsDataURL(file);
  });
}

export default function PaintTab({ imageDataUrl, onImageChange, cratons, onCratonsChange, busy }: Props) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [painting, setPainting] = useState(false);
  const [importing, setImporting] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);
  const disabled = busy || importing;

  const handleFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = ""; // so picking the same file again still fires onChange
    if (!file) return;
    setImporting(true);
    setImportError(null);
    try {
      const painted = await importPaintImage(await readFileBase64(file));
      onImageChange(`data:image/png;base64,${painted}`);
    } catch (err) {
      setImportError(err instanceof Error ? err.message : String(err));
    } finally {
      setImporting(false);
    }
  };

  const loadButton = (label: string) => (
    <button type="button" onClick={() => fileRef.current?.click()} disabled={disabled} style={{ flex: 1, fontSize: 12 }}>
      {importing ? "Converting…" : label}
    </button>
  );

  return (
    <div style={{ marginBottom: 16 }}>
      {imageDataUrl ? (
        <div>
          <img src={imageDataUrl} alt="Painted map preview" style={{ width: "100%", borderRadius: 4, border: "1px solid #333", display: "block" }} />
          <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
            <button type="button" onClick={() => setPainting(true)} disabled={disabled} style={{ flex: 1, fontSize: 12 }}>
              Edit painting
            </button>
            {loadButton("Load a different image")}
            <button type="button" onClick={() => onImageChange(null)} disabled={disabled} style={{ fontSize: 12 }}>
              Clear
            </button>
          </div>
        </div>
      ) : (
        <div style={{ display: "flex", gap: 8 }}>
          <button type="button" onClick={() => setPainting(true)} disabled={disabled} style={{ flex: 1, fontSize: 12 }}>
            🖌️ Paint a planet
          </button>
          {loadButton("📂 Load an image")}
        </div>
      )}
      <input ref={fileRef} type="file" accept="image/png,image/jpeg,image/webp" style={{ display: "none" }} onChange={handleFile} />
      {importError && <div style={{ fontSize: 11, color: "#ff8080", marginTop: 6 }}>Couldn't load that image: {importError}</div>}
      <div style={{ fontSize: 11, color: "#999", marginTop: 6, marginBottom: 12 }}>
        The world's land is exactly what you paint. A loaded map with a blue sea counts blue as sea
        and every other color as land; a colored map on white counts white as sea; anything else is
        read as a dark coastline on white, with the corners taken as sea. It opens in the painter
        for touching up.
      </div>
      <GenerateOptionCheckbox checked={cratons} onChange={onCratonsChange} disabled={disabled} title="Add cratons">
        Seed the deep interiors of large continents as ancient, stable cratons.
      </GenerateOptionCheckbox>
      {painting && (
        <PlanetPainter
          initialImageDataUrl={imageDataUrl}
          onDone={(dataUrl) => {
            onImageChange(dataUrl);
            setPainting(false);
          }}
          onCancel={() => setPainting(false)}
        />
      )}
    </div>
  );
}
