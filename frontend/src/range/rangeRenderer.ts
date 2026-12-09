// three.js scene for the mountain-range view: a square terrain mesh in chunks, each drawn at
// the level of detail its distance needs. World units are km: x east, -z north, y up.

import {
  BufferAttribute, BufferGeometry, ClampToEdgeWrapping, DataTexture, FloatType, GLSL3, Mesh, NearestFilter,
  PerspectiveCamera, RedFormat, RGBAFormat, Scene, ShaderMaterial, Sphere, UnsignedByteType, Vector2, Vector3,
  WebGLRenderer,
} from "three";
import { MapControls } from "three/examples/jsm/controls/MapControls.js";
import { MAP_KM, type RangeFrame } from "./rangeFrame";
import { TERRAIN_FRAGMENT_SHADER, TERRAIN_VERTEX_SHADER } from "./rangeShaders";

const CHUNKS = 8;
const CHUNK_KM = MAP_KM / CHUNKS;
const FOV_DEG = 40;
const STRIDES = [1, 2, 4, 8, 16];
// Aim for mesh vertices about this many pixels apart.
const PIXELS_PER_VERTEX = 2.5;

export interface RangeViewOptions {
  mode: number;
  showRivers: boolean;
  exaggerateChannels: boolean;
  showSuture: boolean;
  showFaults: boolean;
  exaggeration: number;
}

export interface Pointer {
  eastKm: number;
  northKm: number;
}

export interface RangeRenderer {
  setFrame(frame: RangeFrame, sutureKm: number[], thrustKm: number[]): void;
  setOptions(options: RangeViewOptions): void;
  // The map point under a canvas pixel, or null off the map.
  pick(x: number, y: number): Pointer | null;
  // Kilometres spanned by one CSS pixel at the view's centre.
  kmPerPixel(): number;
  dispose(): void;
}

// A unit grid of `segments` squared, with a skirt ring dropped from its border.
function chunkGeometry(segments: number): BufferGeometry {
  const side = segments + 3; // one skirt row and column on each side
  const position = new Float32Array(side * side * 3);
  const skirt = new Float32Array(side * side);
  for (let j = 0; j < side; j++) {
    for (let i = 0; i < side; i++) {
      const k = j * side + i;
      position[3 * k] = Math.min(Math.max(i - 1, 0), segments) / segments;
      position[3 * k + 1] = Math.min(Math.max(j - 1, 0), segments) / segments;
      skirt[k] = i === 0 || j === 0 || i === side - 1 || j === side - 1 ? 1 : 0;
    }
  }
  const index: number[] = [];
  for (let j = 0; j < side - 1; j++) {
    for (let i = 0; i < side - 1; i++) {
      const a = j * side + i;
      index.push(a, a + 1, a + side, a + 1, a + side + 1, a + side);
    }
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(position, 3));
  geometry.setAttribute("skirt", new BufferAttribute(skirt, 1));
  geometry.setIndex(index);
  return geometry;
}

function floatTexture(data: Float32Array, width: number, height: number): DataTexture {
  return dataTexture(new DataTexture(data, width, height, RedFormat, FloatType));
}

function dataTexture(texture: DataTexture): DataTexture {
  texture.minFilter = texture.magFilter = NearestFilter;
  texture.wrapS = texture.wrapT = ClampToEdgeWrapping;
  texture.needsUpdate = true;
  return texture;
}

