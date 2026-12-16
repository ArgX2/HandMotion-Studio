import { ApiError } from "./api";
import type { ArmFrame, ArmResult, ExportReport, Hand, Issue, RawFrame, RigInfo, Side, VideoMeta } from "./api";

export const GAP_LIMIT_MS = 80;
/** 앞뒤 검출이 있으면 기본으로 보간하는 최대 길이(ms). 80ms 초과분은 신뢰 낮음으로 표시한다. */
export const DEFAULT_GAP_LIMIT_MS = 2000;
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
/** 기준 손목이 이 프레임 수보다 오래됐으면 거리 제한 없이 가장 가까운 손을 쓴다(백엔드 follow.FRESH와 같다). */
export const LINK_FRESH = 6;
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
  let lastAt = -1;
  return frames.map((f, i) => {
    const m = matched[i];
    if (m) {
      last = wristOf(m) ?? last;
      lastAt = i;
      return f;
    }
    if (!f.hands.length || isSwapped(f.frame, swaps)) return f;
    let ref = last;
    let age = lastAt >= 0 ? i - lastAt : Infinity;
    if (!ref) {
      const next = matched.findIndex((h, j) => j > i && h);
      ref = next >= 0 ? wristOf(matched[next] as Hand) : null;
      age = next >= 0 ? next - i : Infinity;
    }
    let pick = f.hands.reduce((a, h) => (h.score > a.score ? h : a));
    if (ref) {
      const r = ref;
      pick = f.hands.reduce((a, h) => (wristDist(wristOf(h), r) < wristDist(wristOf(a), r) ? h : a));
      if (age <= LINK_FRESH && wristDist(wristOf(pick), r) > LINK_DISTANCE) return f;
    }
    last = wristOf(pick) ?? last;
    lastAt = i;
    return { ...f, hands: [{ ...pick, side: wantOf(f) }] };
  });
}

/**
 * 양손 보기(백엔드 follow.pick_both와 같은 규칙). 손마다 직전 손목 위치와 속도로 이어 붙여,
 * 두 손이 교차하거나 라벨이 뒤집혀도 오른손/왼손 슬롯을 유지한다. 슬롯별로 한 손 이하.
 */
export function followBoth(frames: RawFrame[], swaps: Swaps = []): { Right: (Hand | null)[]; Left: (Hand | null)[] } {
  const sides: Side[] = ["Right", "Left"];
  const last: Record<Side, number[] | null> = { Right: null, Left: null };
  const lastAt: Record<Side, number> = { Right: -1, Left: -1 };
  const vel: Record<Side, number[]> = { Right: [0, 0], Left: [0, 0] };
  const out: { Right: (Hand | null)[]; Left: (Hand | null)[] } = { Right: [], Left: [] };
  const other = (s: Side): Side => (s === "Right" ? "Left" : "Right");
  frames.forEach((f, i) => {
    const hands = [...f.hands].sort((a, b) => b.score - a.score).slice(0, 2);
    const flip = isSwapped(f.frame, swaps);
    const label = (h: Hand): Side => (flip ? other(h.side) : h.side);
    const cost = (h: Hand, s: Side): number | null => {
      const l = last[s];
      if (!l || i - lastAt[s] > LINK_FRESH) return null;
      const k = i - lastAt[s];
      return wristDist(wristOf(h), [l[0] + vel[s][0] * k, l[1] + vel[s][1] * k]);
    };
    let row: Record<Side, Hand | null> = { Right: null, Left: null };
    if (hands.length === 1) {
      const h = hands[0];
      let want = label(h);
      const cw = cost(h, want);
      const co = cost(h, other(want));
      if (co !== null && co <= LINK_DISTANCE && (cw === null || cw > LINK_DISTANCE || co < cw * 0.5)) want = other(want);
      row[want] = h;
    } else if (hands.length === 2) {
      const [a, b] = hands;
      const pairs: Record<Side, Hand> = label(a) !== label(b) ? ({ [label(a)]: a, [label(b)]: b } as Record<Side, Hand>) : ({ [label(a)]: a, [other(label(a))]: b } as Record<Side, Hand>);
      const swapped: Record<Side, Hand> = { Right: pairs.Left, Left: pairs.Right };
      const total = (p: Record<Side, Hand>) => {
        const c = sides.map((s) => cost(p[s], s));
        return c.some((x) => x === null) ? null : (c as number[]).reduce((x, y) => x + y, 0);
      };
      const keep = total(pairs);
      const flipped = total(swapped);
      row = swapped;
      if (!(keep !== null && flipped !== null && flipped < keep * 0.6)) row = pairs;
      if (label(a) === label(b) && keep !== null && flipped !== null) row = flipped < keep ? swapped : pairs;
    }
    for (const s of sides) {
      const h = row[s];
      out[s].push(h);
      if (h) {
        const w = wristOf(h);
        if (w) {
          if (last[s] && i - lastAt[s] <= LINK_FRESH) {
            const k = i - lastAt[s];
            vel[s] = [(w[0] - last[s]![0]) / k, (w[1] - last[s]![1]) / k];
          } else vel[s] = [0, 0];
          last[s] = w;
        }
        lastAt[s] = i;
      }
    }
  });
  return out;
}

