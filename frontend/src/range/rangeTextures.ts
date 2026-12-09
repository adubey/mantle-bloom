// Keep GPU storage alive across Play frames; three.js uploads changed pixels in place (#1202).
import {
  ClampToEdgeWrapping, DataTexture, FloatType, NearestFilter, RedFormat, RGBAFormat, UnsignedByteType,
} from "three";

type Pixels = Float32Array | Uint8Array;

export function updateRangeTexture(slot: { value: DataTexture | null }, data: Pixels, width: number, height: number): void {
  const format = data instanceof Float32Array ? RedFormat : RGBAFormat;
  const type = data instanceof Float32Array ? FloatType : UnsignedByteType;
  let texture = slot.value;
  // WebGL texture storage has fixed dimensions and format. A new range can change them.
  if (!texture || texture.image.width !== width || texture.image.height !== height || texture.type !== type) {
    texture?.dispose();
    texture = new DataTexture(data, width, height, format, type);
    texture.minFilter = texture.magFilter = NearestFilter;
    texture.wrapS = texture.wrapT = ClampToEdgeWrapping;
    slot.value = texture;
  } else {
    texture.image.data = data;
  }
  texture.needsUpdate = true;
}

export function updateSutureTexture(slot: { value: DataTexture | null }, sutureKm: number[]): void {
  const previous = slot.value?.image.data;
  const data = previous instanceof Float32Array && previous.length === sutureKm.length
    ? previous : new Float32Array(sutureKm.length);
  data.set(sutureKm);
  updateRangeTexture(slot, data, sutureKm.length, 1);
}
