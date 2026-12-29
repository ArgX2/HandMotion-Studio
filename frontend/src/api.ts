import type { FingerRange, FreeRange } from "./logic";
import type { KeyChange, KeyMotion } from "./keyposes";
// 모든 로컬 서버 통신은 이 파일에서만 한다 (같은 출처 /api).
export const BASE = "/api";

export type Side = "Right" | "Left";
export type Fps = 24 | 30 | 60;
export type GapPolicy = "hold" | "rest" | null;

export interface VideoMeta {
  id: string;
  url: string;
  width: number;
  height: number;
  fps: number;
  vfr: boolean;
  duration: number;
  times: number[];
  codec: string;
}
export type Backend = "auto" | "mediapipe" | "legacy";
export interface Hand {
  side: Side;
  score: number;
  image: number[][];
  world: number[][];
  /** 어느 방법이 검출했는지: mediapipe-video, mediapipe-image, mediapipe-crop-previous, mediapipe-crop-rtmdet */
  source?: string;
}
export interface RawFrame {
  frame: number;
  time: number;
  duration: number;
  hands: Hand[];
}
export interface JobInfo {
  id: string;
  status: "running" | "complete" | "cancelled" | "error";
  done: number;
  total: number;
  cached: number;
  error?: string;
}
export interface RigNode {
  id: number;
  name: string;
  parent: number | null;
  path: string;
}
export interface RigAnimation {
  index: number;
  name: string;
  duration: number;
}
export interface ArmRow {
  role: "clavicle" | "deltoid" | "upperarm" | "forearm";
  id: number | null;
  candidates: number[];
  ambiguous: boolean;
  /** 후보가 여러 개일 때 상완 아래에 있는 본(자동 추천). */
  suggested?: number | null;
}
export interface RigStructure {
  hand_under_arm: boolean;
  shared_parent: number | null;
  shared_parent_name: string | null;
  wrist_parent: number | null;
  wrist_path: string | null;
}
export interface RigMeta {
  arm?: ArmRow[];
  ambiguous?: Record<string, number[]>;
  structure?: RigStructure;
}
/** 서버가 돌려주는 구조화된 문제 설명(오류 코드는 API.md 참고). */
export interface Issue {
  code: string;
  message: string;
  where?: string;
  fix?: string;
  fallback?: "numeric" | "standard" | "exclude" | "fingers_only" | "convert" | "glb" | "hold" | string;
  data?: Record<string, unknown>;
}
export interface RigValidation {
  ok: boolean;
  errors: Issue[];
  warnings: Issue[];
  info: Record<string, number>;
}
export interface RigInfo extends RigMeta {
  validation?: RigValidation;
  source?: "glb" | "fbx";
  conversion?: Record<string, unknown>;
  id: string;
  animations?: RigAnimation[];
  url: string;
  nodes: RigNode[];
  mapping: Record<string, number>;
}
export interface MapResult extends RigMeta {
  mapping: Record<string, number>;
  errors: Record<string, string>;
}
export interface Composite {
  animation: number;
  insert?: number;
  weight?: number;
  fadeIn?: number;
  fadeOut?: number;
}
export interface CompositeTrack {
  node: number;
  role: string;
  times: number[];
  rotations: number[][];
}
export interface ArmOptions {
  enabled: boolean;
  correct_from_wrist?: boolean;
  /** 팔꿈치 방향(도, -90~90): 어깨-손목 축 둘레로 돌린다. +는 몸 바깥쪽. */
  elbow_deg?: number;
  elbow_ranges?: { start: number; end: number; deg: number }[];
  first_person?: boolean;
  /** 0~1: 영상에서 추정한 손목 이동을 얼마나 반영할지 */
  strength?: number;
  shoulder?: number;
  /** 모호한 전완 중 팔 체인에 쓸 본(노드 번호) */
  forearm?: number | null;
  skip?: ("clavicle" | "deltoid")[];
}
export type FbxPreset = "default" | "ue5";
export interface Clip {
  /** 손목: "absolute"(기본)=영상 속 실제 손바닥 방향을 첫 프레임부터, "relative"=첫 프레임 기준 상대 회전 */
  orientation?: "absolute" | "relative";
  /** 카메라 구도. auto 는 arm.first_person 이면 1인칭 */
  view?: "auto" | "first_person" | "third_person";
  /** 카메라 롤·피치(도). 영상만으로는 알 수 없어 기본 0 */
  roll?: number;
  pitch?: number;
  /** 좌우 반전. auto 는 손 라벨이 리그 쪽과 반대인 프레임이 다수일 때 */
  mirror?: "auto" | "off" | "on";
  /** 손목 보정 회전 [x,y,z,w]: 월드 축 기준으로 추적된 손목 회전 위에 곱한다 */
  wrist_offset?: [number, number, number, number];
  /** 손목 위치 보정(미터, 월드 축): 팔 IK 의 손목 목표에 더한다. 팔 추적이 켜져 있어야 반영 */
  wrist_shift?: [number, number, number];
  /** 손가락 구부림 보정(도): 모든 손가락 관절에 함께 더한다(양수=쥐기, 음수=펴기) */
  finger_curl?: number;
  /** 손가락별 구부림 보정(도): 그 손가락의 모든 관절이 함께 구부러진다. finger_curl 은 그 위에 모든 손가락에 더해진다 */
  finger_curls?: Partial<Record<"thumb" | "index" | "middle" | "ring" | "pinky", number>>;
  finger_ranges?: FingerRange[];
  linked_fingers?: ("thumb" | "index" | "middle" | "ring" | "pinky")[];
  finger_lock?: boolean;
  finger_free?: FreeRange[];
  arm?: ArmOptions;
  strict?: boolean;
  fbx_preset?: FbxPreset;
  swaps?: [number, number][];
  any_hand?: boolean;
  composite?: Composite;
  video: string;
  start: number;
  end: number;
  side?: Side;
  fps?: Fps;
  rig?: string;
  mapping?: Record<string, number>;
  selected?: string[];
  reference?: number;
  smoothing?: number;
  gap?: GapPolicy;
  backend?: Backend;
  outliers?: number;
  denoise?: number;
  gap_limit_ms?: number;
  edge_hold?: boolean;
  /** 양손 모드: mapping 은 오른손, mapping_left 는 왼손 */
  both?: boolean;
  mapping_left?: Record<string, number>;
}
export interface AxesFrame {
  /** 서버가 이 표본에서 손가락 관절마다 실제로 더한 구부림(도, 한계 적용 후). 없으면 0. */
  finger_applied?: Record<string, number>;
  time: number;
  rotations: Record<string, number[]> | null;
  missing?: boolean;
  interpolated?: boolean;
  uncertain?: boolean;
  rejected?: boolean;
}
export interface ArmFrame {
  q: number[][];
  t: number[] | null;
}
export interface Stats { min: number; mean: number; max: number }
/** 손목 회전 보정이 관절에 어떻게 나뉘어 적용되었는지(서버 요약). 각도는 부호 없는 도. */
export interface ArmCorrection {
  requested: number;
  applied: Stats;
  displacement_mm: Stats;
  joints: Record<"wrist" | "forearm" | "upperarm" | "clavicle" | "swivel", Stats>;
  limited: number;
  kind: "wrist_rotation_limited" | null;
  /** 목표 대비 손 방향 오차(도). 서버 필드 이름 그대로(`armrig.py`의 `direction_error_deg`). */
  direction_error_deg?: Stats;
}
export interface ArmResult {
  correction?: ArmCorrection;
  nodes: { node: number; role: string }[];
  translation_node: number | null;
  frames: (ArmFrame | null)[];
  limited: number;
  estimated: boolean;
  alignment: { hand_under_arm: boolean; aligned: boolean; branch_root_name: string | null; tip_to_wrist_gap: number | null };
}
export interface ExportReport {
  ok: boolean;
  gaps: { frames: number; missing: number; ranges: [number, number][]; mode: "hold" | "rest"; auto: boolean; interpolated: number };
  warnings: string[];
  checked: { channels: number; keyframes: number; duration: number };
  arm: { limited_frames: number; max_reach_error: number; estimated: boolean } | null;
  hands?: Partial<Record<Side, ExportReport["gaps"]>>;
  fbx?: { preset: string; bytes: number };
}
export interface Capabilities {
  mannequin_available?: boolean;
  blender: { available: boolean; version: string | null; install: string };
  fbx_import: boolean;
  fbx_export: boolean;
  fbx_presets: FbxPreset[];
  limits: { rig_mb: number; video_mb: number; bones: number };
}
export interface AxesResult {
  arm?: ArmResult;
  offhand?: ArmResult;
  duration: number;
  fps: number;
  count: number;
  frames: AxesFrame[];
  warnings: string[];
  interpolated: number;
  /** 서버가 실제로 받아들인 요청 설정(손 보정 항목이 없으면 그 항목을 모르는 예전 서버). */
  settings?: Record<string, unknown>;
  /** 손가락 관절마다의 hinge(부모 뼈 기준 축·몫·한계): 서버 결과를 기다리지 않고 구부림을 미리 보여 주는 데 쓴다. */
  finger_hinges?: Record<string, FingerHinge>;
  mapping?: Record<string, number>;
  /** 양손 모드: 손별 결과(오른손/왼손). 검출되지 않은 손은 없다 */
  both?: boolean;
  hands?: Partial<Record<Side, AxesResult>>;
  notes?: string[];
  composite?: { animation: number; insert: number; end: number; duration: number; tracks: CompositeTrack[] };
}

