import { useEffect, useRef, useState } from "react";
import * as api from "./api";
import { easeName, isHold, keyAt, poseLabel, type KeyChange, type KeyMotion } from "./keyposes";
import { FINGER_KO, FINGER_NAMES } from "./logic";
import "./keyPanel.css";

interface Props {
  clip: () => api.Clip | null;
  /** 지금 설정을 나타내는 문자열: 바뀌면 추출한 핵심 자세는 옛것이 된다. */
  clipKey: string;
  visible: boolean;
  /** 쓸 수 없는 이유. null 이면 쓸 수 있다. */
  why: string | null;
  motion: KeyMotion | null;
  stale: boolean;
  onMotion: (next: KeyMotion | null, clipKey: string) => void;
  applied: boolean;
  onApplied: (on: boolean) => void;
  /** 구간 시작부터의 시각(초) */
  now: number;
  seek: (seconds: number) => void;
}
const EASES: [string, string][] = [
  ["filmed", "촬영된 속도 (손가락별)"], ["soft", "부드럽게"], ["accelerate", "점점 빠르게"], ["arrive", "빠르게 도착해 감속"],
  ["snap", "튕기듯 순간적으로"], ["linear", "일정한 속도"], ["hold", "자세 유지"],
];
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** 끄는 동안은 화면 값만 바꾸고 놓을 때 한 번 보낸다. */
function Slider({ label, value, min = 0, max, step = 1, unit, disabled, onCommit }: { label: string; value: number; min?: number; max: number; step?: number; unit: string; disabled: boolean; onCommit: (v: number) => void }) {
  const [draft, setDraft] = useState<number | null>(null);
  const commit = () => { if (draft != null && draft !== value) onCommit(draft); setDraft(null); };
  const shown = draft ?? value;
  return (
    <label className="key-slider">
      <span>{label}</span>
      <input type="range" min={min} max={max} step={step} value={Math.max(min, Math.min(max, shown))} disabled={disabled}
        onChange={(e) => setDraft(+e.target.value)} onPointerUp={commit} onKeyUp={commit} onBlur={commit} />
      <span className="mono">{shown}{unit}</span>
    </label>
  );
}