export function createRangeRenderer(canvas: HTMLCanvasElement): RangeRenderer {
  const renderer = new WebGLRenderer({ canvas, antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.setClearColor(0x0b0d12);
  const scene = new Scene();
  const camera = new PerspectiveCamera(FOV_DEG, 1, 0.5, 8000);
  camera.position.set(MAP_KM / 2, 1350, -MAP_KM / 2 + 420);

  const controls = new MapControls(camera, canvas);
  controls.target.set(MAP_KM / 2, 0, -MAP_KM / 2);
  controls.zoomToCursor = true;
  controls.minDistance = 8;
  controls.maxDistance = 2600;
  controls.maxPolarAngle = Math.PI * 0.42;
  controls.update();

  const uniforms = {
    uElevation: { value: null as DataTexture | null },
    uIce: { value: null as DataTexture | null },
    uRain: { value: null as DataTexture | null },
    uSurface: { value: null as DataTexture | null },
    uSuture: { value: null as DataTexture | null },
    uThrust: { value: null as DataTexture | null },
    uCells: { value: 1 },
    uExaggeration: { value: 5 },
    uMode: { value: 0 },
    uShowRivers: { value: true },
    uExaggerateChannels: { value: true },
    uShowSuture: { value: false },
    uShowFaults: { value: false },
  };

  const geometries = new Map<number, BufferGeometry>();
  let frame: RangeFrame | null = null;
  let scheduled = 0;

  const chunks: { mesh: Mesh<BufferGeometry, ShaderMaterial>; centre: Vector3 }[] = [];
  for (let j = 0; j < CHUNKS; j++) {
    for (let i = 0; i < CHUNKS; i++) {
      const material = new ShaderMaterial({
        glslVersion: GLSL3,
        vertexShader: TERRAIN_VERTEX_SHADER,
        fragmentShader: TERRAIN_FRAGMENT_SHADER,
        // Textures and options are shared between chunks; only the placement differs.
        uniforms: { ...uniforms, uChunkOrigin: { value: new Vector2(i * CHUNK_KM, j * CHUNK_KM) }, uChunkSize: { value: CHUNK_KM } },
      });
      const mesh = new Mesh(new BufferGeometry(), material);
      const centre = new Vector3((i + 0.5) * CHUNK_KM, 0, -(j + 0.5) * CHUNK_KM);
      mesh.visible = false;
      scene.add(mesh);
      chunks.push({ mesh, centre });
    }
  }

  function geometryFor(segments: number, centre: Vector3): BufferGeometry {
    const key = segments * 1000 + Math.round(centre.x) + Math.round(-centre.z) * 10000;
    let geometry = geometries.get(key);
    if (!geometry) {
      const shared = geometries.get(-segments) ?? chunkGeometry(segments);
      geometries.set(-segments, shared);
      // Same buffers, own bounds: the vertex shader moves them, so three can't infer them.
      geometry = new BufferGeometry();
      geometry.setIndex(shared.getIndex());
      geometry.setAttribute("position", shared.getAttribute("position"));
      geometry.setAttribute("skirt", shared.getAttribute("skirt"));
      geometry.boundingSphere = new Sphere(centre.clone(), CHUNK_KM * 1.2);
      geometries.set(key, geometry);
    }
    return geometry;
  }

  function kmPerPixelAt(distance: number): number {
    return (2 * distance * Math.tan((FOV_DEG * Math.PI) / 360)) / Math.max(canvas.clientHeight, 1);
  }

  function chooseDetail() {
    if (!frame) return;
    const cellKm = MAP_KM / frame.n;
    for (const { mesh, centre } of chunks) {
      const distance = Math.max(camera.position.distanceTo(centre) - CHUNK_KM / 2, 1);
      const wanted = (kmPerPixelAt(distance) * PIXELS_PER_VERTEX) / cellKm;
      const stride = STRIDES.reduce((best, s) => (s <= wanted ? s : best), STRIDES[0]);
      mesh.geometry = geometryFor(Math.ceil(frame.n / CHUNKS / stride), centre);
      mesh.visible = true;
    }
  }

  function draw() {
    scheduled = 0;
    const { clientWidth: width, clientHeight: height } = canvas;
    if (!width || !height) return;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    chooseDetail();
    renderer.render(scene, camera);
  }

  function requestDraw() {
    scheduled ||= requestAnimationFrame(draw);
  }

  controls.addEventListener("change", requestDraw);
  const resize = new ResizeObserver(requestDraw);
  resize.observe(canvas);

  function replace(slot: { value: DataTexture | null }, texture: DataTexture) {
    slot.value?.dispose();
    slot.value = texture;
  }

  function heightAt(eastKm: number, northKm: number): number {
    if (!frame) return 0;
    const col = Math.min(Math.max(Math.floor((eastKm / MAP_KM) * frame.n), 0), frame.n - 1);
    const row = Math.min(Math.max(Math.floor((northKm / MAP_KM) * frame.n), 0), frame.n - 1);
    return (frame.elevationM[row * frame.n + col] / 1000) * uniforms.uExaggeration.value;
  }

  return {
    setFrame(next, sutureKm, thrustKm) {
      frame = next;
      uniforms.uCells.value = next.n;
      replace(uniforms.uElevation, floatTexture(next.elevationM, next.n, next.n));
      replace(uniforms.uIce, floatTexture(next.iceM, next.n, next.n));
      replace(uniforms.uRain, floatTexture(next.rainM, next.coarseN, next.coarseN));
      replace(uniforms.uSurface, dataTexture(new DataTexture(next.surface, next.n, next.n, RGBAFormat, UnsignedByteType)));
      replace(uniforms.uSuture, floatTexture(Float32Array.from(sutureKm), sutureKm.length, 1));
      replace(uniforms.uThrust, floatTexture(Float32Array.from(thrustKm), thrustKm.length, 1));
      requestDraw();
    },
    setOptions(options) {
      uniforms.uMode.value = options.mode;
      uniforms.uShowRivers.value = options.showRivers;
      uniforms.uExaggerateChannels.value = options.exaggerateChannels;
      uniforms.uShowSuture.value = options.showSuture;
      uniforms.uShowFaults.value = options.showFaults;
      uniforms.uExaggeration.value = options.exaggeration;
      requestDraw();
    },
    pick(x, y) {
      const ray = new Vector3((x / canvas.clientWidth) * 2 - 1, 1 - (y / canvas.clientHeight) * 2, 0.5)
        .unproject(camera)
        .sub(camera.position)
        .normalize();
      if (ray.y >= 0) return null;
      // March from the highest the terrain can stand down to where the ray goes under it.
      const top = 10 * uniforms.uExaggeration.value;
      const start = Math.max((top - camera.position.y) / ray.y, 0);
      const stride = kmPerPixelAt(camera.position.y) + 0.2;
      const at = new Vector3();
      for (let t = start, i = 0; i < 4000; i++, t += stride) {
        at.copy(camera.position).addScaledVector(ray, t);
        const inside = at.x >= 0 && at.x < MAP_KM && -at.z >= 0 && -at.z < MAP_KM;
        if (inside && at.y <= heightAt(at.x, -at.z)) return { eastKm: at.x, northKm: -at.z };
        if (at.y < -top) break;
      }
      return null;
    },
    kmPerPixel: () => kmPerPixelAt(camera.position.distanceTo(controls.target)),
    dispose() {
      cancelAnimationFrame(scheduled);
      resize.disconnect();
      controls.dispose();
      for (const geometry of geometries.values()) geometry.dispose();
      for (const { mesh } of chunks) mesh.material.dispose();
      for (const slot of [uniforms.uElevation, uniforms.uIce, uniforms.uRain, uniforms.uSurface, uniforms.uSuture, uniforms.uThrust]) {
        slot.value?.dispose();
      }
      renderer.dispose();
    },
  };
}
