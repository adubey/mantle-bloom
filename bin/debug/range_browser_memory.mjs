#!/usr/bin/env node
/** Firefox allocation counter and 50-step /range regression for #1202.
 * Usage: PLAYWRIGHT_MODULE=/path/to/playwright/index.mjs node bin/debug/range_browser_memory.mjs
 *   --url http://127.0.0.1:8202 --out /path/to/result.json [--steps 50] [--headed]
 * Install Playwright + Firefox separately. Use an isolated app: this creates a seed-1
 * range at 500 m. Counts large typed-array backing-store requests and WebGL storage calls,
 * not RSS or engine-internal temporaries. Move the pointer throughout real backend Play.
 */
import { writeFile } from 'node:fs/promises';
import { parseArgs } from 'node:util';
const { values: args } = parseArgs({ options: {
  url: { type: 'string' }, out: { type: 'string' }, steps: { type: 'string', default: '50' },
  headed: { type: 'boolean', default: false },
} });
if (!args.url || !args.out) throw new Error('--url and --out are required');
const { firefox } = await import(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await firefox.launch({ headless: !args.headed });
const page = await browser.newPage({ viewport: { width: 1100, height: 760 } });
const errors = [];
page.on('pageerror', e => errors.push(String(e)));
page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
await page.addInitScript(() => {
  const c = { arrayBytes: 0, arrays: 0, created: 0, deleted: 0, storage: 0, uploads: 0, draws: 0, moves: 0, lost: 0 };
  window.rangeMemory = c;
  for (const name of ['Float32Array', 'Uint8Array']) {
    window[name] = new Proxy(window[name], { construct(target, args) {
      const array = Reflect.construct(target, args);
      if (!(args[0] instanceof ArrayBuffer) && array.byteLength >= 250000) {
        c.arrayBytes += array.byteLength;
        c.arrays++;
      }
      return array;
    } });
  }
  const original = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (...args) {
    const gl = original.apply(this, args);
    if (args[0] === 'webgl2' && gl && !gl.rangeInstrumented) {
      gl.rangeInstrumented = true;
      for (const [method, key] of Object.entries({ createTexture: 'created', deleteTexture: 'deleted', texStorage2D: 'storage', texImage2D: 'storage', texSubImage2D: 'uploads', drawElements: 'draws' })) {
        const fn = gl[method];
        gl[method] = function (...params) { c[key]++; return fn.apply(this, params); };
      }
      this.addEventListener('webglcontextlost', () => c.lost++);
      this.addEventListener('pointermove', () => c.moves++);
      const ext = gl.getExtension('WEBGL_debug_renderer_info');
      window.rangeGpu = gl.getParameter(ext ? ext.UNMASKED_RENDERER_WEBGL : gl.RENDERER);
    }
    return gl;
  };
});
const samples = [];
const started = Date.now();
const target = Number(args.steps);
try {
  await page.goto(`${args.url}/range`);
  const created = page.waitForResponse(r => r.url().endsWith('/range/api/new') && r.request().method() === 'POST');
  await page.getByRole('button', { name: 'Create', exact: true }).click();
  const response = await created;
  if (!response.ok()) throw new Error(`Create failed: ${response.status()}`);
  await Promise.race([
    page.waitForFunction(() => document.querySelector('.range-stats')?.textContent.includes('2000 × 2000') && document.querySelector('.range-stats div')?.textContent === 'Elapsed0.00 Myr' && window.rangeMemory.draws > 0, null, { timeout: 180000 }),
    page.waitForEvent('pageerror', { timeout: 180000 }).then(e => { throw e; }),
  ]);
  samples.push({ step: 0, ...await page.evaluate(() => ({ ...window.rangeMemory })) });
  await page.getByRole('button', { name: 'Play', exact: true }).click();
  let moves = 0;
  for (;;) {
    await page.mouse.move(700 + 150 * Math.sin(moves / 10), 350 + 100 * Math.cos(moves++ / 10));
    const step = await page.evaluate(() => {
      const text = document.querySelector('.range-stats div')?.textContent || '';
      return Math.round(Number(text.match(/[\d.]+/)?.[0] || 0) * 1e6 / 20000);
    });
    if (step > samples.at(-1).step) {
      const sample = { step, ...await page.evaluate(() => ({ ...window.rangeMemory })) };
      samples.push(sample);
      console.log(JSON.stringify(sample));
    }
    if (step >= target || errors.length) break;
    if (Date.now() - started > 900000) throw new Error('Play timed out');
    await page.waitForTimeout(80);
  }
  await page.getByRole('button', { name: 'Pause', exact: true }).click();
  await page.waitForTimeout(1500);
} catch (e) { errors.push(String(e)); }
const result = {
  browser: browser.version(), headed: args.headed, elapsedSeconds: (Date.now() - started) / 1000,
  gpu: await page.evaluate(() => window.rangeGpu).catch(() => null),
  grid: '2000x2000 (500 m)', seed: 1, stepYears: 20000, errors, samples,
  final: await page.evaluate(() => ({ ...window.rangeMemory })).catch(() => null),
  stats: await page.locator('.range-stats').textContent().catch(() => null),
};
await writeFile(args.out, JSON.stringify(result, null, 2) + '\n');
console.log(JSON.stringify({ output: args.out, errors, samples: samples.length }));
await browser.close();
if (errors.length || result.final?.lost || samples.at(-1)?.step < target) process.exitCode = 1;