export interface FingerHinge {
  finger: "thumb" | "index" | "middle" | "ring" | "pinky";
  axis: [number, number, number];
  share: number;
  limits: [number, number];
}
export class ApiError extends Error {
  status: number;
  detail: unknown;
  issue: Issue | null;
  constructor(status: number, detail: unknown) {
    const issue = asIssue(detail);
    super(issue ? issueText(issue) : formatDetail(detail));
    this.status = status;
    this.detail = detail;
    this.issue = issue;
  }
}

export function asIssue(detail: unknown): Issue | null {
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const d = detail as Record<string, unknown>;
    if (typeof d.code === "string" && typeof d.message === "string") return d as unknown as Issue;
  }
  return null;
}

/** 문제 한 건을 화면용 한국어 문장으로: 무엇이 · 어디서 · 어떻게 고칠지. */
export function issueText(i: Issue): string {
  const parts = [i.message];
  if (i.where) parts.push(`위치: ${i.where}`);
  if (i.fix) parts.push(`해결: ${i.fix}`);
  return parts.join(" · ");
}

export function formatDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return detail
      .map((d) => (d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : String(d)))
      .join("; ");
  if (detail && typeof detail === "object")
    return Object.entries(detail as Record<string, unknown>)
      .map(([k, v]) => `${k}: ${String(v)}`)
      .join("; ");
  return String(detail ?? "알 수 없는 오류");
}

