import { ApiError } from "./api";
import type { ArmFrame, ArmResult, ExportReport, Hand, Issue, RawFrame, RigInfo, Side, VideoMeta } from "./api";

export const GAP_LIMIT_MS = 80;
export const ROLES = [
  "wrist",
  ...["thumb", "index", "middle", "ring", "pinky"].flatMap((f) => [1, 2, 3].map((n) => f + n)),
];
export const FINGER_KO: Record<string, string> = {
  thumb: "엄지",
  index: "검지",
  middle: "중지",
  ring: "약지",
  pinky: "소지",
};
const ARM_KO: Record<string, string> = { clavicle: "쇄골", deltoid: "삼각근", upperarm: "상완", forearm: "전완" };
export const ARM_ROLES = ["clavicle", "deltoid", "upperarm", "forearm"] as const;
export function armLabel(role: string): string {
  return ARM_KO[role] ?? role;
}

/** 손 가지와 팔 가지의 연결 관계를 사용자에게 보여 줄 문장. */
export function structureText(
  st: { hand_under_arm: boolean; shared_parent_name: string | null } | undefined,
  armFound: boolean,
): string {
  if (!st) return "";
  if (!armFound) return "팔·어깨 본을 찾지 못했습니다. 손 본만 사용합니다.";
  if (st.hand_under_arm) return "손이 어깨→팔 체인의 자손으로 이어져 있습니다.";
  return st.shared_parent_name
    ? `손 가지는 ${st.shared_parent_name} 아래 별도 가지입니다 (팔 체인의 자손이 아님).`
    : "손 가지는 팔 체인과 이어져 있지 않은 별도 가지입니다.";
}

export function roleLabel(role: string): string {
  if (role === "wrist") return "손목";
  const f = role.slice(0, -1);
  return `${FINGER_KO[f]} ${role.slice(-1)}마디`;
}