/** 양손 보기: 프레임마다 [오른손, 왼손]을 각각 자기 쪽 라벨로 담은 관측. 영상 위 표시용. */
export function bothView(frames: RawFrame[], swaps: Swaps = []): RawFrame[] {
  const p = followBoth(frames, swaps);
  return frames.map((f, i) => ({
    ...f,
    hands: [p.Right[i] && { ...p.Right[i]!, side: "Right" as Side }, p.Left[i] && { ...p.Left[i]!, side: "Left" as Side }].filter(Boolean) as Hand[],
  }));
}

/** 타임라인·통계용: 두 손 중 하나라도 보이면 검출로 보는 단일 손 관측(모두 오른쪽 라벨). */
export function unionView(frames: RawFrame[]): RawFrame[] {
  return frames.map((f) => ({ ...f, hands: f.hands.length ? [{ ...f.hands[0], side: "Right" as Side }] : [] }));
}

export type HandMode = Side | "Both";
/**
 * 검출된 손에 맞춘 기본 손 모드. 두 손이 한 프레임에 함께 보이는 프레임이 5% 이상이면 양손,
 * 아니면 한 손(라벨이 많은 쪽). 한 손의 라벨이 깜박이는 영상은 한 손으로 본다.
 */
export function suggestHands(frames: RawFrame[]): { mode: HandMode; both: number; counts: Record<Side, number> } {
  const counts: Record<Side, number> = { Left: 0, Right: 0 };
  let both = 0;
  let any = 0;
  for (const f of frames) {
    if (f.hands.length) any++;
    for (const h of f.hands) counts[h.side] += 1;
    if (f.hands.length >= 2) {
      const [a, b] = f.hands;
      if (wristDist(wristOf(a), wristOf(b)) > 0.08) both++;
    }
  }
  if (any && both / any >= 0.05) return { mode: "Both", both, counts };
  return { mode: counts.Right >= counts.Left ? "Right" : "Left", both, counts };
}

/** 선택 구간에서 검출된 손의 라벨 수와, 선택한 쪽이 전혀 없을 때 대신 쓸 쪽. */
export function detectedSides(frames: RawFrame[], side: Side): { counts: Record<Side, number>; suggest: Side | null } {
  const counts: Record<Side, number> = { Left: 0, Right: 0 };
  for (const f of frames) for (const h of f.hands) counts[h.side] += 1;
  const other: Side = side === "Right" ? "Left" : "Right";
  return { counts, suggest: counts[side] === 0 && counts[other] > 0 ? other : null };
}

export type GapKind = "interp" | "long" | "edge" | "none";
export interface GapRun {
  first: number; // 선택 내 인덱스
  last: number;
  firstFrame: number;
  lastFrame: number;
  ms: number;
  /**
   * interp: 앞뒤 검출을 이어 보간 · long: 앞뒤는 있지만 보간 한도 초과(직전 포즈 유지)
   * edge: 구간 맨 앞/뒤라 가장 가까운 검출 포즈로 유지 · none: 선택 구간에 검출이 전혀 없음
   */
  kind: GapKind;
  /** 80ms를 넘지만 보간 한도 안이라 보간됨(신뢰 낮음) */
  extended?: boolean;
}

