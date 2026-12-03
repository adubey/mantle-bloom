import { useEffect, useRef, useState } from "react";

// A look at the full app for /view visitors (#560): pictures and a short clip of what the public
// routes don't offer, in a <details> that starts open so visitors see them immediately (and can
// collapse them). The media are static files under public/preview/ (not rendered from the
// shared world, so the preview costs no simulation or render work and adds no public API
// surface), and they load after the map: images are loading="lazy" fetchPriority="low", the
// clip is preload="none" and only starts once it scrolls into view. Climate and ocean-current
// screenshots were dropped once /view itself offered those as views (#1132). All of them were
// made for the project: its own renders, and a drawing of Pangaea made for it with ChatGPT.

type Preview =
  | { kind: "image"; src: string; width: number; height: number; title: string; caption: string; alt: string }
  | { kind: "video"; src: string; poster: string; width: number; height: number; title: string; caption: string; alt: string };

const PREVIEWS: readonly Preview[] = [
  {
    kind: "image",
    src: "/preview/cross-section.webp",
    width: 1200,
    height: 681,
    title: "Lithosphere cross-section",
    caption: "Cut along any great circle to see crust, mantle lithosphere and mantle flow beneath the surface.",
    alt: "A curved slice through the planet's outer 350 km showing crust, mantle lithosphere and asthenosphere, beside a globe marking where the cut runs.",
  },
  {
    kind: "video",
    // The README's animation (seed 465273501, about 60 Myr), re-encoded at 1200 px.
    src: "/preview/animation.mp4",
    poster: "/preview/animation-poster.webp",
    width: 1200,
    height: 666,
    title: "Create animations",
    caption: "Record a world's history as an MP4 video in any map view, to keep or share.",
    alt: "An animated world map: continents drift, collide and split apart over tens of millions of years.",
  },
  {
    kind: "image",
    // A hand-drawn-style outline of Pangaea the project owner made with ChatGPT, padded at
    // the sides from 3:2 to 16:9 so the card's cover crop doesn't cut its top or bottom.
    src: "/preview/pangaea.webp",
    width: 1820,
    height: 1024,
    title: "Create & export worlds",
    caption:
      "Generate a world from a seed, draw continents by hand in the sketch editor or start from a premade one " +
      "(such as Pangaea, above), run it as long as you like, then save it as a .bloom file to reload or share later.",
    alt: "A hand-drawn outline of Pangaea: today's continents fitted back together into one supercontinent, with faint lines where they later split.",
  },
];

// The clip plays (muted, looping) only while it's on screen, and not at all for visitors who
// ask for reduced motion: they get the poster and the native controls.
function PreviewVideo({ preview }: { preview: Extract<Preview, { kind: "video" }> }) {
  const ref = useRef<HTMLVideoElement>(null);
  const [reducedMotion] = useState(
    () => typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true,
  );
  useEffect(() => {
    const video = ref.current;
    if (!video || reducedMotion || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) video.play().catch(() => {});
      else video.pause();
    });
    observer.observe(video);
    return () => observer.disconnect();
  }, [reducedMotion]);
  return (
    <video
      ref={ref}
      src={preview.src}
      poster={preview.poster}
      width={preview.width}
      height={preview.height}
      aria-label={preview.alt}
      muted
      loop
      playsInline
      preload="none"
      controls={reducedMotion}
    />
  );
}

interface BillingActionProps {
  apiBase: string;
  manage: boolean;
  label?: string;
  inline?: boolean;
}

export function BillingActionButton({ apiBase, manage, label, inline = false }: BillingActionProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleClick() {
    setBusy(true);
    setError(null);
    try {
      const resp = await fetch(`${apiBase}${manage ? "/billing/portal" : "/billing/checkout"}`, {
        method: "POST",
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => null) as { detail?: unknown } | null;
        const message = typeof body?.detail === "string" ? body.detail : `Request failed (${resp.status})`;
        throw new Error(message);
      }
      const data = await resp.json() as { url: string };
      window.location.assign(data.url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Billing unavailable");
      setBusy(false);
    }
  }

  return (
    <span style={inline ? { display: "inline", marginLeft: 8 } : { display: "inline-flex", alignItems: "center", gap: 6 }}>
      <button type="button" onClick={handleClick} disabled={busy}>
        {label ?? (manage ? "Manage subscription" : "Upgrade")}
      </button>
      {error && (
        <span role="alert" style={{ color: "#ff9b9b", fontSize: 12, marginLeft: inline ? 8 : 0 }}>
          {error}
        </span>
      )}
    </span>
  );
}

interface FullVersionPreviewProps {
  repoUrl: string;
  apiBase?: string;
  billingAvailable?: boolean;
  signedIn?: boolean;
  manageSubscription?: boolean;
}

export default function FullVersionPreview({
  repoUrl,
  apiBase = "",
  billingAvailable = false,
  signedIn = false,
  manageSubscription = false,
}: FullVersionPreviewProps) {
  return (
    <details className="full-preview" open>
      <summary>Features of the full version</summary>
      <div className="full-preview-lead">
        This page shows one shared world and its climate. The full app adds a rotatable globe and over twenty map
        views, with plates, faults, rivers, lakes and resources. You can run it today from the{" "}
        <a href={repoUrl}>source on GitHub</a>
        {billingAvailable ? (
          signedIn ? (
            manageSubscription ? (
              <>
                .<BillingActionButton apiBase={apiBase} manage inline />
              </>
            ) : (
              <>
                , or run it from mantle-bloom.com with a{" "}
                <BillingActionButton apiBase={apiBase} manage={false} label="Paid Upgrade" inline />.
              </>
            )
          ) : (
            <>
              . <a href={`${apiBase}/login`}>Sign in to upgrade</a>.
            </>
          )
        ) : (
          ". Accounts with your own hosted worlds are planned."
        )}
      </div>
      <ul className="full-preview-grid">
        {PREVIEWS.map((p) => (
          <li key={p.title}>
            <figure>
              {p.kind === "image" && (
                <a href={p.src} target="_blank" rel="noreferrer" aria-label={`${p.title}: open the full-size image`}>
                  <img
                    src={p.src}
                    width={p.width}
                    height={p.height}
                    alt={p.alt}
                    loading="lazy"
                    fetchPriority="low"
                    decoding="async"
                  />
                </a>
              )}
              {p.kind === "video" && <PreviewVideo preview={p} />}
              <figcaption>
                <strong>{p.title}</strong>
                <span>{p.caption}</span>
              </figcaption>
            </figure>
          </li>
        ))}
      </ul>
    </details>
  );
}