// ---------- 시간 · 프레임 ----------
export function frameAt(times: number[], t: number): number {
  let lo = 0;
  let hi = times.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (times[mid] <= t + 1e-9) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

/** 양 끝 프레임을 포함한 선택 길이(초). 마지막 프레임의 표시가 끝나는 시각 직전까지. */
export function clipDuration(video: Pick<VideoMeta, "times" | "duration">, start: number, end: number): number {
  const stop = end + 1 < video.times.length ? video.times[end + 1] : video.duration;
  return stop - video.times[start];
}

/** 출력 표본 수: 클립 시작부터 1/FPS 간격으로 종료 시각 직전까지. */
export function sampleCount(duration: number, fps: number): number {
  return Math.max(1, Math.ceil(duration * fps - 1e-8));
}

export function fpsText(video: Pick<VideoMeta, "fps" | "vfr">): string {
  const n = Math.abs(video.fps - Math.round(video.fps)) < 0.005 ? String(Math.round(video.fps)) : video.fps.toFixed(2);
  return video.vfr ? `${n}fps (가변 프레임률 평균)` : `${n}fps`;
}

export function fmtTime(sec: number): string {
  const s = Math.max(0, sec);
  const m = Math.floor(s / 60);
  return `${m}:${(s - m * 60).toFixed(3).padStart(6, "0")}`;
}

// ---------- 누락 분석 ----------
export type Swaps = [number, number][];
/** 좌우 라벨 교환 구간(양 끝 포함) 안의 프레임이면 소스 라벨만 반대로 읽는다. */
export function isSwapped(frame: number, swaps: Swaps = []): boolean {
  return swaps.some(([a, b]) => a <= frame && frame <= b);
}
export function handOf(frame: RawFrame | undefined, side: Side, swaps: Swaps = []): Hand | undefined {
  if (!frame) return undefined;
  const want: Side = isSwapped(frame.frame, swaps) ? (side === "Right" ? "Left" : "Right") : side;
  let best: Hand | undefined;
  for (const h of frame.hands) if (h.side === want && (!best || h.score > best.score)) best = h;
  return best;
}

/** 같은 손으로 이어 붙일 수 있는 인접 프레임 손목 최대 이동(정규화 화면 좌표). 백엔드 follow.LINK와 같다. */
export const LINK_DISTANCE = 0.2;
const wristOf = (h: Hand): number[] | null => (h.image?.[0] ? h.image[0].slice(0, 2) : null);
const wristDist = (a: number[] | null, b: number[] | null) => (a && b ? Math.hypot(a[0] - b[0], a[1] - b[1]) : 0);

/**
 * 한 손을 따라가는 보기(백엔드 follow.pick과 같은 규칙). 선택한 쪽 라벨이 있으면 그대로 두고,
 * 없는 프레임에서는 직전(없으면 직후) 추적 손목과 이어지는 손을 같은 손으로 보고 선택한 쪽 라벨로 읽는다
 * (MediaPipe 라벨은 손목이 돌거나 비거울 영상에서 뒤집힌다). 수동 교환 구간은 건드리지 않는다.
 */
export function followSingleHand(frames: RawFrame[], side: Side, swaps: Swaps = []): RawFrame[] {
  const wantOf = (f: RawFrame): Side => (isSwapped(f.frame, swaps) ? (side === "Right" ? "Left" : "Right") : side);
  const matched = frames.map((f) => handOf(f, side, swaps));
  let last: number[] | null = null;
  return frames.map((f, i) => {
    const m = matched[i];
    if (m) {
      last = wristOf(m) ?? last;
      return f;
    }
    if (!f.hands.length || isSwapped(f.frame, swaps)) return f;
    let ref = last;
    if (!ref) {
      const next = matched.findIndex((h, j) => j > i && h);
      ref = next >= 0 ? wristOf(matched[next] as Hand) : null;
    }
    let pick = f.hands.reduce((a, h) => (h.score > a.score ? h : a));
    if (ref) {
      const r = ref;
      pick = f.hands.reduce((a, h) => (wristDist(wristOf(h), r) < wristDist(wristOf(a), r) ? h : a));
      if (wristDist(wristOf(pick), r) > LINK_DISTANCE) return f;
    }
    last = wristOf(pick) ?? last;
    return { ...f, hands: [{ ...pick, side: wantOf(f) }] };
  });
}

/** 선택 구간에서 검출된 손의 라벨 수와, 선택한 쪽이 전혀 없을 때 대신 쓸 쪽. */
export function detectedSides(frames: RawFrame[], side: Side): { counts: Record<Side, number>; suggest: Side | null } {
  const counts: Record<Side, number> = { Left: 0, Right: 0 };
  for (const f of frames) for (const h of f.hands) counts[h.side] += 1;
  const other: Side = side === "Right" ? "Left" : "Right";
  return { counts, suggest: counts[side] === 0 && counts[other] > 0 ? other : null };
}

export type GapKind = "interp" | "long" | "edge";
export interface GapRun {
  first: number; // 선택 내 인덱스
  last: number;
  firstFrame: number;
  lastFrame: number;
  ms: number;
  kind: GapKind;
  /** 80ms를 넘지만 사용자가 늘린 한도 안이라 보간됨(신뢰 낮음) */
  extended?: boolean;
}

/**
 * 연속 미검출 구간. 양쪽에 유효한 관측이 있고 80ms 이하이면 보간 대상(interp),
 * 더 길면 long("80ms 초과"), 선택 구간 처음/끝에 걸리면 edge(경계 누락).
 * 길이는 백엔드와 같게 첫 누락 프레임 시각부터 다음 유효 관측 시각까지로 계산한다.
 */
export function analyzeGaps(frames: RawFrame[], side: Side, swaps: Swaps = [], limitMs = GAP_LIMIT_MS): GapRun[] {
  const limit = Math.max(limitMs, GAP_LIMIT_MS);
  const out: GapRun[] = [];
  let i = 0;
  while (i < frames.length) {
    if (handOf(frames[i], side, swaps)) {
      i++;
      continue;
    }
    const first = i;
    while (i < frames.length && !handOf(frames[i], side, swaps)) i++;
    const last = i - 1;
    const edge = first === 0 || i >= frames.length;
    const endTime = edge ? frames[last].time + frames[last].duration : frames[i].time;
    const ms = (endTime - frames[first].time) * 1000;
    out.push({
      first,
      last,
      firstFrame: frames[first].frame,
      lastFrame: frames[last].frame,
      ms,
      kind: edge ? "edge" : ms <= limit + 1e-6 ? "interp" : "long",
      ...(!edge && ms > GAP_LIMIT_MS + 1e-6 && ms <= limit + 1e-6 ? { extended: true } : {}),
    });
  }
  return out;
}

export function gapText(g: GapRun): string {
  const range = g.firstFrame === g.lastFrame ? `프레임 ${g.firstFrame}` : `프레임 ${g.firstFrame}~${g.lastFrame}`;
  const ms = Math.round(g.ms);
  if (g.kind === "interp") return `${range} · ${ms}ms · ${g.extended ? "길이 연장 보간 (신뢰 낮음)" : "보간 대상"}`;
  if (g.kind === "long") return `${range} · ${ms}ms · 80ms 초과 (자동 보간 안 함)`;
  return `${range} · ${ms}ms · 경계 누락 (한쪽에 관측 없음, 보간 불가)`;
}

export interface TrackStats {
  detectedRatio: number;
  longestMissingMs: number;
  interp: number;
  long: number;
  edge: number;
  firstMissing: boolean;
  unresolved: boolean;
}
export function trackStats(frames: RawFrame[], side: Side, swaps: Swaps = [], limitMs = GAP_LIMIT_MS): TrackStats {
  const gaps = analyzeGaps(frames, side, swaps, limitMs);
  const missing = gaps.reduce((a, g) => a + (g.last - g.first + 1), 0);
  return {
    detectedRatio: frames.length ? (frames.length - missing) / frames.length : 0,
    longestMissingMs: gaps.reduce((a, g) => Math.max(a, g.ms), 0),
    interp: gaps.filter((g) => g.kind === "interp").length,
    long: gaps.filter((g) => g.kind === "long").length,
    edge: gaps.filter((g) => g.kind === "edge").length,
    firstMissing: gaps.some((g) => g.first === 0),
    unresolved: gaps.some((g) => g.kind !== "interp"),
  };
}

/** 프레임별 상태: 0 검출, 1 보간 대상, 2 80ms 초과, 3 경계 누락 */
export function frameStatus(frames: RawFrame[], side: Side, swaps: Swaps = [], limitMs = GAP_LIMIT_MS): Uint8Array {
  const s = new Uint8Array(frames.length);
  for (const g of analyzeGaps(frames, side, swaps, limitMs))
    s.fill(g.kind === "interp" ? 1 : g.kind === "long" ? 2 : 3, g.first, g.last + 1);
  return s;
}

// ---------- 오류 문구 ----------
export interface VideoErrorInfo {
  codec: string;
  position: string;
  reason: string;
  guide: string;
}
export const CONVERT_GUIDE =
  "원본 파일은 그대로 유지됩니다. H.264 MP4로 변환한 사본을 사용하세요. 예: ffmpeg -i 원본.mov -c:v libx264 -pix_fmt yuv420p -c:a aac 변환본.mp4 (가변 프레임률이면 -vsync passthrough 대신 원본 타임스탬프를 유지하는 변환기를 사용).";

export function explainVideoError(detail: string): VideoErrorInfo {
  const m = /^(\S+) frame (\d+): (.*?)(?:\. Try H\.264 MP4\.?)?$/s.exec(detail.trim());
  if (m)
    return {
      codec: m[1],
      position: `프레임 ${m[2]}번 디코딩 중`,
      reason: translateVideoReason(m[3]),
      guide: CONVERT_GUIDE,
    };
  return { codec: "알 수 없음", position: "위치 정보 없음", reason: translateVideoReason(detail), guide: CONVERT_GUIDE };
}
function translateVideoReason(r: string): string {
  if (/No video stream/i.test(r)) return "영상 스트림이 없습니다.";
  if (/Missing timestamp/i.test(r)) return "프레임 표시 시각이 없습니다.";
  if (/Invalid timestamps/i.test(r)) return "표시 시각이 단조 증가하지 않습니다.";
  if (/Empty video/i.test(r)) return "디코딩된 프레임이 없습니다.";
  if (/Expected/i.test(r)) return "MP4 또는 MOV 파일만 지원합니다.";
  return r;
}

export function translateMapError(msg: string): string {
  switch (msg) {
    case "Missing or invalid bone":
      return "연결된 본이 없거나 올바르지 않습니다. 본을 직접 선택하거나 이 행을 제외하세요.";
    case "Duplicate target":
      return "중복 본: 같은 본이 다른 행에도 연결되어 있습니다. 이 행의 본을 교체하거나 제외하세요.";
    case "Wrong side":
      return "다른 손(좌우)의 본이 연결되어 있습니다. 이 행의 본을 교체하세요.";
    case "Wrong wrist":
      return "손목 루트가 일치하지 않습니다. 손목 행과 같은 계층의 본으로 교체하세요.";
    case "Reversed or unrelated parent":
      return "부모 순서가 뒤바뀌었거나 관련 없는 본입니다. 이 행의 본을 교체하세요.";
    default:
      return msg;
  }
}

/** 오류 중 실제로 출력에 영향을 주는 것: 연결된 행, 적용 대상 행, 손목. */
export function relevantErrors(
  errors: Record<string, string>,
  mapping: Record<string, number>,
  selected: string[],
  excluded: string[],
): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [role, msg] of Object.entries(errors)) {
    if (excluded.includes(role)) continue;
    if (role in mapping || selected.includes(role) || role === "wrist") out[role] = msg;
  }
  return out;
}

