"""Walk the water lesson in a real (headless) Firefox, every step on both planets at two widths (#1220, milestone 12).

  python3 analysis/issue1220/browser_walkthrough.py --out /some/dir

It starts its own hosted front process (`app.hosted`, the built frontend from `frontend/dist`, a temporary
checkpoint directory) and its own headless Firefox (a throwaway profile, Marionette on a free port), so neither
touches anything already running. It never quits or signals any other Firefox. Needs `backend/.venv`,
`npm run build` in `frontend/` and Firefox at the usual macOS path (or `--firefox`).

For each planet and width it saves one screenshot per step and prints a JSON report: each step's headings, whether
the planet picture is there and painted, whether the page scrolls sideways, and the facts a reader checks (the
made-up note, the table's rows, what the comparison says). A step that cannot be reached is reported, not hidden.
"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
FIREFOX = "/Applications/Firefox.app/Contents/MacOS/firefox"
# A wide window, a laptop screen (the table must be on screen without scrolling) and a phone.
WIDTHS = ((1200, 1000), (1440, 780), (420, 900))
PLANETS = (("earth", "Earth"), ("made_up", "A made-up planet"))

# Helpers injected into the page: click a button by its name, set a React-controlled input, and read the step's facts.
PAGE_JS = r"""
window.__w = {
  name: (b) => (b.getAttribute('aria-label') || b.textContent).trim(),
  click(text) {
    const b = [...document.querySelectorAll('button')].find((x) => this.name(x) === text && !x.disabled);
    if (!b) return false;
    b.scrollIntoView({block: 'center'});
    b.click();
    return true;
  },
  set(el, value) {
    if (!el) return false;
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value').set.call(el, String(value));
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
    return true;
  },
  facts() {
    const canvas = document.querySelector('.lesson-planet canvas');
    let painted = null;
    if (canvas) {
      const px = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
      let n = 0;
      for (let i = 3; i < px.length; i += 4) if (px[i] > 0) n++;
      painted = n / (px.length / 4);
    }
    return {
      headings: [...document.querySelectorAll('h1, h2')].map((h) => h.textContent.trim()).slice(0, 3),
      planetShown: !!canvas, planetPaintedShare: painted === null ? null : Math.round(painted * 100) / 100,
      planetInfo: (document.querySelector('.lesson-planet-info') || {textContent: ''}).textContent.trim().slice(0, 160),
      madeUpNote: !!document.body.innerText.match(/This is a made-up planet, not a real place/),
      arrowsNote: !!document.body.innerText.match(/Gold arrows show where the water/),
      // Where the table starts, against the height of the window: on a laptop screen it must start inside the window.
      tableTop: (() => { const t = document.querySelector('table'); return t ? Math.round(t.getBoundingClientRect().top) : null; })(),
      nextTop: (() => { const b = [...document.querySelectorAll('button')].find((x) => this.name(x) === 'Next'); return b ? Math.round(b.getBoundingClientRect().top) : null; })(),
      windowHeight: window.innerHeight,
      scrollsSideways: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
      rows: [...document.querySelectorAll('table tbody th')].map((th) => th.textContent.trim()),
      buttons: [...document.querySelectorAll('button')].filter((b) => !b.disabled).map((b) => this.name(b)).slice(0, 14),
      notes: [...document.querySelectorAll('.lesson-note, [role=alert]')].map((n) => n.textContent.trim().slice(0, 110)).slice(0, 4),
      nextDisabled: (() => { const b = [...document.querySelectorAll('button')].find((x) => this.name(x) === 'Next'); return b ? b.disabled : null; })(),
    };
  },
};
return true;
"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Marionette:
    def __init__(self, port: int) -> None:
        self.sock = None
        for _ in range(80):
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
                break
            except OSError:
                time.sleep(0.5)
        if self.sock is None:
            raise SystemExit("Firefox did not offer Marionette")
        self.buf = b""
        self.id = 0
        self._read()  # the hello message

    def _read(self):
        while b":" not in self.buf:
            self.buf += self.sock.recv(65536)
        head, rest = self.buf.split(b":", 1)
        size = int(head)
        while len(rest) < size:
            rest += self.sock.recv(65536)
        self.buf = rest[size:]
        return json.loads(rest[:size])

    def call(self, command: str, params: dict | None = None):
        self.id += 1
        body = json.dumps([0, self.id, command, params or {}]).encode()
        self.sock.sendall(str(len(body)).encode() + b":" + body)
        while True:
            reply = self._read()
            if isinstance(reply, list) and reply[0] == 1 and reply[1] == self.id:
                if reply[2]:
                    raise RuntimeError(f"{command}: {reply[2]}")
                return reply[3]

    def js(self, script: str, *args):
        return self.call("WebDriver:ExecuteScript", {"script": script, "args": list(args)})["value"]