let connectionLost: () => void = () => {};
/** 어느 요청이든 서버에 닿지 못하면 알린다(취소한 요청은 제외). 화면은 이를 받아 다시 연결을 시도한다. */
export const onConnectionLost = (listener: () => void) => { connectionLost = listener; };

async function request(path: string, init?: RequestInit): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(BASE + path, init);
  } catch {
    if (!init?.signal?.aborted) connectionLost();
    throw new ApiError(0, "로컬 서버에 연결할 수 없습니다. 서버(127.0.0.1:8000)가 실행 중인지 확인하세요.");
  }
  if (!res.ok) {
    let detail: unknown = null;
    try {
      const body = await res.json();
      detail = body && "detail" in body ? body.detail : body;
    } catch {
      /* 본문이 JSON 이 아님: 스택트레이스·HTML 을 화면에 내보내지 않는다 */
    }
    if (detail == null || (res.status >= 500 && !asIssue(detail)))
      detail = {
        code: "SERVER_ERROR",
        message: `서버가 요청을 처리하지 못했습니다 (HTTP ${res.status}).`,
        fix: "잠시 후 다시 시도하세요. 반복되면 수치 모드(JSON)로 저장할 수 있습니다.",
        fallback: "numeric",
      } satisfies Issue;
    throw new ApiError(res.status, detail);
  }
  return res;
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