export type RigDiagnosis = "no-bones" | "no-candidates" | "ok";
export function diagnoseRig(rig: Pick<RigInfo, "nodes" | "mapping">): RigDiagnosis {
  if (rig.nodes.length < 2) return "no-bones";
  if (Object.keys(rig.mapping).length === 0) return "no-candidates";
  return "ok";
}

export function applyExclusions(mapping: Record<string, number>, excluded: string[]): Record<string, number> {
  return Object.fromEntries(Object.entries(mapping).filter(([r]) => !excluded.includes(r)));
}

export function safeProjectId(name: string): string | null {
  return /^[a-zA-Z0-9_-]{1,64}$/.test(name) ? name : null;
}

/** 합성 삽입 구간이 기존 애니메이션 안에 들어가는지. */
export function compositeFits(insert: number, clipDur: number, animDur: number): boolean {
  return insert >= 0 && insert + clipDur <= animDur + 1e-6;
}
export function normalizeSwaps(swaps: Swaps): Swaps {
  return swaps.filter(([a, b]) => Number.isInteger(a) && Number.isInteger(b) && a >= 0 && a <= b);
}

/** 시작/끝 숫자 입력 → 범위. 반대쪽 끝을 밀어내므로 입력 순서와 무관하게 의도한 범위가 된다. */
export function setRangeEdge(
  edge: "start" | "end",
  value: number,
  range: { start: number; end: number },
  lastFrame: number,
): { start: number; end: number } {
  const v = Math.max(0, Math.min(Number.isFinite(value) ? Math.round(value) : 0, lastFrame));
  return edge === "start"
    ? { start: v, end: Math.max(range.end, v) }
    : { start: Math.min(range.start, v), end: v };
}

