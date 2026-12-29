import { useEffect, useRef, useState, type ReactNode } from "react";

/** 3D 화면 위에 떠 있는 원본 영상 창: 끌어서 옮기고 네 모서리로 크기를 바꾼다(브라우저 PIP 가 아니다). 두 번 누르면 처음 자리. */
interface Box { x: number; y: number; w: number }
const KEY = "handmotion-video-window";
const MIN_W = 160;

function load(): Box | null {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? "null") as Box | null;
    return v && [v.x, v.y, v.w].every((n) => Number.isFinite(n)) ? v : null;
  } catch { return null; }
}

/** 창이 영역(W×H) 안에 다 들어오도록 크기와 위치를 제한한다. 좁거나 낮은 영역에서는 최소 폭보다 영역이 우선한다. */
export function fitBox(b: Box, aspect: number, W: number, H: number): Box {
  const max = Math.min(W, H * aspect);
  const w = Math.max(Math.min(MIN_W, max), Math.min(b.w, max));
  return { w, x: Math.max(0, Math.min(b.x, W - w)), y: Math.max(0, Math.min(b.y, H - w / aspect)) };
}

/** 모서리(nw·ne·sw·se)를 (dx, dy) 만큼 끈 결과. 반대쪽 모서리는 그 자리에 둔다. */
export function resizeBox(start: Box, edge: string, dx: number, dy: number, aspect: number, W: number, H: number): Box {
  const left = edge.includes("w"), top = edge.includes("n");
  // 끈 만큼을 창의 대각선에 투영한다: 가로로만, 세로로만 끌어도 커지고 작아진다.
  const grow = ((left ? -dx : dx) + (top ? -dy : dy) / aspect) / (1 + 1 / (aspect * aspect));
  const right = start.x + start.w, bottom = start.y + start.w / aspect;
  const limit = Math.min(left ? right : W - start.x, (top ? bottom : H - start.y) * aspect);
  const w = Math.min(Math.max(MIN_W, start.w + grow), limit);
  return fitBox({ w, x: left ? right - w : start.x, y: top ? bottom - w / aspect : start.y }, aspect, W, H);
}

export function PipPane({ aspect, corner, children }: { aspect: number; corner: string; children: ReactNode }) {
  const el = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState<Box | null>(load);
  const [area, setArea] = useState<[number, number]>([0, 0]);
  const drag = useRef<{ id: number; px: number; py: number; start: Box; edge: string } | null>(null);
  /** 마지막으로 누른 것이 모서리였거나 끌었으면, 이어지는 두 번 누르기로 처음 자리에 돌리지 않는다. */
  const gesture = useRef(false);

  useEffect(() => {
    const stage = el.current?.parentElement;
    if (!stage) return;
    const measure = () => setArea([stage.clientWidth, stage.clientHeight]);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(stage);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    try {
      if (box) localStorage.setItem(KEY, JSON.stringify(box));
      else localStorage.removeItem(KEY);
    } catch { /* 이번 세션에서만 유지 */ }
  }, [box]);

  const shown = box && area[0] ? fitBox(box, aspect, area[0], area[1]) : null;

  const down = (e: React.PointerEvent) => {
    const node = el.current!;
    if (e.button !== 0 || drag.current) return;
    e.preventDefault();
    const start = { x: node.offsetLeft, y: node.offsetTop, w: node.offsetWidth };
    const edge = (e.target as HTMLElement).dataset.edge ?? "move";
    gesture.current = edge !== "move";
    drag.current = { id: e.pointerId, px: e.clientX, py: e.clientY, start, edge };
    node.setPointerCapture(e.pointerId);
  };
  const move = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d || d.id !== e.pointerId || !area[0]) return;
    const dx = e.clientX - d.px, dy = e.clientY - d.py;
    if (!dx && !dy) return;
    if (Math.hypot(dx, dy) > 3) gesture.current = true;
    setBox(d.edge === "move"
      ? fitBox({ ...d.start, x: d.start.x + dx, y: d.start.y + dy }, aspect, area[0], area[1])
      : resizeBox(d.start, d.edge, dx, dy, aspect, area[0], area[1]));
  };
  const release = (e: React.PointerEvent) => { if (drag.current?.id === e.pointerId) drag.current = null; };

  return (
    <div ref={el} className="pane video-pane" data-corner={corner} data-testid="video-window"
      style={{ aspectRatio: String(aspect), ...(shown ? { left: shown.x, top: shown.y, width: shown.w, right: "auto", bottom: "auto" } : area[1] ? { maxWidth: Math.min(area[0] - 16, (area[1] - 16) * aspect) } : {}) }}
      title="끌어서 이동 · 모서리를 끌어 크기 조절 · 두 번 누르면 처음 자리"
      onPointerDown={down} onPointerMove={move} onPointerUp={release} onPointerCancel={release} onLostPointerCapture={release} onDoubleClick={() => { if (!gesture.current) setBox(null); }}>
      {children}
      {["nw", "ne", "sw", "se"].map((edge) => <span key={edge} className={`pip-grip ${edge}`} data-edge={edge} aria-hidden />)}
    </div>
  );
}