// ---------- AI 분석(Codex CLI) ----------
export type AiProvider = "codex" | "claude" | "gemini";
export const AI_PROVIDERS: [AiProvider, string][] = [["codex", "Codex (OpenAI)"], ["claude", "Claude (Anthropic)"], ["gemini", "Gemini (Google Antigravity)"]];
export interface AiStatus { name: string; company: string; installed: boolean; logged_in: boolean; version: string; can_install: boolean; npm: boolean; command: string; url: string }
export interface AiSheet { id: string; image: string; items: { n: number; frame: number; time: number }[] }
export interface AiReview { summary: string; fixes: FingerRange[] }
const aiCall = async <T>(path: string, init?: RequestInit): Promise<T> => (await request(path, init)).json() as Promise<T>;
export const aiStatus = (provider: AiProvider) => aiCall<AiStatus>(`/ai/status?provider=${provider}`);
export const aiInstall = (provider: AiProvider) => aiCall<AiStatus>(`/ai/install?provider=${provider}`, json({}));
export const aiLogin = (provider: AiProvider) => aiCall<AiStatus>(`/ai/login?provider=${provider}`, json({}));
export const aiPrepare = (clip: Clip, first: number, last: number, signal?: AbortSignal) =>
  aiCall<AiSheet>(`/ai/prepare?first=${first}&last=${last}`, { ...json(clip), signal });
export const aiRun = (id: string, provider: AiProvider, signal?: AbortSignal) => aiCall<AiReview>("/ai/run", { ...json({ id, provider }), signal });

// ---------- 핵심 자세 ----------
export interface KeyExport { folder: string; files: string[] }
export const extractKeys = async (clip: Clip, tolerance: number): Promise<KeyMotion> => (await request(`/keyposes?tolerance=${tolerance}`, json(clip))).json();
export const findKeys = async (clip: Clip): Promise<KeyMotion | null> => (await request("/keyposes/find", json(clip))).json();
export const editKeys = async (name: string, body: { changes?: KeyChange[]; restore?: unknown }): Promise<KeyMotion> => (await request(`/keyposes/${name}/edit`, json(body))).json();
export const exportKeys = async (name: string): Promise<KeyExport> => (await request(`/keyposes/${name}/export`, json({}))).json();
export const keyFile = (name: string, file: string) => `${BASE}/keyposes/${name}/files/${file}`;

async function upload<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append("file", file);
  return (await request(path, { method: "POST", body: form })).json();
}

export const uploadVideo = (file: File) => upload<VideoMeta>("/videos", file);
export const getVideo = async (id: string): Promise<VideoMeta> => (await request(`/videos/${id}`)).json();
export const startTrack = async (video: string, start: number, end: number, backend: Backend = "auto"): Promise<JobInfo> =>
  (await request("/track", json({ video, start, end, backend }))).json();
export const getJob = async (id: string): Promise<JobInfo> => (await request(`/jobs/${id}`)).json();
export const cancelJob = async (id: string): Promise<JobInfo> =>
  (await request(`/jobs/${id}`, { method: "DELETE" })).json();
