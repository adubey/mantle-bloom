import assert from "node:assert/strict";
import { test } from "node:test";
import { DataTexture, FloatType, RedFormat, RGBAFormat, UnsignedByteType } from "three";
import { updateRangeTexture, updateSutureTexture } from "../src/range/rangeTextures";

test("same-sized uploads retain the texture and mark changed pixels for upload", () => {
  const slot = { value: null as DataTexture | null };
  const first = new Float32Array(4);
  updateRangeTexture(slot, first, 2, 2);
  const texture = slot.value!;
  const version = texture.version;
  let disposals = 0;
  texture.addEventListener("dispose", () => disposals++);
  first[0] = 42;
  updateRangeTexture(slot, first, 2, 2);
  assert.equal(slot.value, texture);
  assert.equal(texture.image.data![0], 42);
  const replacement = new Float32Array([1, 2, 3, 4]);
  updateRangeTexture(slot, replacement, 2, 2);
  assert.equal(slot.value, texture);
  assert.equal(texture.image.data, replacement);
  assert.equal(texture.version, version + 2);
  assert.equal(texture.format, RedFormat);
  assert.equal(texture.type, FloatType);
  assert.equal(disposals, 0);
});

test("changed dimensions or pixel type dispose the old texture exactly once", () => {
  const slot = { value: null as DataTexture | null };
  updateRangeTexture(slot, new Float32Array(4), 2, 2);
  const first = slot.value!;
  let disposals = 0;
  first.addEventListener("dispose", () => disposals++);
  updateRangeTexture(slot, new Float32Array(4), 4, 1);
  assert.notEqual(slot.value, first);
  slot.value!.addEventListener("dispose", () => disposals++);
  updateRangeTexture(slot, new Uint8Array(16), 4, 1);
  assert.equal(disposals, 2);
  assert.equal(slot.value!.format, RGBAFormat);
  assert.equal(slot.value!.type, UnsignedByteType);
});

test("the suture reuses storage until its trace length changes", () => {
  const slot = { value: null as DataTexture | null };
  updateSutureTexture(slot, [1, 2]);
  const texture = slot.value!;
  const pixels = texture.image.data!;
  updateSutureTexture(slot, [3, 4]);
  assert.equal(slot.value, texture);
  assert.equal(texture.image.data, pixels);
  assert.deepEqual([...pixels], [3, 4]);
  updateSutureTexture(slot, [5, 6, 7]);
  assert.notEqual(slot.value, texture);
  assert.deepEqual([...slot.value!.image.data!], [5, 6, 7]);
});