/**
 * 편집 중이던 임시 문자열을 확정(blur/Enter). 비어 있거나 숫자가 아니면 이전 범위를 그대로 둔다(복구).
 * 확정 시점에만 setRangeEdge로 범위를 보정한다.
 */
export function commitRangeText(
  edge: "start" | "end",
  text: string,
  range: { start: number; end: number },
  lastFrame: number,
): { start: number; end: number } {
  const t = text.trim();
  if (t === "" || !Number.isFinite(Number(t))) return range;
  return setRangeEdge(edge, Number(t), range, lastFrame);
}

// ---------- 팔 추적 · 출력 보고 · 오류 대비 ----------
export const ARM_ESTIMATE_NOTE =
  "손목의 절대 위치는 영상 속 위치와 손 크기로 추정한 값입니다(깊이는 손 크기 비율). 평활화하고 모델의 팔 길이 안으로 제한하지만 정확하지 않습니다. 첫 프레임 위치를 기준으로 상대 이동만 반영합니다.";

/** 프레임 index 의 팔 자세. 누락(null)이면 직전 값을 쓴다. */
export function armFrameAt(arm: ArmResult | undefined, index: number): ArmFrame | null {
  if (!arm) return null;
  for (let i = Math.min(index, arm.frames.length - 1); i >= 0; i--) if (arm.frames[i]) return arm.frames[i];
  return null;
}

