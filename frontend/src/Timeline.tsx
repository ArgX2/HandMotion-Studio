import { useEffect, useRef } from "react";

interface Props {
  count: number;
  start: number;
  end: number;
  frame: number;
  /** 추적된 구간 안 프레임별 상태 (0 검출, 1 보간, 2 길게 보간, 3 경계 누락 유지, 4 한도 초과, 5 데이터 없음) */
  status: Uint8Array | null;
  statusStart: number;
  onSeek: (frame: number) => void;
  onRange: (start: number, end: number) => void;
}
const COLORS = ["#2fb59b", "#e0b43c", "#e8873a", "#9b8fd6", "#d9534f", "#7a838c"];

export function Timeline({ count, start, end, frame, status, statusStart, onSeek, onRange }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const drag = useRef<"start" | "end" | "head" | null>(null);

  useEffect(() => {
    const c = canvas.current!;
    const w = (c.width = c.clientWidth || 600);
    const h = (c.height = 22);
    const g = c.getContext("2d")!;
    g.fillStyle = "#e6ecef";
    g.fillRect(0, 0, w, h);
    if (!status) return;
    for (let x = 0; x < w; x++) {
      const f = Math.floor((x / w) * count) - statusStart;
      if (f >= 0 && f < status.length) {
        g.fillStyle = COLORS[status[f]];
        g.fillRect(x, 0, 1, h);
      }
    }
  }, [status, statusStart, count]);

  const frameFromX = (clientX: number) => {
    const r = box.current!.getBoundingClientRect();
    return Math.max(0, Math.min(count - 1, Math.floor(((clientX - r.left) / r.width) * count)));
  };
  const down = (e: React.PointerEvent) => {
    const f = frameFromX(e.clientX);
    const px = (frames: number) => (frames / count) * box.current!.clientWidth;
    const near = (a: number) => Math.abs(px(a) - px(f + 0.5)) < 8;
    drag.current = near(start) ? "start" : near(end + 1) ? "end" : "head";
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    if (drag.current === "head") onSeek(f);
  };
  const move = (e: React.PointerEvent) => {
    if (!drag.current) return;
    const f = frameFromX(e.clientX);
    if (drag.current === "start") onRange(Math.min(f, end), end);
    else if (drag.current === "end") onRange(start, Math.max(f, start));
    else onSeek(f);
  };

  const pct = (f: number) => `${(f / count) * 100}%`;
  return (
    <div className="timeline" ref={box} onPointerDown={down} onPointerMove={move} onPointerUp={() => (drag.current = null)}>
      <canvas ref={canvas} />
      <div className="tl-range" style={{ left: pct(start), width: `calc(${pct(end + 1 - start)})` }} />
      <div className="tl-handle" style={{ left: pct(start) }} title="시작 (I)" />
      <div className="tl-handle" style={{ left: pct(end + 1) }} title="끝 (O)" />
      <div className="tl-head" style={{ left: pct(frame + 0.5) }} />
    </div>
  );
}