class Walk:
    def __init__(self, browser: Marionette, out: Path, base: str) -> None:
        self.b, self.out, self.base = browser, out, base
        self.report: list[dict] = []
        self.failed_clicks: list[str] = []
        self.where = ""  # "<planet> <width>", so a failure names the walk it happened in

    def click(self, text: str, wait: float = 0.6) -> bool:
        ok = bool(self.b.js("return window.__w.click(arguments[0]);", text))
        if not ok:  # a button that is missing or disabled (a step that cannot be left) is reported, not hidden
            self.failed_clicks.append(f"{self.where}: {text}")
        time.sleep(wait)
        return ok

    def wait_for(self, predicate_js: str, seconds: float = 8.0) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            if self.b.js(f"return !!({predicate_js});"):
                return True
            time.sleep(0.25)
        return False

    def slide(self, value: int) -> None:
        """Move the sunlight slider and wait for the readout to change (or, if it cannot, for a pause), so a slow render is not
        recorded under the new setting's label."""
        info = "(document.querySelector('.lesson-planet-info') || {textContent: ''}).textContent"
        before = self.b.js(f"return {info};")
        self.b.js("window.__w.set(document.querySelector('input[type=range]'), arguments[0]); return true;", value)
        end = time.time() + 5.0
        while time.time() < end and self.b.js(f"return {info};") == before:
            time.sleep(0.2)
        time.sleep(0.4)

    def shot(self, planet: str, width: int, step: str, extra: dict | None = None) -> None:
        name = f"{planet}-{width}-{step}"
        data = self.b.call("WebDriver:TakeScreenshot", {"full": True})["value"]
        (self.out / f"{name}.png").write_bytes(base64.b64decode(data))
        self.report.append({"shot": name, **self.b.js("return window.__w.facts();"), **(extra or {})})

    def fill_estimates(self, value: str = "decades") -> int:
        return self.b.js(
            "const boxes = [...document.querySelectorAll('table select')];"
            "boxes.forEach((i) => window.__w.set(i, arguments[0])); return boxes.length;", value)

    def lesson(self, planet: str, label: str, width: int, height: int) -> None:
        self.where = f"{planet} {width}"
        self.b.call("WebDriver:SetWindowRect", {"width": width, "height": height})
        self.b.call("WebDriver:Navigate", {"url": f"{self.base}/lessons/water"})
        self.wait_for("document.querySelector('h1')")
        self.b.js(PAGE_JS)
        self.click(label)
        self.wait_for("document.querySelector('.lesson-planet-choice button[aria-pressed=true]')")
        time.sleep(1.5)  # the warm-up answers and the map arrive while the student reads
        self.shot(planet, width, "0-intro")
        self.click("Start")
        if not self.wait_for("document.querySelector('table')"):
            self.shot(planet, width, "stuck-no-table")
            self.failed_clicks.append(f"{self.where}: the lesson never reached its table")
            return
        self.wait_for("document.querySelector('.lesson-planet canvas')")
        time.sleep(0.5)
        self.shot(planet, width, "1-see")
        # Each reservoir that has a place on the planet, selected in turn: the whole reservoir should light up.
        for label_, step_ in (("Liquid ocean", "1-see-ocean"), ("Rivers", "1-see-rivers"), ("Lakes and lake ice", "1-see-lakes"),
                              ("Glaciers and ice sheets", "1-see-ice")):
            self.click(label_)
            time.sleep(0.4)
            self.shot(planet, width, step_)
        self.click("Atmosphere")  # step 1's task: select a reservoir
        self.click("Next")
        self.shot(planet, width, "2-read-before")
        self.b.js("const b = document.querySelectorAll('button'); [...b].find((x) => x.textContent.trim() === 'Where does it go?')?.click(); return true;")
        time.sleep(0.5)
        self.shot(planet, width, "2-read")
        # The arrows for a river's water and then, beside them, the ice's.
        for index_, step_ in ((2, "2-read-rivers"), (4, "2-read-ice")):
            self.b.js("const b = document.querySelectorAll('button'); [...b].filter((x) => x.textContent.trim() === 'Where does it go?')[arguments[0]]?.click(); return true;", index_)
            time.sleep(0.5)
            self.shot(planet, width, step_)
        # The button under the planet does what "Where does it go?" does, and turns the table to that row.
        for kind in ("Rivers", "Lakes"):
            self.click(f"{kind} on the planet")
            time.sleep(0.8)  # the rows slide to their places
            self.shot(planet, width, f"2-read-planet-{kind.lower()}")
        self.click("Next")
        boxes = self.fill_estimates()
        self.shot(planet, width, "3-calculate", {"estimateBoxes": boxes})
        self.click("Next")
        self.click("Shorter")
        self.b.js("window.__w.set(document.querySelector('input[type=range]'), 4); return true;")
        # How much the time changed is asked once the changed numbers are on screen.
        self.wait_for("[...document.querySelectorAll('button')].some((b) => b.textContent.trim() === '10% to 25%')")
        self.click("10% to 25%")
        self.wait_for("![...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Next').disabled")
        time.sleep(0.5)
        self.shot(planet, width, "4-change")
        self.click("Next")
        self.shot(planet, width, "5-found")
        self.click("Next")
        self.shot(planet, width, "6-explore")
        self.b.js("window.__w.set(document.querySelector('input[type=range]'), -4); return true;")
        time.sleep(1.2)
        self.shot(planet, width, "6-explore-minus4")
        # The largest river's readout at -4%, today and +4%: its mouth discharge is the one thing on the map that changes with the
        # sunlight, and it does not change in one direction on every planet (the README lists the exceptions).
        self.click("Rivers on the planet")
        self.shot(planet, width, "6-rivers-minus4")
        self.slide(0)
        self.shot(planet, width, "6-rivers-today")
        self.slide(4)
        self.shot(planet, width, "6-rivers-plus4")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True, help="directory for the screenshots (created)")
    ap.add_argument("--firefox", default=FIREFOX)
    ap.add_argument("--report", type=Path, help="also write the JSON report here")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    server_port, marionette_port = free_port(), free_port()
    checkpoints = tempfile.mkdtemp(prefix="water-walk-ckpt-")
    profile = tempfile.mkdtemp(prefix="water-walk-profile-")
    (Path(profile) / "user.js").write_text(
        f'user_pref("marionette.port", {marionette_port});\nuser_pref("browser.shell.checkDefaultBrowser", false);\n')
    env = {"MANTLE_BLOOM_CHECKPOINT_DIR": checkpoints, "MANTLE_BLOOM_FRONTEND_DIST": str(ROOT / "frontend" / "dist"), "PATH": "/usr/bin:/bin"}
    server = subprocess.Popen(
        [str(ROOT / "backend" / ".venv" / "bin" / "uvicorn"), "app.hosted:app", "--host", "127.0.0.1", "--port", str(server_port), "--log-level", "warning"],
        cwd=ROOT / "backend", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    firefox = subprocess.Popen(
        [args.firefox, "--headless", "--marionette", "--no-remote", "--new-instance", "--profile", profile],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    report: list[dict] = []
    try:
        browser = Marionette(marionette_port)
        browser.call("WebDriver:NewSession", {"capabilities": {}})
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", server_port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.2)
        walk = Walk(browser, args.out, f"http://127.0.0.1:{server_port}")
        for planet, label in PLANETS:
            for width, height in WIDTHS:
                walk.lesson(planet, label, width, height)
        report = walk.report
        if walk.failed_clicks:
            report.append({"failed_clicks": walk.failed_clicks})
    finally:
        try:
            browser.call("Marionette:Quit")  # type: ignore[possibly-undefined]
        except Exception:
            pass
        time.sleep(1)
        firefox.kill()  # only the process started above, by its own handle
        server.terminate()
        server.wait(timeout=20)
        shutil.rmtree(profile, ignore_errors=True)
        shutil.rmtree(checkpoints, ignore_errors=True)
    text = json.dumps(report, indent=1)
    if args.report:
        args.report.write_text(text + "\n")
    print(text)
    failed = [x for x in report if "failed_clicks" in x]
    if failed:
        print(f"FAILED: clicks that found no enabled button: {[c for x in failed for c in x['failed_clicks']]}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