/** 출력 후 서버 보고를 사용자 문장으로. */
export function reportLines(r: ExportReport | null): string[] {
  if (!r) return [];
  const out: string[] = [];
  const g = r.gaps;
  if (g.missing > 0) {
    const where = g.ranges.map(([a, b]) => (a === b ? `${a}` : `${a}~${b}`)).join(", ");
    out.push(
      `손이 없던 ${g.missing}프레임(프레임 ${where})을 ${g.mode === "rest" ? "기준 자세로 채웠습니다" : "직전 자세 유지로 채웠습니다"}${g.auto ? " (자동 처리)" : ""}.`,
    );
  }
  if (g.interpolated > 0) out.push(`80ms 이하 누락 ${g.interpolated}개 표본을 보간했습니다.`);
  if (r.arm) {
    out.push("팔 위치는 영상에서 추정한 값입니다.");
    if (r.arm.limited_frames > 0) out.push(`팔 도달 범위·관절 한계로 ${r.arm.limited_frames}개 프레임의 손목 위치를 제한했습니다.`);
  }
  out.push(`검사 통과: 채널 ${r.checked.channels}개 · 키프레임 ${r.checked.keyframes}개 · ${r.checked.duration.toFixed(3)}초 (NaN·쿼터니언·시각 순서 확인).`);
  return out;
}

export type FallbackAction = "numeric" | "standard" | "exclude";
/** 문제가 제안하는 자동 대체 경로 중 화면에서 버튼으로 줄 수 있는 것. */
export function fallbackActions(issue: Pick<Issue, "fallback">): FallbackAction[] {
  switch (issue.fallback) {
    case "numeric":
      return ["numeric", "standard"];
    case "standard":
      return ["standard", "numeric"];
    case "exclude":
      return ["exclude"];
    default:
      return [];
  }
}

/** 중복 본으로 지목된 노드에 매핑된 역할들(자동 제외 제안용). */
export function rolesOnNodes(mapping: Record<string, number>, nodes: number[]): string[] {
  return Object.entries(mapping)
    .filter(([, id]) => nodes.includes(id))
    .map(([role]) => role);
}

/** 어떤 오류든 화면에 보일 한국어 문장으로. 스택트레이스·영문 내부 메시지를 노출하지 않는다. */
export function describeError(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  if (e instanceof Error && e.message) return e.message;
  return "알 수 없는 오류가 발생했습니다. 다시 시도하세요.";
}