export const getRaw = async (video: string, start: number, end: number, backend: Backend = "auto"): Promise<RawFrame[]> =>
  (await request(`/raw/${video}?start=${start}&end=${end}&backend=${backend}`)).json().then((b) => b.frames);

export const getRig = async (id: string): Promise<RigInfo> => (await request(`/rigs/${id}`)).json();
export const uploadRig = (file: File) => upload<RigInfo>("/rigs", file);
export const mapRig = async (
  rig: string,
  mapping: Record<string, number>,
  locked: string[],
  side: Side,
): Promise<MapResult> => (await request("/map", json({ rig, mapping, locked, side }))).json();

export const getStance = async (rig: string, active: Side[], mapping?: Record<string, number>, mapping_left?: Record<string, number>): Promise<{ arms: ArmResult[] }> =>
  (await request("/stance", json({ rig, active, mapping, mapping_left }))).json();

/** 팔이 실제로 닿는 손목 위치 보정(요청을 축마다 닿는 곳까지 줄인 값). */
export interface ReachResult {
  wrist_shift: [number, number, number];
  requested: [number, number, number];
  limited: boolean;
  arm: boolean;
}
/** signal: 새 요청이 나가면 앞의 요청을 취소해 브라우저가 낡은 응답을 기다리지 않게 한다. */
export const computeReach = async (clip: Clip, signal?: AbortSignal): Promise<ReachResult> =>
  (await request("/reach", { ...json(clip), signal })).json();
/** 표본 하나의 팔·손목 자세(약 0.1초). 핸들을 끄는 동안 서버와 같은 분담을 미리 보여 주는 데 쓴다. */
export interface ArmPreview {
  frame?: number;
  arm: { nodes: { node: number; role: string }[]; translation_node: number | null; frames: { q: number[][]; t: number[] | null }[] } | null;
  wrist?: number[] | null;
}
export const computeArmPreview = async (clip: Clip & { frame: number }, signal?: AbortSignal): Promise<ArmPreview> =>
  (await request("/arm_preview", { ...json(clip), signal })).json();
export const computeAxes = async (clip: Clip, signal?: AbortSignal): Promise<AxesResult> =>
  (await request("/axes", { ...json(clip), signal })).json();
export interface BuiltFile {
  blob: Blob;
  report: ExportReport | null;
}
async function built(path: string, clip: Clip): Promise<BuiltFile> {
  const res = await request(path, json(clip));
  let report: ExportReport | null = null;
  try {
    const raw = res.headers.get("X-HandMotion-Report");
    report = raw ? (JSON.parse(raw) as ExportReport) : null;
  } catch {
    report = null;
  }
  return { blob: await res.blob(), report };
}
export const buildFbx = (clip: Clip) => built("/fbx", clip);
export const buildGlb = (clip: Clip) => built("/glb", clip);
export const buildBlend = (clip: Clip) => built("/blend", clip);
export interface BuildInfo {
  ok: boolean;
  sha: string;
  dirty: boolean;
  folder: string;
  backend_default: Backend;
}
export const getBuild = async (): Promise<BuildInfo> => (await request("/health")).json();
export const getCapabilities = async (): Promise<Capabilities> => (await request("/capabilities")).json();

export const saveProject = async (id: string, state: Record<string, unknown>): Promise<void> => {
  await request(`/projects/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(state),
  });
};
export const loadProject = async (id: string): Promise<Record<string, unknown>> =>
  (await request(`/projects/${id}`)).json();
export interface RecentWork { id: string; saved: number; video: string; side: string | null; start: number | null; end: number | null }
export const getRecent = async (): Promise<RecentWork[]> => (await request("/recent")).json();
export const listProjects = async (): Promise<string[]> => (await request("/projects")).json();

/** 실행 중인 서버의 요청 스키마(/openapi.json). 읽지 못하면 null. */
export const getOpenApi = async (): Promise<unknown> => {
  try {
    const res = await fetch("/openapi.json");
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
};