/**
 * 연속 미검출 구간 분류. 길이는 백엔드와 같게 첫 누락 프레임 시각부터 다음 유효 관측 시각까지로 계산한다.
 * 구간 맨 앞/뒤(edge)는 한쪽에 검출이 없어 보간할 수 없으므로 가장 가까운 검출 포즈를 유지한다(출력도 동일).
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
      kind: first === 0 && i >= frames.length ? "none" : edge ? "edge" : ms <= limit + 1e-6 ? "interp" : "long",
      ...(!edge && ms > GAP_LIMIT_MS + 1e-6 && ms <= limit + 1e-6 ? { extended: true } : {}),
    });
  }
  return out;
}

export function gapText(g: GapRun): string {
  const range = g.firstFrame === g.lastFrame ? `프레임 ${g.firstFrame}` : `프레임 ${g.firstFrame}~${g.lastFrame}`;
  const ms = Math.round(g.ms);
  if (g.kind === "interp") return `${range} · ${ms}ms · ${g.extended ? "길게 보간 (신뢰 낮음)" : "보간"}`;
  if (g.kind === "long") return `${range} · ${ms}ms · 보간 한도 초과 (직전 포즈 유지)`;
  if (g.kind === "none") return `${range} · 이 구간에서는 손이 한 번도 검출되지 않았습니다`;
  return `${range} · ${ms}ms · 경계 누락: 구간 맨 ${g.first === 0 ? "앞" : "뒤"}에서 손이 안 보여 가장 가까운 포즈로 유지`;
}

export interface TrackStats {
  /** 영상에서 실제로 검출된 프레임 비율 */
  detectedRatio: number;
  interpRatio: number;
  heldRatio: number;
  noneRatio: number;
  detectedFrames: number;
  interpFrames: number;
  heldFrames: number;
  noneFrames: number;
  longestMissingMs: number;
  interp: number;
  long: number;
  edge: number;
  firstMissing: boolean;
  /** 보간·유지로 채울 수 없어 사실상 데이터가 없는 구간이 있는가 */
  unresolved: boolean;
}
export function trackStats(frames: RawFrame[], side: Side, swaps: Swaps = [], limitMs = GAP_LIMIT_MS): TrackStats {
  const gaps = analyzeGaps(frames, side, swaps, limitMs);
  const n = frames.length;
  const len = (g: GapRun) => g.last - g.first + 1;
  const sum = (f: (g: GapRun) => boolean) => gaps.filter(f).reduce((a, g) => a + len(g), 0);
  const interpFrames = sum((g) => g.kind === "interp");
  const heldFrames = sum((g) => g.kind === "edge" || g.kind === "long");
  const noneFrames = sum((g) => g.kind === "none");
  const detectedFrames = n - interpFrames - heldFrames - noneFrames;
  const r = (x: number) => (n ? x / n : 0);
  return {
    detectedRatio: r(detectedFrames),
    interpRatio: r(interpFrames),
    heldRatio: r(heldFrames),
    noneRatio: r(noneFrames),
    detectedFrames,
    interpFrames,
    heldFrames,
    noneFrames,
    longestMissingMs: gaps.reduce((a, g) => Math.max(a, g.ms), 0),
    interp: gaps.filter((g) => g.kind === "interp").length,
    long: gaps.filter((g) => g.kind === "long").length,
    edge: gaps.filter((g) => g.kind === "edge").length,
    firstMissing: gaps.some((g) => g.first === 0),
    unresolved: gaps.some((g) => g.kind === "none" || g.kind === "long"),
  };
}

/** 영상에 손이 있는데도 선택한 손/연결 규칙 때문에 쓰이지 않은 프레임 수와 이유. */
export function droppedByHand(frames: RawFrame[], side: Side, swaps: Swaps = []): { count: number; reason: string } {
  const count = frames.filter((f) => f.hands.length > 0 && !handOf(f, side, swaps)).length;
  return {
    count,
    reason: count
      ? "관절선은 보이지만 선택한 손(좌우 라벨)과 이어지지 않아 쓰지 않은 프레임입니다. 한 손만 나오면 반대쪽 손 선택을 시도하세요."
      : "",
  };
}

export const STATUS_LABELS = ["검출", "보간", "길게 보간(신뢰 낮음)", "경계 누락 · 포즈 유지", "보간 한도 초과 · 직전 포즈 유지", "데이터 없음"];
/** 프레임별 상태: 0 검출, 1 보간, 2 길게 보간(신뢰 낮음), 3 경계 누락(맨 앞/뒤 유지), 4 보간 한도 초과(직전 유지), 5 데이터 없음 */
export function frameStatus(frames: RawFrame[], side: Side, swaps: Swaps = [], limitMs = GAP_LIMIT_MS): Uint8Array {
  const s = new Uint8Array(frames.length);
  for (const g of analyzeGaps(frames, side, swaps, limitMs))
    s.fill(g.kind === "interp" ? (g.extended ? 2 : 1) : g.kind === "edge" ? 3 : g.kind === "long" ? 4 : 5, g.first, g.last + 1);
  return s;
}

