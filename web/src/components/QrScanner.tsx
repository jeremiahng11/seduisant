import { useEffect, useRef, useState } from "react";
import jsQR from "jsqr";

/** Live camera QR reader. Uses the browser's built-in detector when there is one (Android Chrome) and a
 *  JavaScript decoder otherwise (iPhone Safari). Calls onCode for each code it reads (paused while `paused`). */
export function QrScanner({ onCode, paused }: { onCode: (text: string) => void; paused?: boolean }) {
  const video = useRef<HTMLVideoElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [err, setErr] = useState("");
  const cb = useRef(onCode);
  const hold = useRef(paused);
  cb.current = onCode;
  hold.current = paused;
  useEffect(() => {
    let stream: MediaStream | null = null;
    let stop = false;
    let last = "";
    let lastAt = 0;
    const BD = (window as any).BarcodeDetector;
    const det = BD ? new BD({ formats: ["qr_code"] }) : null;
    const found = (text: string) => {
      const now = Date.now();
      if (text === last && now - lastAt < 4000) return;          // don't fire twice for the same code
      last = text; lastAt = now;
      cb.current(text);
    };
    const tick = async () => {
      if (stop) return;
      const v = video.current;
      if (v && v.readyState >= 2 && !hold.current) {
        try {
          if (det) {
            const codes = await det.detect(v);
            if (codes.length) found(codes[0].rawValue);
          } else if (canvas.current) {
            const w = v.videoWidth, h = v.videoHeight;
            const scale = Math.min(1, 640 / Math.max(w, h));
            const c = canvas.current;
            c.width = Math.round(w * scale); c.height = Math.round(h * scale);
            const ctx = c.getContext("2d", { willReadFrequently: true })!;
            ctx.drawImage(v, 0, 0, c.width, c.height);
            const img = ctx.getImageData(0, 0, c.width, c.height);
            const code = jsQR(img.data, img.width, img.height, { inversionAttempts: "dontInvert" });
            if (code?.data) found(code.data);
          }
        } catch { /* keep trying */ }
      }
      setTimeout(tick, 180);
    };
    (async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
        if (stop) { stream.getTracks().forEach((t) => t.stop()); return; }
        if (video.current) { video.current.srcObject = stream; await video.current.play(); }
        tick();
      } catch (e: any) {
        setErr(e?.name === "NotAllowedError" ? "Camera access was refused. Allow the camera for this site in the browser settings and reload."
          : "No camera available on this device.");
      }
    })();
    return () => { stop = true; stream?.getTracks().forEach((t) => t.stop()); };
  }, []);
  return (
    <div style={{ position: "relative", width: "100%", maxWidth: 520, margin: "0 auto" }}>
      <video ref={video} muted playsInline style={{ width: "100%", borderRadius: 18, background: "#111", aspectRatio: "3 / 4", objectFit: "cover" }} />
      <div style={{ position: "absolute", inset: "18%", border: "3px solid rgba(255,255,255,.85)", borderRadius: 18, pointerEvents: "none" }} />
      <canvas ref={canvas} style={{ display: "none" }} />
      {err && <div className="error" style={{ marginTop: 8 }}>{err}</div>}
    </div>
  );
}
