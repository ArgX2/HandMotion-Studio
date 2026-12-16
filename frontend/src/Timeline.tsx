import { useEffect, useRef } from "react";

interface Props {
  count: number;
  start: number;
  end: number;
  frame: number;
  /** 추적된 구간 안 프레임별 상태 (0 검출, 1 보간, 2 길게 보간, 3 경계 누락 유지, 4 한도 초과, 5 데이터 없음) */
  status: Uint8Array | null;
  statusStart: number;
  view: { start: number; end: number } | null;
  /** 키보드 조작도 view 밖으로 나가지 않는다 */
  bounded?: boolean;
  onSeek: (frame: number) => void;
  onRange: (start: number, end: number) => void;
}
const COLORS = ["#2fb59b", "#e0b43c", "#e8873a", "#9b8fd6", "#d9534f", "#7a838c"];

export function Timeline({ count, start, end, frame, status, statusStart, view, bounded, onSeek, onRange }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const drag = useRef<"start" | "end" | "head" | null>(null);
  const from = view?.start ?? 0;
  const to = view?.end ?? count - 1;
  const span = to - from + 1;

  useEffect(() => {
    const c = canvas.current!;
    const draw = () => {
      const w = (c.width = Math.max(1, c.clientWidth));
      const h = (c.height = c.clientHeight || 28);
      const g = c.getContext("2d")!;
      g.fillStyle = "#e6ecef";
      g.fillRect(0, 0, w, h);
      if (!status) return;
      for (let x = 0; x < w; x++) {
        const f = from + Math.floor((x / w) * span) - statusStart;
        if (f >= 0 && f < status.length) {
          g.fillStyle = COLORS[status[f]];
          g.fillRect(x, 0, 1, h);
        }
      }
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(c);
    return () => observer.disconnect();
  }, [status, statusStart, from, span]);

  const frameFromX = (clientX: number) => {
    const r = box.current!.getBoundingClientRect();
    return Math.max(from, Math.min(to, from + Math.floor(((clientX - r.left) / Math.max(1, r.width)) * span)));
  };
  const down = (e: React.PointerEvent, target: "start" | "end" | "head") => {
    if (e.button !== 0) return;
    e.stopPropagation();
    drag.current = target;
    box.current!.setPointerCapture(e.pointerId);
    if (target === "head") onSeek(frameFromX(e.clientX));
  };
  const move = (e: React.PointerEvent) => {
    if (!drag.current) return;
    const f = frameFromX(e.clientX);
    if (drag.current === "start") onRange(Math.min(f, end), end);
    else if (drag.current === "end") onRange(start, Math.max(f, start));
    else onSeek(f);
  };

  const pct = (f: number) => `${Math.max(0, Math.min(1, (f - from) / span)) * 100}%`;
  const arrow = (e: React.KeyboardEvent, target: "start" | "end" | "head") => {
    const value = target === "start" ? start : target === "end" ? end : frame;
    const min = target === "end" ? start : bounded ? from : 0;
    const max = target === "start" ? end : bounded ? to : count - 1;
    const amount = e.shiftKey ? 10 : 1;
    const next = e.key === "Home" ? min : e.key === "End" ? max
      : e.key === "ArrowLeft" ? value - amount : e.key === "ArrowRight" ? value + amount : null;
    if (next == null) return;
    e.stopPropagation();
    e.preventDefault();
    const f = Math.max(min, Math.min(max, next));
    if (target === "start") onRange(f, end);
    else if (target === "end") onRange(start, f);
    else onSeek(f);
  };
  const release = () => { drag.current = null; };
  return (
    <div className="timeline" ref={box} onPointerDown={(e) => down(e, "head")} onPointerMove={move} onPointerUp={release} onLostPointerCapture={release} onPointerCancel={release}>
      <canvas ref={canvas} aria-hidden="true" />
      <div className="tl-range" style={{ left: pct(start), right: `calc(100% - ${pct(end + 1)})` }} />
      {start >= from && start <= to && <div className="tl-handle start" style={{ left: pct(start) }} tabIndex={0} role="slider" aria-label="타임라인 시작 프레임" aria-valuemin={0} aria-valuemax={end} aria-valuenow={start} title="시작 프레임" onPointerDown={(e) => down(e, "start")} onKeyDown={(e) => arrow(e, "start")} />}
      {end >= from && end <= to && <div className="tl-handle end" style={{ left: pct(end + 1) }} tabIndex={0} role="slider" aria-label="타임라인 끝 프레임" aria-valuemin={start} aria-valuemax={count - 1} aria-valuenow={end} title="끝 프레임" onPointerDown={(e) => down(e, "end")} onKeyDown={(e) => arrow(e, "end")} />}
      <div className={`tl-head${frame < from || frame > to ? " outside" : ""}`} style={{ left: pct(frame + 0.5) }} tabIndex={0} role="slider" aria-label="현재 프레임" aria-valuemin={0} aria-valuemax={count - 1} aria-valuenow={frame} onPointerDown={(e) => down(e, "head")} onKeyDown={(e) => arrow(e, "head")} />
    </div>
  );
}
