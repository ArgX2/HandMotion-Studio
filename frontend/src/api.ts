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
export interface RigInfo extends RigMeta {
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
export interface Clip {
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
}
export interface AxesFrame {
  time: number;
  rotations: Record<string, number[]> | null;
  missing?: boolean;
  interpolated?: boolean;
  uncertain?: boolean;
  rejected?: boolean;
}
export interface AxesResult {
  duration: number;
  fps: number;
  count: number;
  frames: AxesFrame[];
  warnings: string[];
  interpolated: number;
  mapping?: Record<string, number>;
  composite?: { animation: number; insert: number; end: number; duration: number; tracks: CompositeTrack[] };
}

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    super(formatDetail(detail));
    this.status = status;
    this.detail = detail;
  }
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

async function request(path: string, init?: RequestInit): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(BASE + path, init);
  } catch {
    throw new ApiError(0, "로컬 서버에 연결할 수 없습니다. 서버(127.0.0.1:8000)가 실행 중인지 확인하세요.");
  }
  if (!res.ok) {
    let detail: unknown = res.statusText;
    try {
      const body = await res.json();
      detail = body && "detail" in body ? body.detail : body;
    } catch {
      /* 본문이 JSON 이 아님 */
    }
    throw new ApiError(res.status, detail);
  }
  return res;
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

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

export const computeAxes = async (clip: Clip): Promise<AxesResult> =>
  (await request("/axes", json(clip))).json();
export const buildFbx = async (clip: Clip): Promise<Blob> => (await request("/fbx", json(clip))).blob();
export const buildGlb = async (clip: Clip): Promise<Blob> => (await request("/glb", json(clip))).blob();

export const saveProject = async (id: string, state: Record<string, unknown>): Promise<void> => {
  await request(`/projects/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(state),
  });
};
export const loadProject = async (id: string): Promise<Record<string, unknown>> =>
  (await request(`/projects/${id}`)).json();
export const listProjects = async (): Promise<string[]> => (await request("/projects")).json();