/** 3D 창 경고 문구. 현재 프레임 상태(0~5)별로 정확하게. */
export function poseNotice(status: number): { text: string; level: "ok" | "info" | "bad" } | null {
  switch (status) {
    case 1:
      return { text: "이 시점은 보간된 포즈입니다 (앞뒤 검출을 이어 계산)", level: "info" };
    case 2:
      return { text: "이 시점은 길게 보간된 포즈입니다 · 신뢰 낮음", level: "info" };
    case 3:
      return { text: "경계 누락 · 구간 맨 앞/뒤에서 손이 안 보여 가장 가까운 검출 포즈를 유지합니다", level: "info" };
    case 4:
      return { text: "보간 한도를 넘은 누락 · 직전 포즈를 유지합니다", level: "bad" };
    case 5:
      return { text: "이 구간에서는 손이 검출되지 않아 포즈가 없습니다", level: "bad" };
    default:
      return null;
  }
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
  if (g.interpolated > 0) out.push(`누락 ${g.interpolated}개 표본을 앞뒤 검출로 보간했습니다.`);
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

/** 저장된 영상별 손목 보정(영상 id → 쿼터니언 [x,y,z,w])을 읽는다. 깨진 값은 버린다. */
export function parseWristOffsets(raw: string | null): Record<string, [number, number, number, number]> {
  try {
    const data: unknown = JSON.parse(raw ?? "{}");
    if (!data || typeof data !== "object" || Array.isArray(data)) return {};
    const out: Record<string, [number, number, number, number]> = {};
    for (const [id, q] of Object.entries(data as Record<string, unknown>)) {
      if (Array.isArray(q) && q.length === 4 && q.every((v) => typeof v === "number" && Number.isFinite(v)) && q.some((v) => v !== 0)) {
        out[id] = q as [number, number, number, number];
      }
    }
    return out;
  } catch {
    return {};
  }
}

/** 구간별 팔꿈치 방향: 원본 프레임 start~end(양끝 포함). 전체 값보다 우선한다. */
export interface ElbowRange { start: number; end: number; deg: number }

export const FINGER_NAMES = ["thumb", "index", "middle", "ring", "pinky"] as const;
export type Finger = (typeof FINGER_NAMES)[number];
/** 손가락별 구부림(도, ±90). 0 인 손가락은 넣지 않는다. */
export type FingerCurls = Partial<Record<Finger, number>>;

/** 손가락 하나를 구간(원본 프레임, 양 끝 포함)만 고친다. 서버 `finger_ranges` 와 같은 모양. */
export interface FingerRange { start: number; end: number; finger: Finger; mode: "bridge" | "curl" | "copy" | "keys"; curl: number; ref: number | null; keys?: [number, number][] }
export const FINGER_RANGE_LIMIT = 64;

export function parseFingerRanges(v: unknown): FingerRange[] {
  if (!Array.isArray(v)) return [];
  const out: FingerRange[] = [];
  for (const x of v.slice(0, FINGER_RANGE_LIMIT)) {
    const { start, end, finger, mode, curl, ref, keys } = (x ?? {}) as Record<string, unknown>;
    const whole = (n: unknown): n is number => finite(n) && n >= 0 && Number.isInteger(n);
    if (!whole(start) || !whole(end) || !FINGER_NAMES.includes(finger as Finger) || !["bridge", "curl", "copy", "keys"].includes(mode as string)) continue;
    out.push({ start, end, finger: finger as Finger, mode: mode as FingerRange["mode"], curl: finite(curl) ? Math.max(-90, Math.min(90, curl)) : 0, ref: whole(ref) ? ref : null,
      ...(Array.isArray(keys) ? { keys: keys.slice(0, 32).filter((k): k is [number, number] => Array.isArray(k) && whole(k[0]) && finite(k[1]) && k[1] >= 0 && k[1] <= 100) } : {}) });
  }
  return out;
}

/** 옆·비틀림 잠금을 푸는 구간(손가락 꼬기). 서버 `finger_free` 와 같은 모양. */
export interface FreeRange { start: number; end: number; fingers: Finger[] }
export const FREE_RANGE_LIMIT = 32;

export function parseFreeRanges(v: unknown): FreeRange[] {
  if (!Array.isArray(v)) return [];
  const out: FreeRange[] = [];
  for (const x of v.slice(0, FREE_RANGE_LIMIT)) {
    const { start, end, fingers } = (x ?? {}) as Record<string, unknown>;
    const whole = (n: unknown): n is number => finite(n) && n >= 0 && Number.isInteger(n);
    const own = parseLinkedFingers(fingers);
    if (whole(start) && whole(end) && own.length) out.push({ start, end, fingers: own });
  }
  return out;
}

export interface HandCorrections {
  rot: [number, number, number, number] | null;
  shift: [number, number, number] | null;
  /** 모든 손가락에 함께 더하는 값("전체"). 예전에 저장한 단일 구부림 값도 여기로 이어진다. */
  curl: number;
  /** 손가락별 값. 하나도 없으면 생략. */
  curls?: FingerCurls;
  ranges?: FingerRange[];
  linked?: Finger[];
  lock?: boolean;
  free?: FreeRange[];
}

/** 마디가 함께 굽는 손가락. 모르는 이름과 중복은 버린다. */
export function parseLinkedFingers(v: unknown): Finger[] {
  return Array.isArray(v) ? FINGER_NAMES.filter((f) => v.includes(f)) : [];
}

const finite = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/** 서버 `wrist_shift` 한 축의 한계(미터). 넘으면 요청 전체가 422 로 거절되어 결과가 사라진다. */
export const SHIFT_LIMIT = 1;
/** 위치 보정을 모든 경로(기즈모·입력·저장값·프로젝트)에서 같은 범위(±1m)로 제한한다. */
export const clampShift = (s: readonly [number, number, number]): [number, number, number] =>
  s.map((v) => Math.max(-SHIFT_LIMIT, Math.min(SHIFT_LIMIT, v))) as [number, number, number];

/** 손가락별 구부림을 읽는다. 모르는 손가락 이름·유한하지 않은 값·0 은 버리고 ±90도로 제한한다. */
export function parseFingerCurls(v: unknown): FingerCurls {
  const out: FingerCurls = {};
  if (!v || typeof v !== "object" || Array.isArray(v)) return out;
  for (const f of FINGER_NAMES) {
    const x = (v as Record<string, unknown>)[f];
    if (finite(x) && x !== 0) out[f] = Math.max(-90, Math.min(90, x));
  }
  return out;
}

/** 손가락 하나가 실제로 받는 구부림: 그 손가락 값 + "전체" 값. */
export const effectiveCurl = (curls: FingerCurls | null | undefined, all: number, f: Finger): number => (curls?.[f] ?? 0) + all;

/** 영상별 손 보정(손목 회전·위치, 손가락 구부림)을 읽는다. 깨진 항목은 버리고 나머지는 살린다. */
export function parseHandCorrections(raw: string | null): Record<string, HandCorrections> {
  try {
    const data: unknown = JSON.parse(raw ?? "{}");
    if (!data || typeof data !== "object" || Array.isArray(data)) return {};
    const out: Record<string, HandCorrections> = {};
    for (const [id, v] of Object.entries(data as Record<string, unknown>)) {
      if (!v || typeof v !== "object") continue;
      const { rot, shift, curl, curls, ranges, linked, lock, free } = v as Record<string, unknown>;
      const r = Array.isArray(rot) && rot.length === 4 && rot.every(finite) && rot.some((x) => x !== 0) ? (rot as HandCorrections["rot"]) : null;
      const s = Array.isArray(shift) && shift.length === 3 && shift.every(finite) && shift.some((x) => x !== 0) ? clampShift(shift as [number, number, number]) : null;
      const c = finite(curl) ? Math.max(-90, Math.min(90, curl)) : 0;
      const cs = parseFingerCurls(curls);
      const rs = parseFingerRanges(ranges);
      const ls = parseLinkedFingers(linked);
      const k = lock === true;
      const fs = parseFreeRanges(free);
      if (r || s || c || Object.keys(cs).length || rs.length || ls.length || k || fs.length) out[id] = { rot: r, shift: s, curl: c, ...(Object.keys(cs).length ? { curls: cs } : {}), ...(rs.length ? { ranges: rs } : {}), ...(ls.length ? { linked: ls } : {}), ...(k ? { lock: k } : {}), ...(fs.length ? { free: fs } : {}) };
    }
    return out;
  } catch {
    return {};
  }
}

/**
 * 프로젝트를 불러올 때의 손 보정. 프로젝트에 항목이 있으면 0·null·빈 객체까지 그대로 쓴다(그 프로젝트는 "보정 없음"이다).
 * 항목 자체가 없는 예전 프로젝트만 이 브라우저에 영상별로 기억해 둔 값을 가져온다. 섞으면 같은 영상의 다른 프로젝트 보정이 끼어든다.
 */
export function mergeHandCorrections(
  saved: { wristOffset?: unknown; wristShift?: unknown; fingerCurl?: unknown; fingerCurls?: unknown; fingerRanges?: unknown; linkedFingers?: unknown; fingerLock?: unknown; fingerFree?: unknown } | null | undefined,
  stored: HandCorrections | null | undefined,
): { wristOffset: HandCorrections["rot"]; wristShift: HandCorrections["shift"]; fingerCurl: number; fingerCurls: FingerCurls; fingerRanges?: FingerRange[]; linkedFingers?: Finger[]; fingerLock?: boolean; fingerFree?: FreeRange[] } {
  const s = parseHandCorrections(
    JSON.stringify({ v: { rot: saved?.wristOffset, shift: saved?.wristShift, curl: saved?.fingerCurl, curls: saved?.fingerCurls, ranges: saved?.fingerRanges, linked: saved?.linkedFingers, lock: saved?.fingerLock, free: saved?.fingerFree } }),
  ).v;
  const ranges = saved?.fingerRanges !== undefined ? s?.ranges ?? [] : stored?.ranges ?? [];
  const linked = saved?.linkedFingers !== undefined ? s?.linked ?? [] : stored?.linked ?? [];
  const lock = saved?.fingerLock !== undefined ? s?.lock ?? false : stored?.lock ?? false;
  const free = saved?.fingerFree !== undefined ? s?.free ?? [] : stored?.free ?? [];
  return {
    wristOffset: saved?.wristOffset !== undefined ? s?.rot ?? null : stored?.rot ?? null,
    wristShift: saved?.wristShift !== undefined ? s?.shift ?? null : stored?.shift ?? null,
    fingerCurl: saved?.fingerCurl !== undefined ? s?.curl ?? 0 : stored?.curl ?? 0,
    fingerCurls: saved?.fingerCurls !== undefined ? s?.curls ?? {} : stored?.curls ?? {},
    ...(ranges.length ? { fingerRanges: ranges } : {}),
    ...(linked.length ? { linkedFingers: linked } : {}),
    ...(lock ? { fingerLock: lock } : {}),
    ...(free.length ? { fingerFree: free } : {}),
  };
}

/** 서버가 알아야 손 보정이 적용되는 요청 항목. */
export const CORRECTION_FIELDS = ["wrist_offset", "wrist_shift", "finger_curl", "finger_curls", "finger_ranges", "linked_fingers", "finger_lock", "finger_free"] as const;

/** `/openapi.json` 의 Clip 스키마에서 서버가 모르는 보정 항목. 스키마를 읽지 못하면 판단하지 않는다(빈 목록). */
/** 없어도 편집은 되지만 미리보기가 근사가 되는 선택 기능(서버 경로)이 이 서버에 없는지. 스키마를 읽지 못하면 판단하지 않는다. */
export function missingOptionalFeatures(openapi: unknown): string[] {
  const paths = (openapi as { paths?: Record<string, unknown> } | null)?.paths;
  if (!paths || typeof paths !== "object") return [];
  return (["/api/arm_preview", "/api/reach"] as const).filter((p) => !(p in paths)).map((p) => p.slice(5));
}

export function unsupportedCorrectionFields(openapi: unknown): string[] {
  const props = (openapi as { components?: { schemas?: { Clip?: { properties?: Record<string, unknown> } } } } | null)?.components?.schemas?.Clip?.properties;
  if (!props || typeof props !== "object") return [];
  return CORRECTION_FIELDS.filter((f) => !(f in props));
}

/**
 * 보정을 보냈는데 서버 응답의 settings 에 그 항목이 없으면, 서버가 항목을 몰라 무시한 것이다(예전 코드로 떠 있는 서버 프로세스).
 * 새 서버는 값이 없어도 항목 자체는 항상 돌려준다.
 */
export function ignoredCorrectionFields(sent: Record<string, unknown>, settings: Record<string, unknown> | null | undefined): string[] {
  return CORRECTION_FIELDS.filter((f) => sent[f] != null && !(settings && f in settings));
}

/**
 * 이미 팔이 닿는 것으로 확인된 위치 보정(known) 중 하나를 같은 방향 그대로 줄인 것(req = t × known, 0 < t ≤ 1)이면 서버에 다시 묻지 않는다.
 * 축마다 따로 작다고 건너뛰면 안 된다: 한 축의 보상이 사라지면 같은 영역이 아닐 수 있다.
 */
export function reachCovered(known: readonly (readonly number[])[], req: readonly number[]): boolean {
  if (req.every((v) => v === 0)) return true;
  return known.some((k) => {
    let t: number | null = null;
    for (let i = 0; i < req.length; i++) {
      if (k[i] === 0) {
        if (req[i] !== 0) return false;
        continue;
      }
      const r = req[i] / k[i];
      if (r < 0 || r > 1 + 1e-9) return false;
      if (t === null) t = r;
      else if (Math.abs(r - t) > 1e-6) return false;
    }
    return true;
  });
}

/** 요청마다 세대 번호를 매겨, 영상·프로젝트가 바뀌거나 더 새 요청이 나간 뒤 늦게 돌아온 응답을 버리게 한다. */
export function makeGate() {
  let n = 0;
  return {
    next: () => ++n,
    /** 세대를 올려 진행 중인 모든 요청을 무효로 만든다. */
    invalidate: () => { n += 1; },
    valid: (token: number) => token === n,
  };
}

/**
 * 예전 저장 키(손목 회전만)를 새 키로 한 번 옮긴다. 새 키에 이미 있는 영상은 새 값이 우선이고, 옮긴 뒤에는 예전 키를 지워야 한다.
 * 그러지 않으면 사용자가 "보정 모두 초기화"로 새 키 항목을 지운 뒤 예전 값이 다시 살아난다.
 */
export function migrateLegacyCorrections(
  legacyRaw: string | null,
  currentRaw: string | null,
): { all: Record<string, HandCorrections>; migrate: boolean } {
  if (legacyRaw == null) return { all: parseHandCorrections(currentRaw), migrate: false };
  const all = parseHandCorrections(currentRaw);
  for (const [id, rot] of Object.entries(parseWristOffsets(legacyRaw))) if (!(id in all)) all[id] = { rot, shift: null, curl: 0 };
  return { all, migrate: true };
}

/**
 * 저장된 프로젝트에서 편집 설정을 꺼낸다. 편집기가 저장한 형식은 `settings` 아래에 화면 설정이 있고,
 * convert.py 가 만든 프로젝트(`Clip` 그대로)는 side·start/end·arm 등이 평면 필드로 있다. 둘 다 읽는다.
 * 없는 항목은 돌려주지 않아(호출 쪽 기본값이 쓰인다) 모르는 값을 0 으로 덮지 않는다.
 */
export function projectSettings(state: Record<string, unknown>): { settings: Record<string, unknown>; flat: boolean } {
  const given = state.settings;
  if (given && typeof given === "object" && !Array.isArray(given)) return { settings: given as Record<string, unknown>, flat: false };
  const out: Record<string, unknown> = {};
  const take = (to: string, from: string) => { if (state[from] !== undefined) out[to] = state[from]; };
  for (const k of ["start", "end", "side", "fps", "smoothing", "gap", "reference", "selected", "swaps", "both", "backend", "outliers", "denoise", "composite", "strict", "view", "mirror"]) take(k, k);
  take("anyHand", "any_hand");
  take("gapLimit", "gap_limit_ms");
  take("fbxPreset", "fbx_preset");
  take("wristOffset", "wrist_offset");
  take("wristShift", "wrist_shift");
  take("fingerCurl", "finger_curl");
  take("fingerCurls", "finger_curls");
  take("fingerRanges", "finger_ranges");
  take("linkedFingers", "linked_fingers");
  take("fingerLock", "finger_lock");
  take("fingerFree", "finger_free");
  const arm = state.arm as Record<string, unknown> | undefined;
  // 화면의 촬영 구도는 1인칭/3인칭 둘뿐이다. 파일의 "auto"(또는 없음)는 서버가 팔 설정의 first_person 으로 풀므로 같은 값으로 풀어 둔다.
  if (state.view === "auto" || state.view === undefined) out.view = arm && typeof arm === "object" && arm.first_person ? "first_person" : "third_person";
  if (arm && typeof arm === "object") {
    out.arm = { enabled: !!arm.enabled, strength: typeof arm.strength === "number" ? arm.strength : 1, ...(arm.correct_from_wrist ? { correctFromWrist: true } : {}) };
    if (arm.forearm != null) out.armForearm = arm.forearm;
    if (Array.isArray(arm.skip)) out.armSkip = arm.skip;
  }
  return { settings: out, flat: true };
}

/** 불러온 프로젝트를 한 줄로: "왼손 · 300–359 · 팔 추적 켬". */
export function projectSummary(s: { side?: unknown; both?: unknown; start?: unknown; end?: unknown; arm?: { enabled?: unknown } | null }): string {
  const hand = s.both ? "양손" : s.side === "Left" ? "왼손" : "오른손";
  const range = typeof s.start === "number" && typeof s.end === "number" ? `${s.start}–${s.end}` : "구간 미지정";
  return `${hand} · ${range} · 팔 추적 ${s.arm?.enabled ? "켬" : "끔"}`;
}

/** 서버의 손가락 제한 경고("… 제한되었습니다: 검지 137개, 소지 123개 관절 회전")에서 손가락별 제한 횟수를 읽는다(마디×출력 표본 횟수). */
export function parseFingerLimits(warnings: readonly string[] | undefined): FingerCurls {
  const out: FingerCurls = {};
  for (const w of warnings ?? []) {
    if (!w.includes("손가락 관절 가동 범위")) continue;
    for (const f of FINGER_NAMES) {
      const m = new RegExp(`${FINGER_KO[f]} ([0-9]+)개`).exec(w);
      if (m) out[f] = Number(m[1]);
    }
  }
  return out;
}

export interface FingerTurn {
  role: string;
  axis: [number, number, number];
  /** 이 관절이 새 요청에서 받아야 하는 구부림(도): 손가락 합계 × 관절 몫. 관절 한계를 적용하기 전 값이다. */
  want: number;
  /** 화면에 보이는 결과(이 표본)에서 서버가 이 관절에 실제로 더한 각(도, 한계 적용 후). */
  applied: number;
  limits: [number, number];
}

/**
 * 손가락 구부림 미리보기. 서버가 한계에서 잘라 낸 요청량이 아니라 "실제로 더한 각(applied)"을 알고 있으므로,
 * 화면의 관절 각에서 그것을 빼 보정 전 원본 각을 구하고, 새 요청을 원본에 다시 적용(한계 포함)한다. 이미 한계에서 잘린 손가락을 펴도 틀리지 않는다.
 * totals/shownTotals 는 손가락별 합계(개별 + 전체). 합계가 바뀐 손가락만 돌려준다.
 */
export function fingerPreviewTurns(
  hinges: Record<string, { finger: Finger; axis: [number, number, number]; share: number; limits: [number, number] }> | undefined,
  totals: Record<Finger, number>,
  shownTotals: Record<Finger, number>,
  appliedByRole: Record<string, number> | undefined,
): FingerTurn[] {
  const out: FingerTurn[] = [];
  for (const [role, h] of Object.entries(hinges ?? {})) {
    if (Math.abs((totals[h.finger] ?? 0) - (shownTotals[h.finger] ?? 0)) < 1e-9) continue;
    out.push({ role, axis: h.axis, want: (totals[h.finger] ?? 0) * h.share, applied: appliedByRole?.[role] ?? 0, limits: h.limits });
  }
  return out;
}

/** 화면에 보이는 관절 각(now)에 더 돌려야 하는 각(도). fingerfix.py 의 apply 와 같은 규칙. */
export function fingerPreviewExtra(p: { now: number; applied: number; want: number; limits: [number, number] }): number {
  const base = p.now - p.applied;
  const lo = Math.min(p.limits[0], base);
  const hi = Math.max(p.limits[1], base);
  return Math.min(Math.max(base + p.want, lo), hi) - p.now;
}

/** 다섯 손가락의 합계(개별 + 전체). */
export function fingerTotals(curls: FingerCurls | null | undefined, all: number): Record<Finger, number> {
  return Object.fromEntries(FINGER_NAMES.map((f) => [f, effectiveCurl(curls, all, f)])) as Record<Finger, number>;
}
