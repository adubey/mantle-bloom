import "./domSetup";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, it } from "node:test";
import { cleanup, render, screen } from "@testing-library/react";
import { fill, formatNumber, pickLanguage, registerLanguage, setLanguage, t } from "../src/lessons/i18n";
import { Rich } from "../src/lessons/Rich";
import { Ended } from "../src/lessons/Ended";
import en from "../src/lessons/locales/en.json";

const LESSONS_DIR = join(import.meta.dirname, "../src/lessons");

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "locales" ? [] : sourceFiles(path);
    return /\.tsx?$/.test(entry.name) ? [path] : [];
  });
}

const placeholders = (message: string) => [...message.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

afterEach(() => {
  cleanup();
  setLanguage("en");
});

describe("lesson text catalogs", () => {
  it("every locale file has the same keys and placeholders as English", () => {
    const files = readdirSync(join(LESSONS_DIR, "locales")).filter((f) => f.endsWith(".json") && f !== "en.json");
    for (const file of files) {
      const other = JSON.parse(readFileSync(join(LESSONS_DIR, "locales", file), "utf8")) as Record<string, string>;
      assert.deepEqual(Object.keys(other).sort(), Object.keys(en).sort(), file);
      for (const [key, message] of Object.entries(other)) {
        assert.deepEqual(placeholders(message), placeholders(en[key as keyof typeof en]), `${file}: ${key}`);
      }
    }
  });

  it("every English message is used by the code, so dead text does not pile up", () => {
    const source = sourceFiles(LESSONS_DIR).map((f) => readFileSync(f, "utf8")).join("\n");
    const unused = Object.keys(en).filter((key) => !source.includes(`"${key}"`));
    assert.deepEqual(unused, []);
  });

  it("keeps links to https and no markup beyond [text](url) and *title*", () => {
    for (const [key, message] of Object.entries(en)) {
      assert.ok(!/<[a-z/]/i.test(message), `${key} has HTML`);
      for (const link of message.matchAll(/\]\(([^)]*)\)/g)) assert.match(link[1], /^https:\/\//, key);
    }
  });
});

describe("t", () => {
  it("fills placeholders and leaves unknown ones visible", () => {
    assert.equal(fill("{a} and {b}", { a: 1 }), "1 and {b}");
    assert.equal(t("nav.stepOf", { n: 2, total: 5 }), "Step 2 of 5");
  });

  it("uses another language when it has the message, and English when it does not", () => {
    registerLanguage("xx", { "nav.next": "Siguiente" });
    setLanguage("xx");
    assert.equal(t("nav.next"), "Siguiente");
    assert.equal(t("nav.back"), "Back");
  });

  it("translates what a lesson component shows", () => {
    registerLanguage("xx", { "ended.doneTitle": "Todo listo", "ended.restart": "Otra vez" });
    setLanguage("xx");
    render(<Ended reason="done" onRestart={() => {}} />);
    assert.ok(screen.getByRole("heading", { name: "Todo listo" }));
    assert.ok(screen.getByRole("button", { name: "Otra vez" }));
  });

  it("ignores a language it has no file for", () => {
    setLanguage("zz");
    assert.equal(t("nav.next"), "Next");
  });
});

describe("pickLanguage", () => {
  it("takes the first requested language that is available, by its primary tag", () => {
    assert.equal(pickLanguage(["fr-CA", "en"], ["en", "fr"]), "fr");
    assert.equal(pickLanguage(["de", "es-MX"], ["en", "es"]), "es");
    assert.equal(pickLanguage(["de"], ["en", "es"]), "en");
    assert.equal(pickLanguage([], ["en"]), "en");
  });
});

describe("formatNumber", () => {
  it("formats in the page's language", () => {
    assert.equal(formatNumber(50000), "50,000");
    assert.equal(formatNumber(140.94, 1), "140.9");
    assert.equal(formatNumber(1, 2, 0), "1");
  });
});

describe("Rich", () => {
  it("makes links open in a new tab and titles italic, and leaves other text alone", () => {
    registerLanguage("xx", { "seaLevel.intro.read1": "Un *Libro* [aquí](https://example.org/a) <b>no</b>" });
    setLanguage("xx");
    render(<p><Rich id="seaLevel.intro.read1" /></p>);
    const link = screen.getByRole("link", { name: "aquí" });
    assert.equal(link.getAttribute("href"), "https://example.org/a");
    assert.equal(link.getAttribute("target"), "_blank");
    assert.match(link.getAttribute("rel") ?? "", /noopener/);
    assert.equal(screen.getByText("Libro").tagName, "CITE");
    assert.ok(screen.getByText(/<b>no<\/b>/));
  });

  it("does not turn a link to a non-https address into a link", () => {
    registerLanguage("xx", { "seaLevel.intro.read1": "[x](javascript:alert(1))" });
    setLanguage("xx");
    render(<p><Rich id="seaLevel.intro.read1" /></p>);
    assert.equal(screen.queryAllByRole("link").length, 0);
  });
});
