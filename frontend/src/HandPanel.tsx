import { useEffect, useRef, useState } from "react";
import { Timeline } from "./Timeline";
import { FINGER_KO, FINGER_NAMES, effectiveCurl, type ElbowRange, type Finger, type FingerCurls, type FingerRange, type FreeRange, FREE_RANGE_LIMIT } from "./logic";
import { turnEuler, type Quat4, type Vec3 } from "./hand3d";
import type { ArmCorrection } from "./api";

/** 손 보정 패널(우측 탭). 화면 배치만 맡고, 값 저장·서버 요청은 App 이 넘겨 준 함수가 한다. */
export interface HandPanelProps {
  wristOffset: Quat4 | null;
  /** 팔꿈치 방향(도, +는 바깥)과 바꿀 수 없는 이유. */
  elbow: number;
  elbowWhy: string | null;
  onElbow: (deg: number) => void;
  elbowRanges: ElbowRange[];
  onElbowRanges: (next: ElbowRange[]) => void;
  fingerRanges: FingerRange[];
  linkedFingers: Finger[];
  fingerLock: boolean;
  onFingerLock: (next: boolean) => void;
  fingerFree: FreeRange[];
  onFingerFree: (next: FreeRange[]) => void;
  lockWhy: string | null;
  onLinkedFingers: (next: Finger[]) => void;
  /** 지금 보고 있는 원본 프레임과 선택 구간. */
  sourceFrame: number;
  clipStart: number;
  clipEnd: number;
  seekFrame: (frame: number) => void;
  /** 사용자가 지금 원하는 위치 보정(닿는 값 확인 중에는 요청한 값). */
  wantShift: Vec3 | null;
  fingerCurl: number;
  fingerCurls: FingerCurls;
  side: "Right" | "Left";
  both: boolean;
  gizmoOn: boolean;
  gizmoMode: "rotate" | "translate";
  setGizmoOn: (on: boolean) => void;
  setGizmoMode: (m: "rotate" | "translate") => void;
  /** 막힌 이유(null 이면 사용 가능). */
  rotWhy: string | null;
  posWhy: string | null;
  fingerWhy: string | null;
  canEnableArm: boolean;
  enableArm: () => void;
  staleServer: string[];
  recheckServer: () => void;
  readOnlyRaw: boolean;
  /** 원본 보기·양손·합성·옛 서버 등으로 모든 편집을 막아야 하는 이유(없으면 null). */
  readOnlyLock: string | null;
  backToCorrected: () => void;
  storeOk: boolean;
  reachNote: { asked: Vec3; applied: Vec3 } | null;
  /** 서버가 알려 준 "요청한 회전이 실제로 어떻게 나뉘어 적용되었나". 회전 보정이 없거나 팔 추적이 꺼져 있으면 null. */
  correction: ArmCorrection | null;
  /** 회전 입력의 현재 요청 크기(도): 화면의 분담 결과가 이전 요청의 것인지 가려내는 데 쓴다. */
  rotRequestedDeg: number;
  /** 지금 화면의 표본 번호. */
  frameIndex: number;
  /** 서버가 없거나 못 준 기능이 있어 미리보기가 근사인 이유들, 다시 확인. */
  approx: string[];
  previewFailure: string | null;
  retryApprox: () => void;
  /** 위치를 cm 단위로 조금씩 옮기는 버튼(평면 핸들이 얇아 잡기 어려울 때의 대안). */
  nudge: (axis: 0 | 1 | 2, cm: number) => void;
  /** 평면 이동 보조(핸들이 안 잡힐 때 손목 둘레 고리를 끌어 고른 평면에서 옮김). */
  planeAssist: "XY" | "YZ" | "XZ" | null;
  setPlaneAssist: (p: "XY" | "YZ" | "XZ" | null) => void;
  /** 카메라 구도·좌우 반전 설정으로 이동. */
  jumpToCameraSettings: () => void;
  /** 도달 확인 요청이 실패했을 때(조용히 승인하지 않고 보여 준다). */
  reachError: { next: Vec3; message: string } | null;
  retryReach: () => void;
  /** 끄는 동안 팔이 닿는 한계에 닿아 미리보기가 멈춰 있는가. */
  dragLimit: boolean;
  /** 손가락별 관절 제한 횟수(서버 경고), 손목 가동 범위·도달 범위 경고 원문. */
  fingerLimits: FingerCurls;
  wristLimit: string | null;
  reachLimit: string | null;
  /** 요청 상태: 계산이 시작된 시각(ms, 없으면 null)과 오류. */
  pendingSince: number | null;
  axesError: string | null;
  /** 서버에 닿지 않아 다시 연결하는 중인가, 그리고 지금 다시 시도. */
  offline: boolean;
  retryAxes: () => void;
  lastEdit: string | null;
  canUndo: boolean;
  canRedo: boolean;
  undo: () => void;
  redo: () => void;
  onRotate: (euler: [number, number, number]) => void;
  onShift: (next: Vec3 | null) => void;
  onFinger: (f: Finger, v: number, coalesce: boolean) => void;
  onAllFingers: (v: number, coalesce: boolean) => void;
  resetRotation: () => void;
  resetPosition: () => void;
  resetFingers: () => void;
  resetAll: () => void;
}

