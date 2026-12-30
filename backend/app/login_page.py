"""Server-rendered sign-in controls, also available when the SPA isn't built."""

import html
from collections.abc import Collection

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in · Mantle-Bloom</title>
<style>
body {{ margin: 0; min-height: 100vh; min-height: 100svh; display: grid; place-items: center;
  background: radial-gradient(ellipse at 50% 15%, #132938, transparent 65%), #0c111b;
  color: #f3f6fa; font: 15px/1.5 system-ui, sans-serif; }}
main {{ width: min(352px, calc(100vw - 40px)); text-align: center; margin: 36px 0; overflow-wrap: anywhere; }}
h1 {{ font-size: clamp(23px, 6vw, 26px); letter-spacing: -.035em; margin: 12px 0 26px; }}
p {{ color: #becbd7; }}
.error {{ color: #ffb4aa; }}
a {{ color: #abd3df; text-underline-offset: 4px; }}
a:focus-visible {{ outline: 3px solid #8be7d7; outline-offset: 4px; }}
.providers {{ display: flex; flex-wrap: wrap; justify-content: center; gap: 12px; }}
.providers a {{ display: flex; align-items: center; justify-content: center; gap: 9px;
  box-sizing: border-box; border-radius: 10px; text-decoration: none; font-weight: 600; }}
.primary {{ width: 100%; min-height: 62px; background: #24292f; color: white; border: 1px solid #536072; }}
.google {{ background: white; color: #1f1f1f; border-color: #747775; font: 500 16px Roboto, system-ui, sans-serif; }}
.secondary {{ min-height: 46px; flex: 1 1 116px; max-width: 170px; font-size: 14px; }}
.apple {{ background: #fff; color: #000; }}
.meta {{ background: #0866d9; color: white; }}
.providers a:hover {{ box-shadow: 0 0 0 2px #95c5cd; }}
.or {{ display: flex; align-items: center; gap: 14px; color: #aab7c5; font-size: 13px; margin: 18px 0; }}
.or::before, .or::after {{ content: ""; flex: 1; height: 1px; background: #354352; }}
.back {{ display: inline-block; margin-top: 28px; font-size: 14px; }}
</style></head>
<body><main>
<img src="/mantle-bloom.png" width="64" height="64" alt="">
<h1>Sign in to Mantle-Bloom</h1>
{error}{controls}
<a class="back" href="/view">Back to the viewer</a>
</main></body></html>"""

_HELP = """<p>To enable GitHub sign-in, set MANTLE_BLOOM_GITHUB_CLIENT_ID,
MANTLE_BLOOM_GITHUB_CLIENT_SECRET, MANTLE_BLOOM_SESSION_SECRET and MANTLE_BLOOM_PUBLIC_URL.
Register &lt;public-url&gt;/auth/github/callback with GitHub. Set MANTLE_BLOOM_GITHUB_OWNER_ID
for administrator access. See docs/hosting.md for all providers.</p>"""

_ICONS = {
    "github": """<svg aria-hidden="true" width="30" height="30" viewBox="0 0 16 16" fill="currentColor">
    <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38l-.01-1.49c-2.23.49-2.7-.95-2.7-.95-.36-.92-.89-1.16-.89-1.16-.73-.5.06-.49.06-.49.8.06 1.22.82 1.22.82.72 1.21 1.88.86 2.34.66.07-.52.28-.86.51-1.06-1.78-.2-3.64-.89-3.64-3.96 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.65 7.65 0 0 1 4 0c1.53-1.03 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.28.82 2.15 0 3.08-1.87 3.76-3.65 3.96.29.25.54.73.54 1.48l-.01 2.19c0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z" /></svg>""",
    "google": """<svg aria-hidden="true" width="30"
height="30" viewBox="0 0 48 48"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9
2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path
fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78
7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92
16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0
11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98
6.19C6.51 42.62 14.62 48 24 48z"/></svg>""",
    "apple": """<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="currentColor">
    <path d="M17.05 20.28c-.98.95-2.05 1.72-3.17 1.72-1.08 0-1.45-.62-2.79-.62-1.38 0-1.81.6-2.86.64-1.08.04-1.9-.8-2.9-1.95C3.46 17.85 2 13.48 3.94 10.12c.97-1.67 2.7-2.72 4.58-2.75 1.18-.02 2.29.66 3.02.66.72 0 2.08-.82 3.51-.7 1.39.06 2.67.58 3.56 1.84-3.2 1.9-2.72 6.39.71 7.74-.54 1.37-1.2 2.4-2.27 3.37ZM15.6 2c.18 2.47-1.82 4.8-4.21 4.7-.23-2.29 1.95-4.59 4.21-4.7Z"/></svg>""",
    "meta": """<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="currentColor">
    <path d="M24 12a12 12 0 1 0-13.875 11.854v-8.385H7.078V12h3.047V9.356c0-3.007 1.792-4.669 4.533-4.669
    1.313 0 2.686.235 2.686.235v2.953h-1.513c-1.491 0-1.956.925-1.956 1.874V12h3.328l-.532 3.469h-2.796v8.385A12 12 0 0 0 24 12Z"/></svg>""",
}


def render(providers: Collection[str], message: str | None, teacher: bool) -> str:
    suffix = "?next=/teacher" if teacher else ""

    def row(size: str, options: dict[str, str]) -> str:
        links = "".join(
            f'<a class="{size} {key}" href="/auth/{key}{suffix}" aria-label="Sign in with {name}">'
            f'{_ICONS[key]}{"Sign in with " if size == "primary" else ""}{name}</a>'
            for key, name in options.items() if key in providers
        )
        return f'<div class="providers">{links}</div>' if links else ""

    primary = row("primary", {"github": "GitHub", "google": "Google"})
    secondary = row("secondary", {"apple": "Apple", "meta": "Facebook"})
    divider = '<div class="or">or</div>' if primary and secondary else ""
    error = f'<p class="error" role="alert">{html.escape(message)}</p>' if message else ""
    return _PAGE.format(error=error, controls=primary + divider + secondary or _HELP)
