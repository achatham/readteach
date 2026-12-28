import { domToCanvas } from "modern-screenshot";

const MAX_SNAPSHOT_DIM = 1024;
const WEBP_QUALITY = 0.85;

function canvasToBlob(
  canvas: HTMLCanvasElement,
  mimeType: string,
  quality: number
): Promise<Blob | null> {
  return new Promise((resolve) => {
    try {
      canvas.toBlob((blob) => resolve(blob), mimeType, quality);
    } catch {
      resolve(null);
    }
  });
}

function resizeCanvasIfNeeded(source: HTMLCanvasElement): HTMLCanvasElement {
  const { width, height } = source;
  if (width <= 0 || height <= 0) return source;
  if (width <= MAX_SNAPSHOT_DIM && height <= MAX_SNAPSHOT_DIM) return source;

  const scale = Math.min(MAX_SNAPSHOT_DIM / width, MAX_SNAPSHOT_DIM / height);
  const target = document.createElement("canvas");
  target.width = Math.max(1, Math.round(width * scale));
  target.height = Math.max(1, Math.round(height * scale));
  const ctx = target.getContext("2d");
  if (!ctx) return source;
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(source, 0, 0, target.width, target.height);
  return target;
}

export interface CapturedScreenBlob {
  blob: Blob;
  filename: string;
}

/**
 * Capture a DOM element as a compact lossy WebP (with JPEG/PNG fallback for
 * browsers lacking canvas WebP encoding; the backend normalizes all uploads
 * to lossy high-quality WebP). Never throws.
 */
export async function captureElementAsWebpBlob(
  element: HTMLElement | null
): Promise<CapturedScreenBlob | null> {
  if (!element || typeof document === "undefined" || document.hidden) {
    return null;
  }
  const rect = element.getBoundingClientRect();
  if (rect.width < 32 || rect.height < 32) {
    return null;
  }

  try {
    const rawCanvas = await domToCanvas(element, {
      scale: 1,
      timeout: 2500,
      fetch: {
        bypassingCache: false,
      },
      filter: (node) => {
        if (node instanceof HTMLElement && node.dataset.snapshotIgnore === "true") {
          return false;
        }
        return true;
      },
    });
    if (!rawCanvas || rawCanvas.width < 16 || rawCanvas.height < 16) {
      return null;
    }

    const canvas = resizeCanvasIfNeeded(rawCanvas);

    // Prefer lossy WebP directly on Chrome/Firefox/Edge/modern browsers
    const webp = await canvasToBlob(canvas, "image/webp", WEBP_QUALITY);
    if (webp && webp.size >= 100 && webp.type === "image/webp") {
      return { blob: webp, filename: "screen.webp" };
    }

    // Safari fallback: compact JPEG (re-encoded to lossy WebP on backend)
    const jpeg = await canvasToBlob(canvas, "image/jpeg", WEBP_QUALITY);
    if (jpeg && jpeg.size >= 100) {
      return { blob: jpeg, filename: "screen.jpg" };
    }

    if (webp && webp.size >= 100) {
      return { blob: webp, filename: "screen.png" };
    }
    return null;
  } catch {
    return null;
  }
}