const sign = (v: number) => (v > 0 ? "+" : "") + v;
const clamp90 = (v: number) => Math.max(-90, Math.min(90, Math.round(v)));
/** 손가락 길이에 따라 세로 트랙 윗끝을 내리는 만큼(px): 손 모양처럼 가운데가 가장 높다. */
const TOP_OFFSET: Record<Finger, number> = { thumb: 24, index: 8, middle: 0, ring: 8, pinky: 24 };
const TRACK = 144;

/** 세로 트랙: 위가 굽힘(+), 아래가 펴기(−), 가운데가 0. 방향키 1°, Shift 5°, PageUp/Down 10°. */
function VTrack({ value, disabled, label, onChange, tint }: { value: number; disabled: boolean; label: string; onChange: (v: number, coalesce: boolean) => void; tint?: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const toValue = (clientY: number) => {
    const r = box.current!.getBoundingClientRect();
    return clamp90(90 - ((clientY - r.top) / r.height) * 180);
  };
  const y = ((90 - value) / 180) * TRACK;
  return (
    <div
      ref={box}
      className={`vtrack${tint ? " on" : ""}${disabled ? " off" : ""}`}
      role="slider"
      aria-label={label}
      aria-orientation="vertical"
      aria-valuemin={-90}
      aria-valuemax={90}
      aria-valuenow={value}
      aria-valuetext={`${sign(value)}도`}
      aria-disabled={disabled}
      tabIndex={disabled ? -1 : 0}
      style={{ height: TRACK }}
      onPointerDown={(e) => {
        if (disabled || e.button !== 0) return;
        e.currentTarget.setPointerCapture(e.pointerId);
        e.currentTarget.focus({ preventScroll: true });
        onChange(toValue(e.clientY), true);
      }}
      onDoubleClick={() => { if (!disabled) onChange(0, true); }}
      title="두 번 누르면 0"
      onPointerMove={(e) => {
        if (!disabled && e.currentTarget.hasPointerCapture(e.pointerId)) onChange(toValue(e.clientY), true);
      }}
      onKeyDown={(e) => {
        if (disabled) return;
        const step = e.shiftKey ? 5 : 1;
        const d = e.key === "ArrowUp" || e.key === "ArrowRight" ? step : e.key === "ArrowDown" || e.key === "ArrowLeft" ? -step : e.key === "PageUp" ? 10 : e.key === "PageDown" ? -10 : 0;
        if (e.key === "Home") onChange(0, false);
        else if (d) onChange(clamp90(value + d), true);
        else return;
        e.preventDefault();
      }}
    >
      <span className="vt-zero" aria-hidden />
      <span className="vt-fill" aria-hidden style={{ top: Math.min(y, TRACK / 2), height: Math.abs(y - TRACK / 2) }} />
      <span className="vt-thumb" aria-hidden style={{ top: y - 6 }} />
    </div>
  );
}

/** 부호 있는 숫자 입력칸: Enter 또는 포커스를 잃을 때 확정한다. */
function NumField({ value, onCommit, label, disabled, min, max, step = 1, width = "100%", unit, auto, onDone }: { auto?: boolean; onDone?: () => void; value: number; onCommit: (v: number) => void; label: string; disabled: boolean; min: number; max: number; step?: number; width?: string; unit?: string }) {
  const [text, setText] = useState(String(value));
  // 사용자가 실제로 글자를 고쳤을 때만 확정한다. 그러지 않으면 영상이 바뀌어 값이 0 으로 돌아오는 순간 포커스를 잃으면서
  // 아직 이전 영상의 글자가 남은 칸이 그 값을 새 영상에 확정해 버린다.
  const dirty = useRef(false);
  useEffect(() => { dirty.current = false; setText(String(value)); }, [value]);
  const commit = () => {
    if (!dirty.current) return;
    dirty.current = false;
    const v = Number(text);
    if (text.trim() === "" || !Number.isFinite(v)) { setText(String(value)); return; }
    const c = Math.max(min, Math.min(max, v));
    setText(String(c));
    if (c !== value) onCommit(c);
  };
  return (
    <span className="numfield" style={{ width }}>
      <input type="number" aria-label={label} value={text} min={min} max={max} step={step} disabled={disabled}
        onChange={(e) => { dirty.current = true; setText(e.target.value); }} autoFocus={auto} onBlur={() => { commit(); onDone?.(); }} onKeyDown={(e) => { if (e.key === "Enter") { commit(); onDone?.(); } else if (e.key === "Escape") { dirty.current = false; onDone?.(); } }} />
      {unit && <span className="unit">{unit}</span>}
    </span>
  );
}

const JOINT_KO: [keyof ArmCorrection["joints"], string][] = [["wrist", "손목"], ["forearm", "전완"], ["upperarm", "상완"], ["clavicle", "쇄골"], ["swivel", "스위블"]];
const deg = (v: number) => `${v >= 10 ? Math.round(v) : v.toFixed(1)}°`;

/** 값만 보이다가 누르면 입력칸이 되는 칸. */
function ValueField({ value, label, disabled, onCommit }: { value: number; label: string; disabled: boolean; onCommit: (v: number) => void }) {
  const [edit, setEdit] = useState(false);
  if (edit && !disabled) return <NumField value={value} label={label} disabled={false} min={-90} max={90} width="52px" onCommit={onCommit} auto onDone={() => setEdit(false)} />;
  return <button type="button" className="fvalue" disabled={disabled} aria-label={`${label} ${value}, 눌러서 직접 입력`} title="눌러서 직접 입력" onClick={() => setEdit(true)}>{sign(value)}°</button>;
}

/** 요청한 손목 회전이 얼마나 적용되었고 손목·전완·상완·쇄골·스위블이 어떻게 나눠 맡았는지(서버 요약, 평균 각도). */
function RotationShare({ c, jump, stale, frame, shifted }: { c: ArmCorrection; jump: () => void; stale: boolean; frame: number; shifted: boolean }) {
  const dirErr = c.direction_error_deg?.mean ?? null;
  const top = Math.max(30, ...JOINT_KO.map(([k]) => c.joints[k].mean));
  return (
    <details className={`hp-share${stale ? " stale" : ""}`} data-testid="rotation-share" aria-label="손목 회전이 나뉘어 적용된 결과">
      <summary className="hp-share-head">
        요청 <b>{deg(c.requested)}</b> → 적용 <b>{deg(c.applied.mean)}</b>
        <span className="muted" title="전체 표본의 평균과 범위입니다. 적용 = 손의 월드 방향이 원래보다 얼마나 돌아갔는가"> (평균, {deg(c.applied.min)}~{deg(c.applied.max)})</span>
        {c.direction_error_deg && <span className="muted" title="목표 방향과 실제 손 방향의 차이(평균)"> · 방향 오차 {deg(c.direction_error_deg.mean)}</span>}
        {stale && <span className="badge-limit" data-testid="stale-share" title="이 숫자는 직전에 확정된 요청의 결과입니다. 새 요청을 계산 중입니다.">이전 결과</span>}
      </summary>
      <div className="hp-bars" title="관절마다 보정이 없을 때와 비교한 로컬 회전량(평균). 서로 다른 축의 회전이라 더해도 요청 각도가 되지는 않습니다.">
        {JOINT_KO.map(([k, name]) => (
          <div key={k} className="hp-bar" data-joint={k}>
            <span className="bn">{name}</span>
            <span className="bt"><i style={{ width: `${Math.min(100, (c.joints[k].mean / top) * 100)}%` }} /></span>
            <span className="bv">{deg(c.joints[k].mean)}</span>
          </div>
        ))}
      </div>
      {c.displacement_mm.max >= 1 && <div className="muted hp-share-foot">손목 위치가 팔 보조로 평균 {Math.round(c.displacement_mm.mean)}mm(최대 {Math.round(c.displacement_mm.max)}mm) 움직였습니다.</div>}
      {c.kind === "wrist_rotation_limited" && (
        <div className="warn" role="status" data-testid="rotation-limited">
          ⚠ 손목이 사람 가동 범위에서 멈춘 표본이 {c.limited}개 있어 요청만큼 돌지 못했습니다. 손등이 거꾸로 보이거나 방향이 어긋나면 수동 회전보다 <b>카메라 구도·좌우 반전</b> 설정이 맞는지 먼저 확인하세요.{" "}
          <button type="button" className="mini" onClick={jump}>카메라 구도 설정으로 이동</button>
          <span className="muted"> 지금 보는 표본은 {frame}번입니다. 각도를 줄이면 덜 어긋납니다.</span>
          {shifted && dirErr != null && dirErr >= 5 && <span className="muted" data-testid="rotation-shift-hint"> 손목 위치 보정을 함께 쓰면 팔이 손목 이동으로 방향을 맞추는 여유가 줄어 방향 오차(평균 {deg(dirErr)})가 커질 수 있습니다. 위치 보정을 줄이거나 지워 보세요.</span>}
        </div>
      )}
    </details>
  );
}

export function HandPanel(p: HandPanelProps) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (p.pendingSince == null) return;
    const id = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(id);
  }, [p.pendingSince]);
  const elapsed = p.pendingSince == null ? 0 : Math.max(0, (now - p.pendingSince) / 1000);
  const slow = p.pendingSince != null && elapsed >= 3;
  const euler = turnEuler(p.wristOffset);
  const cm = (p.wantShift ?? [0, 0, 0]).map((v) => v * 100) as Vec3;
  const hasCurls = Object.keys(p.fingerCurls).length > 0;
  const anyFinger = hasCurls || !!p.fingerCurl;
  const anyCorrection = !!p.wristOffset || !!p.wantShift || anyFinger || !!p.elbow || p.elbowRanges.length > 0 || p.fingerRanges.length > 0 || p.linkedFingers.length > 0 || p.fingerLock;
  const inClip = (f: number) => Math.max(p.clipStart, Math.min(p.clipEnd, Math.round(f)));
  const setRange = (i: number, patch: Partial<ElbowRange>) => p.onElbowRanges(p.elbowRanges.map((r, n) => (n === i ? { ...r, ...patch } : r)));
  const limitedFingers = FINGER_NAMES.filter((f) => (p.fingerLimits[f] ?? 0) > 0);

  return (
    <div className="hand-panel" data-testid="hand-correction" id="hand-correction" role="group" aria-label="손 보정">
      <div className="hp-status" role="status" data-testid="correction-status" aria-live="polite">
        {p.offline ? (
          <span className="warn">서버에 다시 연결하는 중… <button type="button" className="mini" onClick={p.retryAxes}>지금 다시 연결</button></span>
        ) : p.axesError ? (
          <span className="warn">계산 실패: {p.axesError.slice(0, 60)} <button type="button" className="mini" onClick={p.retryAxes}>다시 시도</button></span>
        ) : p.dragLimit ? (
          <span className="warn" data-testid="drag-limit">팔이 닿는 한계에서 멈춤 · 점선이 요청한 목표</span>
        ) : p.pendingSince != null ? (
          <span className={slow ? "warn" : "muted"} data-testid="correction-pending">
            계산 중 · {Math.floor(elapsed)}초 경과 · 이전 결과에 미리보기를 얹어 표시{slow ? " — 서버 응답이 느립니다" : ""}
          </span>
        ) : anyCorrection ? (
          <span className="good" data-testid="correction-applied">반영됨</span>
        ) : (
          <span className="muted">보정 없음 · 대상: {p.both ? "양손(보정 없음)" : p.side === "Right" ? "오른손" : "왼손"}, 선택 구간 전체</span>
        )}
      </div>
      {(p.approx.length > 0 || p.previewFailure) && (
        <div className="warn" role="status" data-testid="approx-preview">
          ⚠ 미리보기가 근사입니다: {p.previewFailure ?? `서버에 ${p.approx.join(", ")} 기능이 없습니다(예전 서버)`}. 확정 결과는 서버 응답이 오면 바뀔 수 있습니다.{" "}
          <button type="button" className="mini" onClick={p.retryApprox}>다시 확인</button>
        </div>
      )}
      {p.staleServer.length > 0 && (
        <div className="warn" role="alert" data-testid="stale-server" title={`서버가 모르는 항목: ${p.staleServer.join(", ")}`}>
          ⚠ 서버 버전 불일치 · 손 보정 잠김. 서버를 완전히 종료하고 start.cmd 를 다시 실행하세요.{" "}
          <button type="button" className="mini" onClick={p.recheckServer}>다시 확인</button>
        </div>
      )}
      {p.readOnlyRaw && (
        <div className="warn" role="status" data-testid="raw-readonly">
          보정 전 보기는 읽기 전용입니다. <button type="button" className="mini" onClick={p.backToCorrected}>보정 후에서 편집</button>
        </div>
      )}

      <div className="hp-row hp-handle" role="group" aria-label="3D 조작 핸들" aria-describedby="why-handles">
        <label title="3D 화면의 손목에 조작 핸들을 표시합니다. 돌리거나 옮긴 만큼이 추적된 모션 위에 클립 전체 보정으로 더해집니다.">
          <input type="checkbox" checked={p.gizmoOn} disabled={!!p.rotWhy} onChange={(e) => p.setGizmoOn(e.target.checked)} /> 3D 조작 핸들 표시
        </label>
        <div className="seg" role="group" aria-label="핸들 종류">
          <button type="button" aria-pressed={p.gizmoOn && p.gizmoMode === "rotate"} className={p.gizmoOn && p.gizmoMode === "rotate" ? "on" : ""} disabled={!!p.rotWhy} onClick={() => { p.setGizmoMode("rotate"); p.setGizmoOn(true); }}>회전</button>
          <button type="button" aria-pressed={p.gizmoOn && p.gizmoMode === "translate"} className={p.gizmoOn && p.gizmoMode === "translate" ? "on" : ""} disabled={!!p.posWhy} title={p.posWhy ?? "손목 위치를 옮깁니다(팔이 따라옵니다)"} onClick={() => { p.setGizmoMode("translate"); p.setGizmoOn(true); }}>이동</button>
        </div>
      </div>
      <div className="muted why" id="why-handles" data-testid="translate-why">
        {p.rotWhy ? `핸들: ${p.rotWhy}` : p.posWhy ? `이동 핸들: ${p.posWhy}` : ""}
        {!p.rotWhy && p.posWhy && p.canEnableArm && <> <button type="button" className="mini" onClick={p.enableArm}>팔 추적 켜기</button></>}
      </div>

      <fieldset className="hp-group" data-testid="finger-lock">
        <legend title="끝·가운데 마디는 굽히고 펴기만, 첫 마디는 좌우 20°까지(옆 손가락을 넘지 않음), 뒤로는 20°까지만 움직이고 비틀리지 않습니다. 엄지 뿌리는 제외합니다.">손가락 관절 잠금</legend>
        <label className="flink" title={p.lockWhy ?? "모든 손가락에 적용합니다."}>
          <input type="checkbox" role="switch" aria-label="손가락 옆·비틀림 잠금" checked={p.fingerLock} disabled={!!p.lockWhy} onChange={(e) => p.onFingerLock(e.target.checked)} />
          옆·뒤·비틀림 잠금
        </label>
        {p.lockWhy && <span className="muted why">{p.lockWhy}</span>}
        {p.fingerLock && !p.lockWhy && (
          <>
            {p.fingerFree.map((r, i) => {
              const set = (patch: Partial<FreeRange>) => p.onFingerFree(p.fingerFree.map((x, n) => (n === i ? { ...x, ...patch } : x)));
              return (
                <div className="hp-row" key={i} data-testid="free-range">
                  <div className="range-trim" title="노란 손잡이로 구간을 고릅니다">
                    <Timeline count={p.clipEnd + 1} start={r.start} end={r.end} frame={inClip(p.sourceFrame)} status={null} statusStart={p.clipStart} view={{ start: p.clipStart, end: p.clipEnd }} bounded onSeek={p.seekFrame}
                      onRange={(start, end) => set({ start, end })} />
                    <span className="muted">{r.start}–{r.end}프레임</span>
                  </div>
                  {FINGER_NAMES.map((f) => (
                    <label className="flink" key={f}>
                      <input type="checkbox" aria-label={`예외 구간 ${i + 1} ${FINGER_KO[f]}`} checked={r.fingers.includes(f)} disabled={r.fingers.length === 1 && r.fingers[0] === f}
                        onChange={(e) => set({ fingers: FINGER_NAMES.filter((x) => (x === f ? e.target.checked : r.fingers.includes(x))) })} />
                      {FINGER_KO[f]}
                    </label>
                  ))}
                  <button type="button" className="mini" title="구간 시작으로 이동" onClick={() => p.seekFrame(r.start)}>보기</button>
                  <button type="button" className="mini" aria-label={`예외 구간 ${i + 1} 삭제`} onClick={() => p.onFingerFree(p.fingerFree.filter((_, n) => n !== i))}>×</button>
                </div>
              );
            })}
            <button type="button" className="mini" data-testid="add-free-range" disabled={p.fingerFree.length >= FREE_RANGE_LIMIT} title="손가락 꼬기처럼 옆으로 움직여야 하는 구간"
              onClick={() => p.onFingerFree([...p.fingerFree, { start: inClip(p.sourceFrame - 6), end: inClip(p.sourceFrame + 6), fingers: ["index", "middle"] }])}>+ 꼬기 예외 구간 추가</button>
          </>
        )}
      </fieldset>

      <fieldset className="hp-group fingers" data-testid="finger-correction" aria-describedby="why-finger">
        <legend>손가락 구부림 <span className="muted">(°)</span></legend>
        <p className="muted hp-note" id="why-finger" title="값은 관절 한계를 적용하기 전의 요청값입니다. 한계에 걸린 손가락에는 ‘제한됨’이 표시됩니다.">
          {p.fingerWhy ?? "위 굽힘 · 아래 펴기 · 두 번 누르면 0"}
        </p>
        <div className="hp-hand" aria-label={`${p.side === "Left" ? "왼손" : "오른손"} 손가락, 엄지부터 소지 순서`}>
          {FINGER_NAMES.map((f) => {
            const own = p.fingerCurls[f] ?? 0;
            const total = effectiveCurl(p.fingerCurls, p.fingerCurl, f);
            const limited = (p.fingerLimits[f] ?? 0) > 0;
            return (
              <div key={f} className={`fcol${own || p.fingerCurl ? " on" : ""}`} data-finger={f} style={{ paddingTop: TOP_OFFSET[f] }}>
                <span className="fname">{FINGER_KO[f]}{f === "thumb" && <span className="muted" title="엄지는 손바닥을 가로질러 굽습니다(굽힘 몫 60%)"> ↙</span>}</span>
                <VTrack value={own} disabled={!!p.fingerWhy} label={`${FINGER_KO[f]} 구부림 보정(도)`} tint={!!own} onChange={(v, c) => p.onFinger(f, v, c)} />
                <ValueField value={own} label={`${FINGER_KO[f]} 구부림 값(도)`} disabled={!!p.fingerWhy} onCommit={(v) => p.onFinger(f, clamp90(v), false)} />
                <label className="flink" title={`켜면 ${FINGER_KO[f]}의 마디가 같이 굽습니다. 끄면 영상에서 추적한 대로 마디마다 따로 움직입니다.`}>
                  <input type="checkbox" role="switch" aria-label={`${FINGER_KO[f]} 관절 함께 굽히기`} checked={p.linkedFingers.includes(f)} disabled={!!p.fingerWhy}
                    onChange={(e) => p.onLinkedFingers(e.target.checked ? [...p.linkedFingers, f] : p.linkedFingers.filter((x) => x !== f))} />
                  함께
                </label>
                <span className="fsum" aria-label="전체 값을 더한 요청값">{p.fingerCurl ? `합 ${sign(total)}°` : ""}</span>
                <span className="flimit" style={{ visibility: limited ? "visible" : "hidden" }} tabIndex={limited ? 0 : -1} role="note"
                  title={limited ? `관절 가동 범위 때문에 일부 마디·표본에서 구부림 보정이 제한되었습니다(마디×출력 표본 ${p.fingerLimits[f]}회).` : ""}
                  aria-label={limited ? `${FINGER_KO[f]} 제한됨: 관절 가동 범위 때문에 마디×출력 표본 ${p.fingerLimits[f]}회에서 구부림 보정이 제한되었습니다.` : undefined}
                  data-testid={limited ? "finger-limit" : undefined}>한계</span>
              </div>
            );
          })}
        </div>
          <div className="hp-all">
            <span className="fname">전체</span>
            <input type="range" min={-90} max={90} step={1} value={p.fingerCurl} disabled={!!p.fingerWhy} aria-label="손가락 전체 구부림 보정(도)" className="all-track"
              title="다섯 손가락 모두에 같은 값을 더합니다. 손가락별 값은 그대로 두고 그 위에 더해집니다."
              onChange={(e) => p.onAllFingers(+e.target.value, true)} onDoubleClick={() => { if (!p.fingerWhy) p.onAllFingers(0, true); }} />
            <ValueField value={p.fingerCurl} label="손가락 전체 구부림 값(도)" disabled={!!p.fingerWhy} onCommit={(v) => p.onAllFingers(clamp90(v), false)} />
          </div>
        <div className="hp-foot">
          <span className="muted" data-testid="finger-summary">{anyFinger ? `${FINGER_NAMES.filter((f) => effectiveCurl(p.fingerCurls, p.fingerCurl, f) !== 0).map((f) => FINGER_KO[f]).join("·")} 보정 중` : ""}</span>
          {limitedFingers.length > 0 && <span className="muted" data-testid="finger-limit-note">{limitedFingers.map((f) => FINGER_KO[f]).join("·")} 관절 한계 도달</span>}
        </div>
      </fieldset>

      <fieldset className="hp-group" data-testid="elbow-direction" aria-describedby="why-elbow">
        <legend title="어깨-손목을 잇는 축 둘레로 팔꿈치를 돌립니다. 손목 위치와 손 방향은 그대로입니다. 위 값은 영상 전체, 아래 구간은 그 부분만 바꿉니다.">팔꿈치 방향 <span className="muted">(°, −안쪽 / +바깥)</span></legend>
        <div className="hp-row">
          <input type="range" min={-90} max={90} step={5} value={p.elbow} aria-label="팔꿈치 방향(도, 더하기가 바깥)" disabled={!!p.elbowWhy} onChange={(e) => p.onElbow(+e.target.value)} onDoubleClick={() => { if (!p.elbowWhy) p.onElbow(0); }} />
          <b>{sign(p.elbow)}°</b>
          <button type="button" className="mini fixed-h" disabled={!p.elbow || !!p.elbowWhy} onClick={() => p.onElbow(0)} title="자동 방향으로 되돌리기">초기화</button>
        </div>
        {p.elbowRanges.map((r, i) => (
          <div className="hp-row" key={i} data-testid="elbow-range">
            <div className="range-trim" title="노란 손잡이로 구간을 고릅니다">
              <Timeline count={p.clipEnd + 1} start={r.start} end={r.end} frame={inClip(p.sourceFrame)} status={null} statusStart={p.clipStart} view={{ start: p.clipStart, end: p.clipEnd }} bounded onSeek={p.seekFrame}
                onRange={(start, end) => { if (!p.elbowWhy) setRange(i, { start, end }); }} />
              <span className="muted">{r.start}–{r.end}프레임</span>
            </div>
            <input type="range" min={-90} max={90} step={5} value={r.deg} aria-label={`구간 ${i + 1} 팔꿈치 방향(도)`} disabled={!!p.elbowWhy} onChange={(e) => setRange(i, { deg: +e.target.value })} onDoubleClick={() => { if (!p.elbowWhy) setRange(i, { deg: 0 }); }} />
            <b>{sign(r.deg)}°</b>
            <button type="button" className="mini" title="구간 시작으로 이동" onClick={() => p.seekFrame(r.start)}>보기</button>
            <button type="button" className="mini" aria-label={`구간 ${i + 1} 삭제`} disabled={!!p.elbowWhy} onClick={() => p.onElbowRanges(p.elbowRanges.filter((_, n) => n !== i))}>×</button>
          </div>
        ))}
        <button type="button" className="mini" data-testid="add-elbow-range" disabled={!!p.elbowWhy || p.elbowRanges.length >= 32} title="지금 프레임부터 30프레임 구간을 만듭니다. 경계는 0.25초에 걸쳐 부드럽게 이어집니다."
          onClick={() => p.onElbowRanges([...p.elbowRanges, { start: inClip(p.sourceFrame), end: inClip(p.sourceFrame + 30), deg: p.elbow }])}>+ 지금 위치에 구간 추가</button>
        <span className="muted why" id="why-elbow" hidden={!p.elbowWhy}>{p.elbowWhy ?? ""}</span>
      </fieldset>

      <details className="hp-fine" open={!!p.wristOffset || !!p.wantShift || undefined}>
        <summary>손목 정밀 조정 (숫자 입력)</summary>
      <fieldset className="hp-group" aria-describedby="why-rot">
        <legend data-testid="wrist-offset" title="월드 축 기준 X·Y·Z 회전(도). 숫자를 입력하고 Enter를 누르면 적용됩니다.">
          손목 회전 <span className="muted">(°, 월드 축)</span>
          {!!p.wristLimit && <span className="badge-limit" title={p.wristLimit} aria-label={`제한됨: ${p.wristLimit}`} tabIndex={0} role="note" data-testid="wrist-limit">제한됨</span>}
        </legend>
        <div className="xyz">
          {(["X", "Y", "Z"] as const).map((axis, i) => (
            <label key={axis} className="axis-input"><span className="ax">{axis}</span>
              <NumField value={Math.round(euler[i] * 10) / 10} label={`손목 보정 ${axis}축 각도(도)`} disabled={!!p.rotWhy} min={-180} max={180} unit="°"
                onCommit={(v) => { const next: [number, number, number] = [...euler]; next[i] = v; p.onRotate(next); }} />
            </label>
          ))}
          <button type="button" className="mini fixed-h" disabled={!p.wristOffset || !!p.rotWhy} onClick={p.resetRotation} title="손목 회전 보정을 모두 0으로">초기화</button>
        </div>
        <span className="muted why" id="why-rot" hidden={!p.rotWhy}>{p.rotWhy ?? ""}</span>
        {p.correction && <RotationShare c={p.correction} jump={p.jumpToCameraSettings} frame={p.frameIndex} shifted={!!p.wantShift && p.wantShift.some((v) => Math.abs(v) > 1e-9)} stale={p.pendingSince != null && Math.abs(p.rotRequestedDeg - p.correction.requested) > 0.5} />}
      </fieldset>

      <fieldset className="hp-group" aria-describedby="why-pos">
        <legend data-testid="wrist-shift" title="월드 축 기준 손목 위치 이동(cm, ±100). 팔이 닿는 범위까지만 따라갑니다.">
          손목 위치 <span className="muted">(cm, 월드 축)</span>
          {!!p.reachLimit && <span className="badge-limit" title={p.reachLimit} aria-label={`제한됨: ${p.reachLimit}`} tabIndex={0} role="note" data-testid="reach-limit">제한됨</span>}
        </legend>
        <div className="xyz">
          {(["X", "Y", "Z"] as const).map((axis, i) => (
            <label key={axis} className="axis-input"><span className="ax">{axis}</span>
              <NumField value={Math.round(cm[i] * 10) / 10} label={`손목 위치 ${axis}축 이동(cm)`} disabled={!!p.posWhy} min={-100} max={100} step={0.5} unit="cm"
                onCommit={(v) => { const next: Vec3 = [cm[0] / 100, cm[1] / 100, cm[2] / 100]; next[i] = v / 100; p.onShift(next.every((x) => x === 0) ? null : next); }} />
            </label>
          ))}
          <button type="button" className="mini fixed-h" disabled={!p.wantShift || !!p.posWhy} onClick={p.resetPosition} title="손목 위치 보정을 모두 0으로">초기화</button>
        </div>
        <div className="nudge" role="group" aria-label="손목 위치 미세 이동(1cm, Shift 5cm)">
          {(["X", "Y", "Z"] as const).map((ax, i) => (
            <span key={ax} className="nudge-pair">
              <button type="button" className="mini" disabled={!!p.posWhy} aria-label={`${ax} 축 −1cm`} onClick={(e) => p.nudge(i as 0 | 1 | 2, e.shiftKey ? -5 : -1)}>{ax}−</button>
              <button type="button" className="mini" disabled={!!p.posWhy} aria-label={`${ax} 축 +1cm`} onClick={(e) => p.nudge(i as 0 | 1 | 2, e.shiftKey ? 5 : 1)}>{ax}+</button>
            </span>
          ))}
        </div>
        <div className="plane-assist" role="group" aria-label="평면에서 끌기(핸들이 잡히지 않을 때)" data-testid="plane-assist">
          <span className="muted" title="머리 시점처럼 평면 핸들이 화면과 나란해 잡히지 않을 때: 평면을 고르면 손목 둘레에 주황 고리가 생기고, 그 고리 안을 끌면 고른 평면(월드 축)에서 이동합니다.">평면 끌기</span>
          {(["XY", "YZ", "XZ"] as const).map((pl) => (
            <button key={pl} type="button" className={"mini" + (p.planeAssist === pl ? " on" : "")} aria-pressed={p.planeAssist === pl} disabled={!!p.posWhy || !(p.gizmoOn && p.gizmoMode === "translate")}
              title={`손목 둘레의 주황 고리를 끌어 ${pl} 평면에서 옮깁니다(다시 누르면 끔). 이동 핸들이 켜져 있어야 합니다.`} onClick={() => p.setPlaneAssist(p.planeAssist === pl ? null : pl)}>{pl}</button>
          ))}
        </div>
        <span className="muted why" id="why-pos" hidden={!p.posWhy}>{p.posWhy ?? ""}</span>
      </fieldset>

      </details>
        {p.reachError && (
          <div className="warn" role="alert" data-testid="reach-error">
            ⚠ 팔이 닿는지 확인하지 못했습니다({p.reachError.message.slice(0, 60)}). 이 값은 저장하지 않았습니다. <button type="button" className="mini" onClick={p.retryReach}>다시 시도</button>
          </div>
        )}
        {p.reachNote && (
          <div className="warn" role="status" data-testid="reach-note" title={`요청한 값(cm): ${p.reachNote.asked.map((v) => (v * 100).toFixed(1)).join(", ")} → 적용된 값(cm): ${p.reachNote.applied.map((v) => (v * 100).toFixed(1)).join(", ")}`}>
            ⚠ 팔이 닿는 한계라 {p.reachNote.applied.map((v, i) => (Math.abs(v - p.reachNote!.asked[i]) > 0.0005 ? `${"XYZ"[i]} ${(v * 100).toFixed(1)}cm(요청 ${(p.reachNote!.asked[i] * 100).toFixed(1)}cm)` : null)).filter(Boolean).join(", ")}에서 멈췄습니다
          </div>
        )}
      <div className="hp-foot">
        {p.storeOk
          ? <span className="muted" title="이 브라우저에 영상별로 저장되어 다시 열어도 그대로 반영됩니다">이 브라우저에 영상별로 저장</span>
          : <span className="warn" role="status" title="브라우저가 저장을 거부했습니다(저장 공간 부족·시크릿 모드 등)">⚠ 이번 세션에서만 유지됩니다. 프로젝트 저장을 권장합니다</span>}
      </div>
      <details className="more hp-dock">
        <summary>보정 기록</summary>
      <div className="hp-row hp-actions">
        <button type="button" disabled={!p.canUndo} onClick={p.undo} title="Ctrl+Z">{p.lastEdit ? `${p.lastEdit} 취소` : "실행 취소"}</button>
        <button type="button" disabled={!p.canRedo} onClick={p.redo} title="Shift+Ctrl+Z">다시 실행</button>
        <button type="button" disabled={!anyFinger || !!p.fingerWhy} onClick={p.resetFingers} title="손가락 개별·전체 값을 모두 0으로">손가락 초기화</button>
        <button type="button" disabled={!anyCorrection || !!p.readOnlyLock} title="이 영상에 저장된 손목 회전·위치·팔꿈치 방향·손가락 보정을 모두 지웁니다(실행 취소로 되돌릴 수 있습니다). 팔 추적·필터 같은 편집 설정은 그대로입니다." onClick={p.resetAll}>이 영상의 보정 모두 삭제</button>
      </div>
      </details>
    </div>
  );
}

