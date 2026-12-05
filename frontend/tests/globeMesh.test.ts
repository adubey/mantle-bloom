import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import { decodeGlobeMesh, type ElevationPalette } from "../src/globeMesh.js";

// Written by backend unit_tests/test_globe_mesh.py (write_golden_fixture), which checks its
// encoder against the same bytes.
function fixture(): ArrayBuffer {
  const bytes = readFileSync(new URL("./fixtures/globe_mesh_v1.bin", import.meta.url));
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
}

function withHeader(edit: (header: Record<string, unknown>) => void): ArrayBuffer {
  const buf = fixture();
  const view = new DataView(buf);
  const length = view.getUint32(8, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 12, length)));
  edit(header);
  const text = new TextEncoder().encode(JSON.stringify(header));
  assert.ok(text.length <= length, "edited header must fit in the original header's space");
  const bytes = new Uint8Array(buf);
  bytes.fill(0x20, 12, 12 + length);
  bytes.set(text, 12);
  return buf;
}

describe("decodeGlobeMesh", () => {
  it("decodes the golden octahedron fixture", () => {
    const mesh = decodeGlobeMesh(fixture());
    assert.equal(mesh.header.field, "elevation");
    assert.equal(mesh.header.world_id, "golden");
    assert.equal(mesh.header.steps_taken, 120);
    assert.equal(mesh.header.vertex_count, 6);
    assert.equal(mesh.header.triangle_count, 8);
    assert.deepEqual(Array.from(mesh.positions.subarray(0, 3)), [1, 0, 0]);
    assert.equal(mesh.triangles.length, 24);
    assert.ok(Array.from(mesh.triangles).every((index) => index < 6));
    assert.deepEqual(Array.from(mesh.attributes.elevation_m), [-4000, -200, 0, 40, 1200, 6000]);
    assert.deepEqual(Array.from(mesh.attributes.flags), [1, 1, 0, 2, 8, 16]);
    assert.deepEqual(Array.from(mesh.attributes.sea_ice_cover), [255, 128, 0, 0, 0, 0]);
    assert.ok(mesh.attributes.hillshade instanceof Float32Array);
    assert.equal((mesh.header.palette as ElevationPalette).stops_m.length, 11);
  });

  it("returns views into the body, not copies", () => {
    const buf = fixture();
    assert.equal(decodeGlobeMesh(buf).positions.buffer, buf);
  });

  it("rejects a bad magic", () => {
    const buf = fixture();
    new Uint8Array(buf)[0] = 0x58;
    assert.throws(() => decodeGlobeMesh(buf), /bad magic/);
  });

  it("rejects an unsupported version", () => {
    const buf = fixture();
    new DataView(buf).setUint32(4, 2, true);
    assert.throws(() => decodeGlobeMesh(buf), /version 2/);
  });

  it("rejects an out-of-bounds section", () => {
    const buf = withHeader((header) => {
      const sections = header.sections as Array<Record<string, number>>;
      sections[sections.length - 1].offset = 1 << 20;
    });
    assert.throws(() => decodeGlobeMesh(buf), /past the end/);
  });

  it("rejects a misaligned section", () => {
    const buf = withHeader((header) => {
      (header.sections as Array<Record<string, number>>)[0].offset += 2;
    });
    assert.throws(() => decodeGlobeMesh(buf), /aligned/);
  });

  it("rejects a section whose length doesn't match its count", () => {
    const buf = withHeader((header) => {
      header.vertex_count = 5;
    });
    assert.throws(() => decodeGlobeMesh(buf), /expected/);
  });
});
