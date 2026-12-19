import { useEffect, useRef } from "react";
export function Terrain({ account = false }: { account?: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const terrain = ref.current!;
    const draw = () => {
      const w = terrain.clientWidth,
        h = terrain.clientHeight,
        s = Math.min(devicePixelRatio, 2);
      terrain.width = w * s;
      terrain.height = h * s;
      const c = terrain.getContext("2d")!;
      c.scale(s, s);
      const glow = c.createLinearGradient(0, 0, 0, h);
      glow.addColorStop(0, "#06132600");
      glow.addColorStop(0.48, "#123f7b91");
      glow.addColorStop(1, "#0a101800");
      c.fillStyle = glow;
      c.fillRect(0, 0, w, h);
      for (let i = 0; i < 175; i++) {
        c.beginPath();
        for (let x = 0; x < w + 5; x += 4) {
          const t = x / w,
            f = i / 175;
          const y = account
            ? h *
              (0.21 +
                0.64 * f +
                0.135 * Math.sin(6.6 * t - 1.45 - 1.45 * f) +
                0.045 * Math.cos(13 * t + 2 * f) +
                0.01 * Math.sin(26 * t - 3 * f))
            : h *
              (0.19 +
                0.7 * f +
                0.13 * Math.sin(6 * t - 2 * f - 1.55) +
                0.055 * Math.cos(13 * t + f * 7) +
                0.018 * Math.sin(31 * t - 10 * f));
          c.lineTo(x, y);
        }
        c.lineWidth = 0.8;
        c.strokeStyle = "rgba(69,156,255," + 0.27 * Math.pow(1 - i / 175, 1.4) + ")";
        c.stroke();
      }
    };
    const observer = new ResizeObserver(draw);
    observer.observe(terrain);
    return () => observer.disconnect();
  }, [account]);
  return <canvas id="terrain" aria-hidden="true" ref={ref} />;
}
