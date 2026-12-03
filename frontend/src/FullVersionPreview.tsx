import { useEffect, useRef, useState } from "react";

// A look at the full app for /view visitors (#560): pictures and a short clip of what the public
// routes don't offer, in a <details> that starts open so visitors see them immediately (and can
// collapse them). The media are static files under public/preview/ (not rendered from the
// shared world, so the preview costs no simulation or render work and adds no public API
// surface), and they load after the map: images are loading="lazy" fetchPriority="low", the
// clip is preload="none" and only starts once it scrolls into view. Climate and ocean-current
// screenshots were dropped once /view itself offered those as views (#1132).
//
// Third-party media need a licence that allows this use, recorded in `credit`; every file not
// credited here is the project's own render.

interface Credit {
  text: string;
  href: string;
}

type Preview =
  | {
      kind: "image";
      src: string;
      width: number;
      height: number;
      title: string;
      caption: string;
      alt: string;
      credit?: Credit;
    }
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
    // The USGS "This Dynamic Earth" fossil map of Gondwana (a US federal work, so public
    // domain), as redrawn in SVG on Wikimedia Commons by Osvaldocangaspadilla, also released
    // into the public domain. Rendered at 1160 px and padded to 16:9 with its own sea colour.
    src: "/preview/gondwana.webp",
    width: 1579,
    height: 888,
    title: "Create & export worlds",
    caption:
      "Generate a world from a seed, draw continents by hand in the sketch editor (Gondwana, say) or start from a " +
      "premade one, run it as long as you like, then save it as a .bloom file to reload or share later.",
    alt: "A map of Gondwana: South America, Africa, India, Antarctica and Australia fitted together, with bands of matching fossils running across them.",
    credit: {
      text: "Map: USGS, public domain",
      href: "https://commons.wikimedia.org/wiki/File:Snider-Pellegrini_Wegener_fossil_map.svg",
    },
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
                {p.kind === "image" && p.credit && (
                  <a className="full-preview-credit" href={p.credit.href} target="_blank" rel="noreferrer">
                    {p.credit.text}
                  </a>
                )}
              </figcaption>
            </figure>
          </li>
        ))}
      </ul>
    </details>
  );
}
