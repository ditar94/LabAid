/**
 * Camera scanning for phones and tablets that have no USB scanner. Reads vial, kit and supply
 * barcodes (1D and 2D) through the device camera.
 */

import { useEffect, useRef, useState } from "react";
import { BarcodeDetector, setZXingModuleOverrides } from "barcode-detector/pure";
import { Camera, X } from "lucide-react";
import zxingReaderWasm from "zxing-wasm/reader/zxing_reader.wasm?url";

// The barcode reader's WebAssembly file is served from our own origin. By
// default the library downloads it from a public CDN, which the app's Content
// Security Policy blocks (and which would run third-party code in the app).
setZXingModuleOverrides({
  locateFile: (path: string, prefix: string) => (path.endsWith(".wasm") ? zxingReaderWasm : prefix + path),
});

type Props = {
  onDetected: (value: string) => void;
  label?: string;
  className?: string;
  disabled?: boolean;
};

const DEFAULT_FORMATS: string[] = [
  "qr_code",
  "code_128",
  "code_39",
  "code_93",
  "ean_13",
  "ean_8",
  "upc_a",
  "upc_e",
  "itf",
  "codabar",
  "data_matrix",
];

/**
 * Button that opens a full-screen camera view and hands the first barcode it reads to
 * `onDetected`, then closes and releases the camera.
 */
export default function BarcodeScannerButton({
  onDetected,
  label = "Camera Scan",
  className = "",
  disabled = false,
}: Props) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const detectorRef = useRef<BarcodeDetector | null>(null);
  const rafRef = useRef<number | null>(null);
  const onDetectedRef = useRef(onDetected);
  onDetectedRef.current = onDetected;

  const stopStream = () => {
    if (rafRef.current) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    detectorRef.current = null;
  };

  const close = () => {
    setOpen(false);
    setError(null);
    stopStream();
  };

  const scanLoop = async () => {
    if (!detectorRef.current || !videoRef.current) return;
    try {
      const barcodes = await detectorRef.current.detect(videoRef.current);
      if (barcodes && barcodes.length > 0) {
        const value = barcodes[0]?.rawValue;
        if (value) {
          onDetectedRef.current(value);
          close();
          return;
        }
      }
    } catch {
      // Ignore and keep scanning
    }
    rafRef.current = requestAnimationFrame(scanLoop);
  };

  const startScan = async () => {
    setError(null);
    if (!navigator.mediaDevices?.getUserMedia) {
      setError("Camera access isn't available.");
      return;
    }
    try {
      detectorRef.current = new BarcodeDetector({ formats: DEFAULT_FORMATS as any });
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" } },
        audio: false,
      });
      streamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        await videoRef.current.play();
      }
      scanLoop();
    } catch {
      setError("Unable to access camera. Check permissions and try again.");
    }
  };

  useEffect(() => {
    if (open) {
      startScan();
    } else {
      stopStream();
    }
    return () => stopStream();
  }, [open]);

  return (
    <>
      <button
        type="button"
        className={`btn-secondary btn-sm scan-camera-button ${className}`.trim()}
        onClick={() => setOpen(true)}
        disabled={disabled}
      >
        <Camera size={16} />
        <span className="scan-camera-label">{label}</span>
      </button>
      {open && (
        <div className="scanner-overlay" role="dialog" aria-modal="true" aria-label="Barcode scanner">
          <video ref={videoRef} className="scanner-video" playsInline />

          {/* Viewfinder frame */}
          <div className="scanner-viewfinder" aria-hidden="true">
            <div className="viewfinder-corner vf-tl" />
            <div className="viewfinder-corner vf-tr" />
            <div className="viewfinder-corner vf-bl" />
            <div className="viewfinder-corner vf-br" />
            <div className="scanner-line" />
          </div>

          {/* Status text */}
          <div className="scanner-status">
            {error ? (
              <p className="scanner-error">{error}</p>
            ) : (
              <p className="scanner-hint">Point camera at a barcode</p>
            )}
          </div>

          {/* Close button */}
          <button
            className="scanner-close"
            onClick={close}
            aria-label="Close scanner"
          >
            <X size={24} />
          </button>
        </div>
      )}
    </>
  );
}
