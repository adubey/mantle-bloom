// The WebGL `FrameSource` for tessellated recordings (#1166): an offscreen canvas at exactly the
// recording size, drawn by the live view's renderer (tessellatedRenderer.ts).

import { type Projection, type RecordingFrameData } from "./api";
import { canvasPngBlob } from "./canvasPng";
import { decodeGlobeMesh } from "./globeMesh";
import { globeSurface } from "./globeSurface";
import { drawArrowLayers } from "./arrowDrawing";
import { arrowLayers } from "./mapLayers";
import { type Mat3 } from "./rotation";
import { createGlobeScene, disposeGlobeScene, emptyUploadedRefs, placeCamera, renderFrame, setViewRotation, showMesh, syncDataLines, syncGraticule, syncShading } from "./tessellatedRenderer";
import { tessellatedProjector } from "./tessellatedPicking";
import type { TessellatedLines } from "./tessellatedLines";
import type { FrameSource } from "./tessellatedRecorder";

export interface FrameRendererOptions {
  width: number;
  height: number;
  projection: Projection;
  rotation: Mat3;
  // The globe camera distance when recording started; unused by the flat maps.
  distance: number;
  lines: TessellatedLines;
}

export function createGlFrameRenderer(options: FrameRendererOptions): FrameSource {
  const { width, height, projection, rotation, distance, lines } = options;
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  // pixelRatio 1: the PNG is exactly width x height, whatever this screen's devicePixelRatio.
  const globe = createGlobeScene(canvas, { pixelRatio: 1, preserveDrawingBuffer: true });
  globe.renderer.setSize(width, height, false);
  placeCamera(globe.camera, distance, width, height);
  setViewRotation(globe, rotation);
  // The graticule is static, so it is built once; the data layers are new objects every frame.
  const graticule = emptyUploadedRefs();
  // The arrows are drawn in 2D, over a copy of the GL frame.
  const composite = document.createElement("canvas");
  composite.width = width;
  composite.height = height;
  const context = composite.getContext("2d");
  if (!context) throw new Error("couldn't get a 2D context for the recording");
  const project = tessellatedProjector({ projection, distance, width, height }, rotation);
  let contextLost = false;
  canvas.addEventListener("webglcontextlost", (event) => {
    event.preventDefault();
    contextLost = true;
  });

  return {
    async render(frame: RecordingFrameData): Promise<Blob> {
      if (contextLost) throw new Error("the recording's WebGL context was lost");
      showMesh(globe, globeSurface(decodeGlobeMesh(frame.mesh)));
      // A new frame's line data is new objects, so every enabled layer re-uploads.
      const uploaded = { ...emptyUploadedRefs(), graticuleBuilt: graticule.graticuleBuilt };
      syncGraticule(globe, uploaded, lines);
      graticule.graticuleBuilt = uploaded.graticuleBuilt;
      syncDataLines(globe, uploaded, lines, {
        mapRivers: frame.lines.map_rivers ?? null,
        coastlineSegments: frame.lines.coastline_segments ?? [],
        plates: frame.lines.plates ?? [],
      });
      const mapLayers = frame.lines.map_layers ?? null;
      syncShading(globe, { shading: null }, lines, mapLayers);
      renderFrame(globe, projection, { width, height }, lines);
      // Give each frame a fresh 2D canvas backing store rather than drawing over the last one:
      // a toBlob() whose callback Firefox dropped can still hold the old canvas's encoder.
      composite.width = width;
      composite.height = height;
      context.drawImage(canvas, 0, 0);
      drawArrowLayers(context, arrowLayers(mapLayers, lines), project, width);
      return canvasPngBlob(composite);
    },
    dispose() {
      disposeGlobeScene(globe);
    },
  };
}
