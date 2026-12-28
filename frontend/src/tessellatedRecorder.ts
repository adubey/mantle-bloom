// Draws a tessellated recording's frames in this tab (#1166). The server steps the world and
// encodes the video; for each frame it publishes the frame's data, this fetches it, draws it
// with the same renderer as the live view, and uploads the PNG. No React and no WebGL here:
// the drawing step is a `FrameSource`, so the loop is testable and a client-side encoder
// (WebCodecs) could replace the upload as another sink later.

import type { RecordingFrameData } from "./api";

// Draws one frame to an image. The GL implementation is tessellatedFrameRenderer.ts.
export interface FrameSource {
  render(frame: RecordingFrameData): Promise<Blob>;
  dispose(): void;
}

// Where a drawn frame goes: the server, which encodes it.
export interface FrameSink {
  // Null when the frame is no longer waiting (another tab or an earlier attach already drew it).
  fetchFrame(frame: number, signal: AbortSignal): Promise<RecordingFrameData | null>;
  uploadFrame(frame: number, png: Blob, signal: AbortSignal): Promise<void>;
}

export interface TessellatedRecorder {
  // The server published `frame`: queue it. Repeats (a reattach replays them) are ignored.
  frameReady(frame: number): void;
  // Stops after the frame in flight and releases the renderer.
  dispose(): void;
}

export function createTessellatedRecorder(
  source: FrameSource,
  sink: FrameSink,
  // A frame was drawn and uploaded; `png` is for the live preview.
  onFrameDone: (frame: number, png: Blob) => void,
  onError: (error: unknown) => void,
): TessellatedRecorder {
  const transfers = new AbortController();
  const queue: number[] = [];
  const seen = new Set<number>();
  let running = false;
  let disposed = false;

  const processOne = async (frame: number) => {
    const data = await sink.fetchFrame(frame, transfers.signal);
    if (disposed || data === null) return;
    const png = await source.render(data);
    if (disposed) return;
    await sink.uploadFrame(frame, png, transfers.signal);
    if (!disposed) onFrameDone(frame, png);
  };

  // One frame at a time, in order, so memory stays at about one mesh.
  const drain = async () => {
    if (running) return;
    running = true;
    try {
      while (!disposed && queue.length > 0) await processOne(queue.shift()!);
    } catch (error) {
      queue.length = 0;
      if (!disposed) onError(error);
    } finally {
      running = false;
    }
  };

  return {
    frameReady(frame) {
      if (disposed || seen.has(frame)) return;
      seen.add(frame);
      queue.push(frame);
      queue.sort((a, b) => a - b);
      void drain();
    },
    dispose() {
      disposed = true;
      transfers.abort();
      queue.length = 0;
      source.dispose();
    },
  };
}