export default function KeyPanel(p: Props) {
  const { motion } = p;
  const [busy, setBusy] = useState<"" | "extract" | "edit" | "export">("");
  const [error, setError] = useState("");
  const [tolerance, setTolerance] = useState(12);
  const [picked, setPicked] = useState(0);
  const [past, setPast] = useState<unknown[]>([]);
  const [files, setFiles] = useState<api.KeyExport | null>(null);
  const looked = useRef("");
  const latest = useRef(p.clipKey);
  latest.current = p.clipKey;

  const keys = motion?.keys.fingers ?? [];
  const chosen = keys[Math.min(picked, keys.length - 1)];
  const addAt = motion ? Math.round(p.now * motion.fps) : 0;
  // 영상 프레임은 키 시각보다 한 표본까지 이를 수 있다.
  const current = motion ? keyAt(keys, addAt + 1) : -1;
  const locked = !!busy || !!p.why || p.stale;

  // 같은 설정으로 전에 편집하던 핵심 자세가 있으면 이어서 연다.
  useEffect(() => {
    if (!p.visible || p.why || !p.clipKey || (motion && !p.stale) || looked.current === p.clipKey) return;
    const clip = p.clip();
    if (!clip) return;
    const key = (looked.current = p.clipKey);
    void api.findKeys(clip).then((found) => { if (found && latest.current === key) { p.onMotion(found, key); setPast([]); setFiles(null); } }).catch(() => undefined);
  });

  const run = async (kind: "extract" | "edit" | "export", work: () => Promise<void>) => {
    setBusy(kind); setError("");
    try { await work(); } catch (e) { setError(message(e)); } finally { setBusy(""); }
  };
  const extract = () => {
    const clip = p.clip();
    if (!clip) return;
    if (motion && !p.stale && past.length && !window.confirm("지금까지 고친 핵심 자세를 버리고 다시 추출할까요?")) return;
    const key = p.clipKey;
    void run("extract", async () => {
      const made = await api.extractKeys(clip, tolerance);
      p.onMotion(made, key); p.onApplied(true);
      setPast([]); setPicked(0); setFiles(null);
    });
  };
  const change = (changes: KeyChange[], pick?: number) => {
    if (!motion) return;
    const key = p.clipKey;
    void run("edit", async () => {
      const next = await api.editKeys(motion.name, { changes });
      setPast((all) => [...all.slice(-29), motion.state]);
      p.onMotion(next, key);
      setFiles(null);
      if (pick != null) setPicked(Math.max(0, Math.min(next.keys.fingers.length - 1, pick)));
    });
  };
  const undo = () => {
    if (!motion || !past.length) return;
    const key = p.clipKey;
    void run("edit", async () => {
      p.onMotion(await api.editKeys(motion.name, { restore: past[past.length - 1] }), key);
      setPast((all) => all.slice(0, -1)); setFiles(null);
    });
  };
  const pick = (k: number) => { setPicked(k); p.seek(keys[k].seconds); };
  const move = (by: number) => { if (motion) change([{ op: "move", key: chosen.key, seconds: (chosen.sample + by) / motion.fps }]); };
  const inner = !!chosen && chosen.key > 0 && chosen.key < keys.length - 1;
  const shape = chosen ? easeName(chosen.to_next) : "";

  return (
    <section data-testid="key-panel">
      <h3>핵심 자세</h3>
      <p className="muted">손이 멈추거나 꺾이는 자세만 남기고, 지나가는 중간 자세는 버립니다. 그 사이는 촬영된 가속도와 관성·탄성으로 다시 잇고, 촬영된 잔움직임을 얹어 사람 손처럼 흐르게 합니다.</p>
      {p.why && <p className="warn">{p.why}</p>}
      <div className="row">
        <button className={motion && !p.stale ? "" : "primary"} data-testid="keys-extract" onClick={extract} disabled={!!busy || !!p.why}>
          {busy === "extract" ? "추출하는 중…" : motion ? "다시 추출" : "핵심 자세 추출"}
        </button>
        <label title="중간 동작을 얼마나 남길지 정합니다">추출 정도{" "}
          <select value={tolerance} onChange={(e) => setTolerance(+e.target.value)} disabled={!!busy} data-testid="keys-detail">
            <option value={7}>자세히 (키 많음)</option><option value={12}>보통</option><option value={18}>간단히 (키 적음)</option>
          </select>
        </label>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {motion && p.stale && <p className="warn" data-testid="keys-stale">영상 구간이나 보정 설정이 바뀌어 화면에 적용하지 않습니다. 다시 추출하세요.</p>}
      {motion && (
        <>
          <div className="row">
            <label className="key-check"><input type="checkbox" checked={p.applied} disabled={p.stale} onChange={(e) => p.onApplied(e.target.checked)} data-testid="keys-apply" /> 3D 화면에 적용</label>
            <span className="spacer" />
            <button className="mini" onClick={undo} disabled={locked || !past.length}>되돌리기</button>
          </div>
          <Slider label="손가락 탄성" value={Math.round(motion.elastic * 100)} max={200} step={5} unit="%" disabled={locked} onCommit={(v) => change([{ op: "feel", elastic: v / 100 }])} />
          <Slider label="손목 스냅" value={Math.round(motion.snap * 100)} max={200} step={5} unit="%" disabled={locked} onCommit={(v) => change([{ op: "feel", snap: v / 100 }])} />
          <Slider label="사람 흐름" value={Math.round(motion.flow * 100)} max={200} step={5} unit="%" disabled={locked} onCommit={(v) => change([{ op: "feel", flow: v / 100 }])} />
          <Slider label="근육 텐션" value={Math.round(motion.tension * 100)} max={200} step={5} unit="%" disabled={locked} onCommit={(v) => change([{ op: "feel", tension: v / 100 }])} />
          {motion.snaps.length > 0 && (
            <div className="row" data-testid="key-snaps"><span className="muted">찾은 손목 스냅</span>
              {motion.snaps.map((x) => <button key={x.frame} className="mini" onClick={() => p.seek(x.frame / motion.fps)} title={`${x.degrees}° 회전 · 원본 속도의 ${Math.round(x.speed_kept * 100)}%`}>{(x.frame / motion.fps).toFixed(2)}초</button>)}
            </div>
          )}
          <ol className="key-list" data-testid="key-list" aria-label="핵심 자세 목록">
            {keys.map((k) => (
              <li key={k.key}>
                <button type="button" aria-pressed={k.key === chosen?.key} className={k.key === current ? "now" : ""} onClick={() => pick(k.key)}>
                  <span className="mono">{k.key + 1}</span>
                  <span className="mono">{k.seconds.toFixed(2)}초</span>
                  <span className="what">{poseLabel(k.label)}</span>
                  {isHold(k) && <span className="hold">유지</span>}
                </button>
              </li>
            ))}
          </ol>
          {chosen && (
            <div className="key-edit" data-testid="key-edit">
              <strong>{chosen.key + 1}번 자세 · {chosen.seconds.toFixed(2)}초</strong>
              {FINGER_NAMES.map((f) => (
                <Slider key={f} label={FINGER_KO[f]} value={chosen.closed_percent?.[f] ?? 0} max={120} unit="%" disabled={locked}
                  onCommit={(v) => change([{ op: "bend", key: chosen.key, finger: f, percent: v }])} />
              ))}
              <p className="muted">0% 폄 · 100% 접음. ‘유지’로 이어진 자세는 함께 바뀝니다.</p>
              {chosen.key < keys.length - 1 && (
                <label>다음 자세까지{" "}
                  <select value={shape} disabled={locked} data-testid="key-ease" onChange={(e) => change([{ op: "ease", key: chosen.key, curve: e.target.value }])}>
                    {shape === "custom" && <option value="custom" disabled>직접 고른 커브</option>}
                    {EASES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
                  </select>
                </label>
              )}
              <div className="row">
                <button className="mini" onClick={() => move(-1)} disabled={locked || !inner} title="한 프레임 앞으로">◀ 시점</button>
                <button className="mini" onClick={() => move(1)} disabled={locked || !inner} title="한 프레임 뒤로">시점 ▶</button>
                <button className="mini" onClick={() => change([{ op: "delete", key: chosen.key }], chosen.key - 1)} disabled={locked || !inner} data-testid="key-delete">이 자세 삭제</button>
                <button className="mini" onClick={() => change([{ op: "add", seconds: p.now }], keyAt(keys, addAt) + 1)} disabled={locked || addAt <= 0 || addAt >= motion.count || keys.some((k) => k.sample === addAt)}>현재 시점에 추가</button>
              </div>
            </div>
          )}
          {motion.problems.length > 0 && (
            <details><summary>확인할 점 {motion.problems.length}개</summary>
              <ul className="muted">{motion.problems.map((x) => <li key={x}>{problemText(x)}</li>)}</ul>
            </details>
          )}
          <button className="primary" data-testid="keys-export" disabled={locked} onClick={() => void run("export", async () => { setFiles(await api.exportKeys(motion.name)); })}>
            {busy === "export" ? "파일 만드는 중… (약 20초)" : "Blender·UE5 파일 만들기"}
          </button>
          <p className="muted">오른쪽 위 ‘내보내기’는 핵심 자세를 적용하지 않은 동작을 저장합니다. 핵심 자세 동작은 여기서 만드세요.</p>
          {files && (
            <div data-testid="keys-files">
              <div className="row">
                {[["motion.blend", "Blender"], ["motion_ue5.fbx", "UE5 FBX"], ["motion.glb", "GLB"], ["AI_GUIDE.md", "AI 안내서"]].filter(([f]) => files.files.includes(f)).map(([f, label]) => (
                  <a key={f} href={api.keyFile(motion.name, f)} download>{label}</a>
                ))}
              </div>
              <p className="muted">저장 위치: <span className="path">{files.folder}</span></p>
            </div>
          )}
        </>
      )}
    </section>
  );
}

/** 서버의 검사 문장(영어)을 화면용으로. 모르는 문장은 그대로 보여 준다. */
function problemText(x: string): string {
  const overlap = /^key (\d+)\.\.(\d+): fingers overlap up to (\d+) mm at frame (\d+)/.exec(x);
  if (overlap) return `${+overlap[1] + 1}→${+overlap[2] + 1}번 사이에서 손가락이 최대 약 ${overlap[3]}mm 겹칩니다(어림값).`;
  const limit = /^key (\d+): (\w+?)(\d) bends (-?\d+) deg/.exec(x);
  return limit ? `${+limit[1] + 1}번 자세의 ${FINGER_KO[limit[2]] ?? limit[2]} ${limit[3]}마디가 가동 범위를 벗어납니다(${limit[4]}°).` : x;
}
