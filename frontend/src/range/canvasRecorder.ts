// Records a live canvas to a video file the browser can download (#1198). No React: the
// panel's hook wraps this, and the choice of container is testable on its own.

import { downloadBlob } from "../download";

const MIME_CANDIDATES = ["video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm", "video/mp4"];
const FRAMES_PER_SECOND = 30;
const BITS_PER_SECOND = 8_000_000;

// The first container this browser can encode, or null when it has no recorder at all.
export function pickVideoMime(isSupported: (mime: string) => boolean): string | null {
  return MIME_CANDIDATES.find(isSupported) ?? null;
}

export function recordingFilename(mime: string, now: Date): string {
  const stamp = now.toISOString().replace(/[:.]/g, "-").slice(0, 19);
  return `mountain-range-${stamp}.${mime.startsWith("video/mp4") ? "mp4" : "webm"}`;
}

export interface CanvasRecording {
  // Ends the recording and downloads the video once the encoder has flushed.
  stop(): Promise<void>;
}

// Throws when the browser cannot record a canvas.
export function startCanvasRecording(canvas: HTMLCanvasElement): CanvasRecording {
  if (typeof MediaRecorder === "undefined" || !canvas.captureStream) {
    throw new Error("This browser cannot record video from a canvas.");
  }
  const mime = pickVideoMime((m) => MediaRecorder.isTypeSupported(m));
  if (!mime) throw new Error("This browser has no video format it can record to.");
  const stream = canvas.captureStream(FRAMES_PER_SECOND);
  const recorder = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: BITS_PER_SECOND });
  const chunks: Blob[] = [];
  recorder.ondataavailable = (event) => {
    if (event.data.size > 0) chunks.push(event.data);
  };
  recorder.start(1000);
  return {
    stop: () =>
      new Promise<void>((resolve) => {
        recorder.onstop = () => {
          stream.getTracks().forEach((track) => track.stop());
          downloadBlob(new Blob(chunks, { type: mime }), recordingFilename(mime, new Date()));
          resolve();
        };
        recorder.stop();
      }),
  };
}
