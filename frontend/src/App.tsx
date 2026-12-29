import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as api from "./api";
import type { ArmResult, AxesResult, Capabilities, ExportReport, FbxPreset, Fps, GapPolicy, Issue, JobInfo, RawFrame, RigInfo, Side, VideoMeta } from "./api";
import { FOV_DEFAULT, FOV_MAX, FOV_MIN, Hand3D, addShift, composeTurn, eulerTurn, pendingTurn, turnDegrees, type Quat4, type Vec3 } from "./hand3d";
import { saveBlob, saveJson } from "./download";
import { Timeline } from "./Timeline";
import { PipPane } from "./PipPane";
import { HandPanel } from "./HandPanel";
import AiPanel from "./AiPanel";
import KeyPanel from "./KeyPanel";
import { withKeys, type KeyMotion } from "./keyposes";
import { SphereControl, UnitControl } from "./SphereControl";
import { SPHERE_KEY, clampSphereMm, parseSphereSizes, parseUnit, type UnitGuess } from "./sizes";
import type { Swaps } from "./logic";
import {
  ARM_ESTIMATE_NOTE,
  armFrameAt,
  describeError,
  fallbackActions,
  reportLines,
  rolesOnNodes,
  FINGER_KO,
  ROLES,
  analyzeGaps,
  applyExclusions,
  clipDuration,
  compositeFits,
  diagnoseRig,
  explainVideoError,
  fmtTime,
  fpsText,
  frameAt,
  frameStatus,
  gapText,
  handOf,
  relevantErrors,
  roleLabel,
  armLabel,
  structureText,
  safeProjectId,
  sampleCount,
  trackStats,
  normalizeSwaps,
  translateMapError,
  commitRangeText,
  followSingleHand,
  bothView,
  unionView,
  suggestHands,
  type HandMode,
  droppedByHand,
  poseNotice,
  migrateLegacyCorrections,
  clampShift,
  parseFingerLimits,
  fingerPreviewTurns,
  fingerTotals,
  projectSettings,
  projectSummary,
  reachCovered,
  makeGate,
  CORRECTION_FIELDS,
  mergeHandCorrections,
  type ElbowRange,
  type FingerRange, type FreeRange,
  FINGER_RANGE_LIMIT,
  FINGER_NAMES,
  effectiveCurl,
  type FingerCurls,
  type Finger,
  unsupportedCorrectionFields,
  missingOptionalFeatures,
  ignoredCorrectionFields,
  type HandCorrections,
  DEFAULT_GAP_LIMIT_MS,
} from "./logic";

interface Settings {
  start: number;
  end: number;
  side: Side;
  fps: Fps;
  smoothing: number;
  gap: GapPolicy;
  reference: number | null;
  selected: string[];
  swaps: Swaps;
  anyHand: boolean;
  /** 양손 모드: 두 손을 각각 추적해 함께 출력. 꺼져 있으면 side 한 손만. */
  both: boolean;
  backend: api.Backend;
  outliers: number;
  denoise: number;
  gapLimit: number;
  composite: Required<api.Composite> | null;
  /** 손목 위치를 따라 어깨부터 팔을 움직일지와 반영 강도(0~1). */
  arm: { enabled: boolean; strength: number; correctFromWrist?: boolean; elbow?: number; elbowRanges?: ElbowRange[] };
  /** 모호한 전완 중 팔 체인으로 쓸 본. null 이면 서버 추천(상완 아래). */
  armForearm: number | null;
  armSkip: ("clavicle" | "deltoid")[];
  strict: boolean;
  fbxPreset: FbxPreset;
  exportTarget?: ExportTarget;
  /** 촬영 구도: 카메라가 캐릭터 시선과 같은지(1인칭) 캐릭터를 마주 보는지(3인칭). */
  view: "first_person" | "third_person";
  /** 좌우 반전(셀피 거울 영상 등). auto 는 손 라벨 기준. */
  mirror: "auto" | "off" | "on";
  /** 기즈모로 돌린 손목 보정: 추적된 손목 회전 위에 월드 축으로 더하는 쿼터니언(x,y,z,w). */
  wristOffset: Quat4 | null;
  /** 손목 위치 보정(미터, 월드 축): 팔 IK 의 손목 목표에 더한다. 팔 추적이 켜져 있어야 반영된다. */
  wristShift: Vec3 | null;
  /** 손가락 구부림 "전체" 보정(도): 다섯 손가락 모두에 더한다. 양수는 쥐는 쪽, 음수는 펴는 쪽. */
  fingerCurl: number;
  /** 손가락별 구부림 보정(도). 한 손가락의 관절은 그 값 하나로 함께 구부러진다. 0 인 손가락은 없다. */
  fingerCurls: FingerCurls;
  fingerRanges: FingerRange[];
  linkedFingers: Finger[];
  fingerLock: boolean;
  fingerFree: FreeRange[];
}
const DEFAULTS: Settings = {
  start: 0,
  end: 0,
  side: "Right",
  fps: 60,
  smoothing: 0.2,
  gap: null,
  reference: null,
  selected: [...ROLES],
  swaps: [],
  anyHand: true,
  both: false,
  backend: "auto",
  outliers: 0.5,
  denoise: 0.4,
  gapLimit: DEFAULT_GAP_LIMIT_MS,
  composite: null,
  arm: { enabled: false, strength: 1 },
  armForearm: null,
  armSkip: [],
  strict: false,
  fbxPreset: "default",
  view: "first_person",
  mirror: "auto",
  wristOffset: null,
  wristShift: null,
  fingerCurl: 0,
  fingerCurls: {},
  fingerRanges: [],
  linkedFingers: [],
  fingerLock: false,
  fingerFree: [],
};
type ExportTarget = "blend" | "ue5" | "fbx" | "glb" | "axes";
const EXPORT_TARGETS: [ExportTarget, string][] = [["blend", "Blender 편집용 (.blend)"], ["ue5", "UE5 FBX"], ["fbx", "FBX (Y 위)"], ["glb", "GLB"], ["axes", "축·회전 JSON"]];
type Mode = "numeric" | "standard" | "mannequin" | "custom";
type TrackAttempt = { video: VideoMeta; start: number; end: number; backend: api.Backend; adoptSide: boolean; job?: JobInfo };
type ExportSnapshot = { clip: api.Clip; format: "glb" | "fbx" | "blend"; filename: string };
type ExportPreset = { name: string; settings: Pick<Settings, "fps" | "fbxPreset" | "smoothing" | "denoise" | "outliers" | "gap" | "gapLimit" | "strict" | "arm"> };
const EXPORT_PRESET_KEY = "handmotion.export-presets.v1";
const LAST_EXPORT_KEY = "handmotion.last-export.v1";
const WRIST_OFFSET_KEY = "handmotion.wrist-offsets.v1"; // 예전 형식(손목 회전만). 한 번 새 키로 옮기고 지운다.
const HAND_CORRECTION_KEY = "handmotion.hand-corrections.v1";

/** 영상마다 정한 손 보정(손목 회전·위치, 손가락 구부림)을 기억해 두었다가, 같은 영상을 다시 열면 그대로 반영한다. */
let sessionCorrections: Record<string, HandCorrections> | null = null; // 브라우저 저장이 막혔을 때 이번 세션에서만 쓰는 사본
function loadHandCorrections(): Record<string, HandCorrections> {
  try {
    const { all, migrate } = migrateLegacyCorrections(localStorage.getItem(WRIST_OFFSET_KEY), localStorage.getItem(HAND_CORRECTION_KEY));
    if (migrate) {
      // 예전 키는 한 번만 옮기고 지운다. 남겨 두면 "보정 모두 초기화" 뒤에 예전 값이 되살아난다.
      localStorage.setItem(HAND_CORRECTION_KEY, JSON.stringify(all));
      localStorage.removeItem(WRIST_OFFSET_KEY);
    }
    return sessionCorrections ?? all;
  } catch { return sessionCorrections ?? {}; }
}

/** 영상별 보정을 저장한다. 값이 모두 비면 그 영상 항목을 지운다. 브라우저가 쓰기를 거부하면 false(이번 세션에서만 유지). */
function storeHandCorrections(videoId: string, c: HandCorrections): boolean {
  const all = { ...loadHandCorrections() };
  if (c.rot || c.shift || c.curl || Object.keys(c.curls ?? {}).length || c.ranges?.length || c.linked?.length || c.lock || c.free?.length) all[videoId] = c;
  else delete all[videoId];
  try {
    localStorage.setItem(HAND_CORRECTION_KEY, JSON.stringify(all));
    sessionCorrections = null;
    return true;
  } catch {
    sessionCorrections = all;
    return false;
  }
}

function loadExportPresets(): ExportPreset[] {
  try {
    const data: unknown = JSON.parse(localStorage.getItem(EXPORT_PRESET_KEY) ?? "[]");
    return Array.isArray(data) ? data.filter((p) => typeof p?.name === "string" && p.settings?.arm && [24, 30, 60].includes(p.settings.fps)) : [];
  } catch { return []; }
}

function loadLastExport(): ExportSnapshot | null {
  try {
    const saved = JSON.parse(localStorage.getItem(LAST_EXPORT_KEY) ?? "null");
    return (saved?.format === "glb" || saved?.format === "fbx" || saved?.format === "blend") && typeof saved.filename === "string" && typeof saved.clip?.video === "string" ? saved : null;
  } catch { return null; }
}

const HAND_LINES = [
  [0, 1], [1, 2], [2, 3], [3, 4], [0, 5], [5, 6], [6, 7], [7, 8], [5, 9], [9, 10], [10, 11], [11, 12],
  [9, 13], [13, 14], [14, 15], [15, 16], [13, 17], [17, 18], [18, 19], [19, 20], [0, 17],
];
const FINGER_OF_POINT = (i: number) =>
  i === 0 ? "wrist" : ["thumb", "index", "middle", "ring", "pinky"][Math.floor((i - 1) / 4)];

/** 편집 중에는 임시 문자열만 유지하고 blur/Enter에서만 확정한다. */
function RangeEdgeInput({ label, edge, range, last, onCommit }: {
  label: string; edge: "start" | "end"; range: { start: number; end: number }; last: number;
  onCommit: (r: { start: number; end: number }) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const draftRef = useRef<string | null>(null);
  const set = (v: string | null) => { draftRef.current = v; setDraft(v); };
  const commit = () => {
    const t = draftRef.current;
    if (t === null) return; // Enter 뒤 이어지는 blur 등 중복 확정 방지
    set(null);
    const next = commitRangeText(edge, t, range, last);
    if (next.start !== range.start || next.end !== range.end) onCommit(next);
  };
  return (
    <label>{label}<input type="number" min={0} max={last} value={draft ?? String(range[edge])}
      onChange={(e) => set(e.target.value)} onBlur={commit}
      onKeyDown={(e) => { if (e.key === "Enter") commit(); else if (e.key === "Escape") set(null); }} /></label>
  );
}

function useHistory(initial: Settings) {
  const [h, setH] = useState({ past: [] as Settings[], present: initial, future: [] as Settings[] });
  const last = useRef({ key: "", at: 0 });
  const update = useCallback((patch: Partial<Settings>, key = "") => {
    setH((s) => {
      const now = Date.now();
      const coalesce = key !== "" && last.current.key === key && now - last.current.at < 900;
      last.current = { key, at: now };
      return {
        past: coalesce ? s.past : [...s.past.slice(-49), s.present],
        present: { ...s.present, ...patch },
        future: [],
      };
    });
  }, []);
  const undo = () =>
    setH((s) =>
      s.past.length ? { past: s.past.slice(0, -1), present: s.past[s.past.length - 1], future: [s.present, ...s.future] } : s,
    );
  const redo = () =>
    setH((s) =>
      s.future.length ? { past: [...s.past, s.present], present: s.future[0], future: s.future.slice(1) } : s,
    );
  const reset = (v: Settings) => setH({ past: [], present: v, future: [] });
  return { s: h.present, update, undo, redo, reset, canUndo: h.past.length > 0, canRedo: h.future.length > 0 };
}

const errText = describeError;

export function App() {
  const { s, update, undo: undoRaw, redo: redoRaw, reset, canUndo, canRedo } = useHistory(DEFAULTS);
  const [video, setVideo] = useState<VideoMeta | null>(null);
  const [videoError, setVideoError] = useState<string | null>(null);
  const [previewUnavailable, setPreviewUnavailable] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // 프로젝트 복원 같은 안내 배너는 몇 초 뒤 닫아 화면 높이를 돌려준다.
  useEffect(() => {
    if (!notice) return;
    const id = setTimeout(() => setNotice(null), 6000);
    return () => clearTimeout(id);
  }, [notice]);
  const [operationError, setOperationError] = useState<string | null>(null);
  const operationBusy = useRef(false);

  const [job, setJob] = useState<JobInfo | null>(null);
  const [trackError, setTrackError] = useState<string | null>(null);
  const [tracking, setTracking] = useState(false);
  const trackAttempt = useRef<TrackAttempt | null>(null);
  const retryAttempt = useRef<TrackAttempt | null>(null);
  const [rawSrc, setRawAll] = useState<{ start: number; end: number; backend: api.Backend; frames: RawFrame[] } | null>(null);
  const handModeFixed = useRef(false);
  const jobId = useRef<string | null>(null);

  const [mode, setMode] = useState<Mode>("standard");
  const [rig, setRig] = useState<RigInfo | null>(null);
  const [readyArms, setReadyArms] = useState<ArmResult[]>([]);
  const [mapping, setMapping] = useState<Record<string, number>>({});
  const [rigMeta, setRigMeta] = useState<api.RigMeta>({});
  const [caps, setCaps] = useState<Capabilities | null>(null);
  const [build, setBuild] = useState<api.BuildInfo | null>(null);
  const [report, setReport] = useState<ExportReport | null>(null);
  const [rigIssue, setRigIssue] = useState<Issue | null>(null);
  const [rigWarnings, setRigWarnings] = useState<Issue[]>([]);
  const [otherMap, setOtherMap] = useState<Record<string, number>>({});
  const [otherErrors, setOtherErrors] = useState<Record<string, string>>({});
  const [meshInfo, setMeshInfo] = useState<{ meshes: number; skinned: number } | null>(null);
  const [mapErrors, setMapErrors] = useState<Record<string, string>>({});
  const [locked, setLocked] = useState<string[]>([]);
  const [excluded, setExcluded] = useState<string[]>([]);
  const [rigError, setRigError] = useState<string | null>(null);
  const [nodeFilter, setNodeFilter] = useState("");
  const [activeRole, setActiveRole] = useState<string | null>(null);

  const [axes, setAxes] = useState<AxesResult | null>(null);
  /** 원본(무보정) 계산 결과: 어느 요청(key)에 대한 것인지 함께 두어, 설정이 바뀐 뒤 늦게 오거나 남아 있던 이전 결과를 쓰지 않는다. */
  const [rawResult, setRawResult] = useState<{ key: string; data: AxesResult } | null>(null);
  const [axesError, setAxesError] = useState<string | null>(null);
  const [axesPending, setAxesPending] = useState(false);
  const [compare, setCompare] = useState<"corrected" | "raw">("corrected");

  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [loop, setLoop] = useState(false);
  const [aiProvider, setAiProvider] = useState<api.AiProvider>(() => {
    try { const saved = localStorage.getItem("handmotion-ai-provider"); return api.AI_PROVIDERS.find(([v]) => v === saved)?.[0] ?? "codex"; } catch { return "codex"; }
  });
  const [speed, setSpeed] = useState(1);
  const [layers, setLayers] = useState(() => {
    // 관절 구 크기는 영상·프로젝트와 무관한 표시 설정이라 브라우저에도 기억한다(깨진 값은 자동 크기).
    let sizes = parseSphereSizes(null);
    try { sizes = parseSphereSizes(localStorage.getItem(SPHERE_KEY)); } catch { /* 저장소가 막힘 */ }
    return { video: true, joints: true, mesh: true, grid: true, cubes: true, meshOpacity: 1, sphereFingerMm: sizes.finger as number | null, sphereOtherMm: sizes.other as number | null, unitMpu: sizes.unit as number | null };
  });
  useEffect(() => {
    try { localStorage.setItem(SPHERE_KEY, JSON.stringify({ finger: layers.sphereFingerMm, other: layers.sphereOtherMm, unit: layers.unitMpu })); } catch { /* 이번 세션에서만 유지 */ }
  }, [layers.sphereFingerMm, layers.sphereOtherMm, layers.unitMpu]);
  const [fixedCam, setFixedCam] = useState(true);
  const [gizmoOn, setGizmoOn] = useState(false);
  const [gizmoMode, setGizmoMode] = useState<"rotate" | "translate">("rotate");
  /** 지금 화면에 보이는 계산 결과(axes)에 들어 있는 손목 보정. 아직 못 따라온 만큼을 화면에 임시로 얹는 데 쓴다. */
  const [axesOffset, setAxesOffset] = useState<Quat4 | null>(null);
  /** 실행 중인 서버가 모르는 손 보정 항목(예전 코드로 떠 있는 서버 프로세스). 있으면 보정은 화면에서 잠깐 보이다가 되돌아간다. */
  // 옛 서버 감지는 근거가 둘이다(스키마, 응답). 서로 덮어쓰지 않게 따로 두고 합쳐서 본다. 각각 가장 최신 응답만 채택한다.
  const [staleSchema, setStaleSchema] = useState<string[]>([]);
  const [staleReply, setStaleReply] = useState<string[]>([]);
  const staleServer = useMemo(() => [...new Set([...staleSchema, ...staleReply])], [staleSchema, staleReply]);
  // 없어도 편집은 되지만 미리보기가 근사가 되는 기능: 스키마(경로)로 한 번, 응답(finger_hinges)·미리보기 요청 실패로 다시 확인한다. 조용히 넘기지 않는다.
  const [softSchema, setSoftSchema] = useState<string[]>([]);
  const [softReply, setSoftReply] = useState<string[]>([]);
  const [previewFailure, setPreviewFailure] = useState<string | null>(null);
  const approxReasons = [...new Set([...softSchema, ...softReply, ...(previewFailure ? ["arm_preview"] : [])])];
  const staleReplyRef = useRef<string[]>([]);
  staleReplyRef.current = staleReply;
  const schemaSeq = useRef(0);
  /** 영상별 보정을 브라우저에 저장하지 못했는가(저장소가 막힘): 이번 세션에서만 유지된다. */
  const [storeOk, setStoreOk] = useState(true);
  const [autosaveFailed, setAutosaveFailed] = useState(false);
  /** 위치 보정이 팔이 닿는 한계에서 멈췄을 때: 요청한 값과 실제로 닿는 값(미터). */
  const [reachNote, setReachNote] = useState<{ asked: Vec3; applied: Vec3 } | null>(null);
  /** 지금 화면의 계산 결과에 들어 있는 위치 보정(아직 못 따라온 만큼을 임시로 보여 주는 데 쓴다). */
  const [axesShift, setAxesShift] = useState<Vec3 | null>(null);
  const [reachError, setReachError] = useState<{ next: Vec3; message: string } | null>(null);
  /** 이동 핸들을 끄는 동안 팔이 닿는 한계에 닿아 미리보기가 멈춰 있는가. */
  const [dragLimit, setDragLimit] = useState(false);
  const [viewNote, setViewNote] = useState<string | null>(null);
  const viewNoteTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** 영상 창(3D 위의 작은 창)이 놓일 모서리: 조작 핸들이 있는 손목과 겹치면 겹치지 않는 모서리로 옮긴다. */
  const [viewTick, setViewTick] = useState(0);
  const [insetCorner, setInsetCorner] = useState<"bl" | "br" | "tl" | "tr">("tr");
  const [axesCurls, setAxesCurls] = useState<Record<Finger, number>>(() => fingerTotals({}, 0));
  /** 서버에 연결하지 못해 결과 계산이 실패했을 때 몇 번째 재시도인지. 서버를 다시 시작하는 동안 3D 결과(와 보정)가 사라진 채 남지 않게 한다. */
  const [axesRetry, setAxesRetry] = useState(0);
  const [fov, setFov] = useState(FOV_DEFAULT);
  const [only3d, setOnly3d] = useState(false);
  const [showInput, setShowInput] = useState(true);
  const [showInspector, setShowInspector] = useState(true);
  const headerEl = useRef<HTMLElement>(null);
  // 서랍·고정 요소가 실제 헤더 높이를 기준으로 놓이게 하고, 창이 좁아져 서랍 폭 기준을 넘으면 열려 있던 서랍을 접는다.
  useEffect(() => {
    const apply = () => document.documentElement.style.setProperty("--header-h", `${headerEl.current?.offsetHeight ?? 46}px`);
    apply();
    const ro = new ResizeObserver(apply);
    if (headerEl.current) ro.observe(headerEl.current);
    let wide = window.innerWidth > 1400;
    const onResize = () => {
      const now = window.innerWidth > 1400;
      if (wide && !now) setShowInput(false);
      wide = now;
    };
    window.addEventListener("resize", onResize);
    return () => { ro.disconnect(); window.removeEventListener("resize", onResize); };
  }, []);
  const [trimWindow, setTrimWindow] = useState<{ start: number; end: number } | null>(null);
  const [projectId, setProjectId] = useState("project1");
  const [projects, setProjects] = useState<string[]>([]);
  const [exportPresets, setExportPresets] = useState(loadExportPresets);
  const [presetName, setPresetName] = useState("");
  const [lastExport, setLastExport] = useState(loadLastExport);

  const videoEl = useRef<HTMLVideoElement>(null);
  const overlay = useRef<HTMLCanvasElement>(null);
  const host3d = useRef<HTMLDivElement>(null);
  const viewer = useRef<Hand3D | null>(null);
  const rigReady = useRef<Promise<void>>(Promise.resolve());
  const [viewerReady, setViewerReady] = useState(false);
  const rowRefs = useRef<Record<string, HTMLTableRowElement | null>>({});
  const [exportOpen, setExportOpen] = useState(false);
  const exportRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!exportOpen) return;
    const away = (e: PointerEvent) => { if (!exportRef.current?.contains(e.target as Node)) setExportOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setExportOpen(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [exportOpen]);

  const times = useMemo(() => video?.times ?? [], [video]);
  const frame = video ? frameAt(times, time) : 0;
  const effMapping = useMemo(() => applyExclusions(mapping, excluded), [mapping, excluded]);
  const latestMapping = useRef<{ mapping: Record<string, number>; selected: string[]; other: Record<string, number> }>({ mapping: {}, selected: [], other: {} });
  const otherSide: Side = s.side === "Right" ? "Left" : "Right";
  const effOther = useMemo(() => (s.both ? applyExclusions(otherMap, excluded) : {}), [otherMap, excluded, s.both]);
  const selected = useMemo(() => s.selected.filter((r) => !excluded.includes(r)), [s.selected, excluded]);
  // 팔 추적이 가능한 리그: 상완과 전완(추천 포함)이 있고 손목이 매핑된 모델.
  const armCapable = useMemo(() => {
    const up = rigMeta.arm?.find((a) => a.role === "upperarm")?.id;
    const fore = rigMeta.arm?.find((a) => a.role === "forearm");
    return mode !== "numeric" && up != null && (fore?.id != null || fore?.suggested != null || s.armForearm != null) && "wrist" in effMapping;
  }, [rig, rigMeta.arm, mode, effMapping, s.armForearm]);
  const armOn = s.arm.enabled && armCapable && !s.composite;

  const rawAll = useMemo(() => {
    if (!rawSrc || rawSrc.backend !== s.backend) return null;
    if (s.both) return { ...rawSrc, frames: bothView(rawSrc.frames, s.swaps) };
    return s.anyHand ? { ...rawSrc, frames: followSingleHand(rawSrc.frames, s.side, s.swaps) } : rawSrc;
  }, [rawSrc, s.backend, s.anyHand, s.both, s.side, s.swaps]);
  const selRaw = useMemo(() => {
    if (!rawAll || !video || s.start < rawAll.start || s.end > rawAll.end) return null;
    return rawAll.frames.slice(s.start - rawAll.start, s.end - rawAll.start + 1);
  }, [rawAll, s.start, s.end, video]);
  // 양손 모드의 타임라인·통계는 두 손 중 하나라도 보이는 프레임을 검출로 본다(한 손 관측으로 합침).
  const gapRaw = useMemo(() => (selRaw && s.both ? unionView(selRaw) : selRaw), [selRaw, s.both]);
  const gapSide: Side = s.both ? "Right" : s.side;
  const gapSwaps = s.both ? [] : s.swaps;
  const gaps = useMemo(() => (gapRaw ? analyzeGaps(gapRaw, gapSide, gapSwaps, s.gapLimit) : []), [gapRaw, gapSide, gapSwaps, s.gapLimit]);
  const stats = useMemo(() => (gapRaw ? trackStats(gapRaw, gapSide, gapSwaps, s.gapLimit) : null), [gapRaw, gapSide, gapSwaps, s.gapLimit]);
  const status = useMemo(() => (gapRaw ? frameStatus(gapRaw, gapSide, gapSwaps, s.gapLimit) : null), [gapRaw, gapSide, gapSwaps, s.gapLimit]);
  const dropped = useMemo(() => (gapRaw ? droppedByHand(gapRaw, gapSide, gapSwaps) : null), [gapRaw, gapSide, gapSwaps]);
  const fallbackFrames = useMemo(() => selRaw?.filter((f) => f.hands.length && f.hands.every((h) => h.source?.startsWith("mediapipe-crop"))).length ?? 0, [selRaw]);

  const duration = video ? clipDuration(video, s.start, s.end) : 0;
  const relErrors = useMemo(
    () => relevantErrors(mapErrors, effMapping, selected, excluded),
    [mapErrors, effMapping, selected, excluded],
  );
  const diagnosis = rig ? diagnoseRig(rig) : "ok";
  const otherRelErrors = useMemo(() => (s.both ? relevantErrors(otherErrors, effOther, selected, excluded) : {}), [s.both, otherErrors, effOther, selected, excluded]);
  const otherReady = !s.both || mode === "numeric" || ("wrist" in effOther && selected.every((r) => r in effOther) && Object.keys(otherRelErrors).length === 0);
  const mappingOk =
    mode === "numeric" || (Object.keys(relErrors).length === 0 && selected.length > 0 && "wrist" in effMapping && otherReady);

  // ---------- 영상 가져오기 ----------
  const adoptVideo = (v: VideoMeta, settings?: Settings) => {
    cancelShiftWork(); // 이전 영상의 진행 중인 위치 확인·임시값이 새 영상에 저장되지 않게 한다
    if (jobId.current) void api.cancelJob(jobId.current).catch(() => undefined);
    trackAttempt.current = null;
    retryAttempt.current = null;
    handModeFixed.current = !!settings;
    jobId.current = null;
    setTracking(false);
    setTrackError(null);
    setTrimWindow(null);
    setVideo(v);
    if (window.innerWidth <= 1400) setShowInput(false); // 좁은 창에서는 가져온 뒤 입력 서랍을 닫아 3D 를 넓게 쓴다
    setRawAll(null);
    setJob(null);
    setAxes(null);
    setRawResult(null);
    setPlaying(false);
    setPreviewUnavailable(false);
    setTime(v.times[0] ?? 0);
    reset(
      settings ?? {
        ...DEFAULTS,
        arm: s.arm,
        armForearm: s.armForearm,
        armSkip: s.armSkip,
        wristOffset: loadHandCorrections()[v.id]?.rot ?? null,
        wristShift: loadHandCorrections()[v.id]?.shift ?? null,
        fingerCurl: loadHandCorrections()[v.id]?.curl ?? 0,
        fingerCurls: loadHandCorrections()[v.id]?.curls ?? {},
        fingerRanges: loadHandCorrections()[v.id]?.ranges ?? [],
        linkedFingers: loadHandCorrections()[v.id]?.linked ?? [],
        fingerLock: loadHandCorrections()[v.id]?.lock ?? false,
        fingerFree: loadHandCorrections()[v.id]?.free ?? [],
        end: Math.min(v.times.length - 1, Math.round(v.fps * 2) - 1),
      },
    );
  };
  const openVideo = async (file: File) => {
    setBusy("영상 분석 중 (프레임 시각 읽기)…");
    setVideoError(null);
    try {
      adoptVideo(await api.uploadVideo(file));
    } catch (e) {
      setVideoError(errText(e));
    } finally {
      setBusy(null);
    }
  };

  // ---------- 추적 ----------
  const runTrack = async (v: VideoMeta, start: number, end: number, backend: api.Backend = s.backend, adoptSide = true, resume?: JobInfo) => {
    if (trackAttempt.current) return;
    const attempt: TrackAttempt = { video: v, start, end, backend, adoptSide, job: resume };
    trackAttempt.current = attempt;
    retryAttempt.current = null;
    setTrackError(null);
    setTracking(true);
    try {
      let info = resume;
      if (resume) {
        try {
          info = await api.getJob(resume.id);
        } catch (e) {
          if (!(e instanceof api.ApiError && e.status === 404)) throw e;
          attempt.job = undefined;
          info = undefined;
        }
      }
      info ??= await api.startTrack(v.id, start, end, backend);
      if (trackAttempt.current !== attempt) {
        if (info.status === "running") void api.cancelJob(info.id).catch(() => undefined);
        return;
      }
      attempt.job = info;
      jobId.current = info.id;
      setJob(info);
      while (info.status === "running") {
        await new Promise((r) => setTimeout(r, 250));
        info = await api.getJob(info.id);
        if (trackAttempt.current !== attempt) return;
        attempt.job = info;
        setJob(info);
      }
      if (info.status === "error") throw new Error(info.error ?? "추적 중 오류");
      if (info.status === "cancelled") return;
      const frames = await api.getRaw(v.id, start, end, backend);
      if (trackAttempt.current !== attempt) return;
      setRawAll({ start, end, backend, frames });
      if (adoptSide && !handModeFixed.current) {
        handModeFixed.current = true;
        const sg = suggestHands(frames);
        if (sg.mode === "Both") {
          update({ both: true });
          setNotice(`영상에서 두 손이 함께 보이는 프레임이 ${sg.both}개 있어 손 모드를 양손으로 제안했습니다. 필요하면 오른손/왼손으로 바꾸세요.`);
        } else {
          if (sg.mode !== s.side) changeSide(sg.mode);
          if (s.both) update({ both: false });
          setNotice(`첫 분석의 영상 라벨에 따라 ${sg.mode === "Right" ? "오른손" : "왼손"} 모드를 선택했습니다. 원하는 출력 손으로 바꿀 수 있습니다.`);
        }
      }
    } catch (e) {
      if (trackAttempt.current === attempt) {
        if (attempt.job?.status === "error") attempt.job = undefined;
        retryAttempt.current = attempt;
        setJob(null);
        setTrackError(errText(e));
      }
    } finally {
      if (trackAttempt.current === attempt) {
        trackAttempt.current = null;
        jobId.current = null;
        setTracking(false);
      }
    }
  };
  const cancelTrack = async () => {
    if (jobId.current) await api.cancelJob(jobId.current).catch(() => undefined);
  };
  const retryTrack = () => {
    const failed = retryAttempt.current;
    if (failed) void runTrack(failed.video, failed.start, failed.end, failed.backend, failed.adoptSide, failed.job);
  };

  // ---------- 리그 · 매핑 ----------
  const remap = useCallback(async (rigId: string, m: Record<string, number>, l: string[], side: Side) => {
    try {
      const r = await api.mapRig(rigId, m, l, side);
      setMapping(r.mapping);
      setMapErrors(r.errors);
      setRigMeta({ arm: r.arm, ambiguous: r.ambiguous, structure: r.structure });
      setRigError(null);
    } catch (e) {
      setRigError(errText(e));
    }
  }, []);
  const adoptRig = useCallback(
    async (r: RigInfo, side: Side) => {
      setRig(r);
      setLocked([]);
      setExcluded([]);
      setRigIssue(null);
      setRigWarnings(r.validation?.warnings ?? []);
      setMapping(r.mapping);
      await remap(r.id, r.mapping, [], side);
      // 어깨부터 이어진 팔이 있는 리그는 팔 추적을 기본으로 켠다(끌 수 있음).
      const up = r.arm?.find((a) => a.role === "upperarm")?.id;
      const fore = r.arm?.find((a) => a.role === "forearm");
      update({
        arm: { enabled: up != null && (fore?.id != null || fore?.suggested != null), strength: 1, correctFromWrist: false },
        armForearm: null,
        armSkip: [],
      });
    },
    [remap, update],
  );
  // 프로젝트를 불러오기 전에 이 읽기가 끝나야 한다: 늦게 끝나면 불러온 매핑을 시작 모델의 오른손 매핑이 덮는다.
  const startLoad = useRef<Promise<void>>(Promise.resolve());
  const loadStartRig = useCallback(() => {
    // 시작 모델은 내장 UE 마네킹. 없거나 읽지 못하면 기본 손으로 연다.
    const standard = () => api.getRig("standard").then((r) => adoptRig(r, "Right"));
    startLoad.current = api.getCapabilities()
      .then(async (c) => {
        setCaps(c);
        if (!c.mannequin_available) return standard();
        try {
          await adoptRig(await api.getRig("mannequin"), "Right");
          setMode("mannequin");
        } catch {
          await standard();
        }
      })
      .catch(() => standard())
      .catch((e) => setRigError(errText(e)));
  }, [adoptRig]);
  useEffect(() => {
    loadStartRig();
    api.listProjects().then(setProjects).catch(() => undefined);
    api.getBuild().then(setBuild).catch(() => undefined);
    // 서버를 다시 시작했는지 확인하려고 창으로 돌아올 때마다 한 번 더 본다.
    const check = () => {
      const mine = ++schemaSeq.current;
      void api.getOpenApi().then((doc) => {
        if (!doc || mine !== schemaSeq.current) return; // 늦게 온 이전 확인은 버린다
        setSoftSchema(missingOptionalFeatures(doc));
        const missing = unsupportedCorrectionFields(doc);
        setStaleSchema(missing);
        if (!missing.length && staleReplyRef.current.length) {
          // 서버가 새 코드로 다시 떴다: 응답 기반 불일치를 풀고 같은 설정으로 다시 계산한다.
          setStaleReply([]);
          setAxesRetry((n) => n + 1);
        }
      });
    };
    check();
    window.addEventListener("focus", check);
    return () => window.removeEventListener("focus", check);
  }, [loadStartRig]);

  // ---------- 서버 연결이 끊기면 돌아올 때까지 다시 시도한다 ----------
  const [offline, setOffline] = useState(false);
  const [retries, setRetries] = useState(0);
  const [retryNow, setRetryNow] = useState(0);
  useEffect(() => api.onConnectionLost(() => setOffline(true)), []);
  const recover = useRef(() => {});
  useEffect(() => {
    if (!offline) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ping = async () => {
      setRetries((n) => n + 1);
      try {
        await api.getCapabilities();
        if (!live) return;
        setOffline(false);
        setRetries(0);
        recover.current();
      } catch {
        if (live) timer = setTimeout(ping, 2000);
      }
    };
    timer = setTimeout(ping, retryNow ? 0 : 1000);
    return () => { live = false; clearTimeout(timer); };
  }, [offline, retryNow]);
  const retryServer = () => { if (offline) setRetryNow((n) => n + 1); else setAxesRetry((n) => n + 1); };

  const openRig = async (file: File) => {
    setBusy(file.name.toLowerCase().endsWith(".fbx") ? "FBX 읽는 중… (Blender 변환)" : "모델 검사 중…");
    setRigIssue(null);
    try {
      await adoptRig(await api.uploadRig(file), s.side);
      setMode("custom");
      setRigError(null);
    } catch (e) {
      setRigError(errText(e));
      setRigIssue(e instanceof api.ApiError ? e.issue : null);
    } finally {
      setBusy(null);
    }
  };
  const chooseMode = async (m: Mode) => {
    const preset = m === "mannequin" ? "mannequin" : "standard";
    try {
      if (m !== "custom" && rig?.id !== preset) await adoptRig(await api.getRig(preset), s.side);
      setMode(m);
    } catch (e) {
      setRigError(errText(e));
    }
  };
  const replaceBone = (role: string, id: number) => {
    if (!rig) return;
    const l = locked.includes(role) ? locked : [...locked, role];
    setLocked(l);
    setExcluded((x) => x.filter((r) => r !== role));
    void remap(rig.id, { ...mapping, [role]: id }, l, s.side);
  };
  const toggleLock = (role: string) => {
    if (!rig) return;
    const l = locked.includes(role) ? locked.filter((r) => r !== role) : [...locked, role];
    setLocked(l);
    void remap(rig.id, mapping, l, s.side);
  };
  const excludeRole = (role: string) => {
    setExcluded((x) => [...x, role]);
    update({ selected: s.selected.filter((r) => r !== role) });
  };
  const includeRole = (role: string) => {
    setExcluded((x) => x.filter((r) => r !== role));
    if (rig) void remap(rig.id, mapping, locked, s.side);
  };
  const changeSide = (side: Side) => {
    update({ side });
    if (rig) void remap(rig.id, mapping, locked, side);
  };

  // 양손 모드: 반대쪽 손의 자동 매핑
  useEffect(() => {
    if (!s.both || !rig) return;
    let live = true;
    api.mapRig(rig.id, {}, [], otherSide).then((r) => {
      if (live) {
        setOtherMap(r.mapping);
        setOtherErrors(r.errors);
      }
    }).catch((e) => live && setRigError(errText(e)));
    return () => {
      live = false;
    };
  }, [s.both, rig, otherSide]);
  const setHandMode = (m: HandMode) => {
    handModeFixed.current = true;
    if (m === "Both") update({ both: true });
    else {
      update({ both: false });
      if (m !== s.side) changeSide(m);
    }
  };

  // ---------- 3D 뷰어 ----------
  useEffect(() => {
    const v = new Hand3D(host3d.current!);
    viewer.current = v;
    v.onPick = (role) => {
      setActiveRole(role);
      if (role) {
        const box = document.getElementById("mapping-details") as HTMLDetailsElement | null;
        if (box) box.open = true;
        rowRefs.current[role]?.scrollIntoView({ block: "nearest" });
      }
    };
    v.onCameraFree = () => setFixedCam(false); // 머리 시점에서 마우스를 쓰면 지금 구도 그대로 자유 카메라
    (window as unknown as { __hm3d?: Hand3D }).__hm3d = v; // 화면 반영값을 숫자로 확인하는 진단용
    setViewerReady(true);
    return () => v.dispose();
  }, []);
  useEffect(() => {
    if (!viewerReady || !rig) return;
    rigReady.current = viewer.current!
      .load(rig.url, rig.nodes, effMapping)
      .then(() => {
        setMeshInfo({ ...viewer.current!.meshInfo });
        // load() 는 시작할 때 받은 매핑(예: 오른손)으로 역할 표를 채우고 끝난다. 그 사이 화면이 이미 왼손 매핑을 넘겼다면
        // 옛 값이 이기므로(손가락 구 크기가 다른 손 기준이 된다), 끝나는 즉시 가장 최근 매핑을 다시 넣는다.
        const now = latestMapping.current;
        viewer.current?.setMapping(now.mapping, now.selected, now.other);
      })
      .catch((e) => setRigError("3D 모델을 불러오지 못했습니다: " + errText(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rig, viewerReady]);
  latestMapping.current = { mapping: effMapping, selected, other: effOther };
  useEffect(() => {
    viewer.current?.setMapping(effMapping, selected, effOther);
  }, [effMapping, effOther, selected, rig]);
  useEffect(() => viewer.current?.setHighlight(activeRole), [activeRole]);
  const offsetRef = useRef<Quat4 | null>(null);
  offsetRef.current = s.wristOffset ?? null;
  /** 사용자가 지금 원하는 위치 보정: 닿는 값을 확인하는 동안은 요청한 값, 그 밖에는 저장된 값. */
  const [shiftPreview, setShiftPreview] = useState<Vec3 | null | undefined>(undefined);
  const wantShift = shiftPreview !== undefined ? shiftPreview : (s.wristShift ?? null);
  const shiftRef = useRef<Vec3 | null>(null);
  shiftRef.current = wantShift;
  // 위치 보정을 확정한다: 값을 바로 반영해 화면에 임시로 보여 주고, 서버에서 팔이 실제로 닿는 값을 받아 그보다 크면 그 값으로 줄인다.
  // 닿는 한계를 넘는 값이 저장되면 되돌려도 한참 움직임이 없는 구간("죽은 구간")이 생기기 때문이다.
  const reachGate = useRef(makeGate());
  const reachToken = useRef(0);
  const reachBounds = useRef<{ ctx: string; min: Vec3; max: Vec3 } | null>(null);
  const prewarmed = useRef("");
  const reachCtrl = useRef<AbortController | null>(null);
  const ctxOf = (b: api.Clip | null) => (b ? JSON.stringify({ ...b, wrist_offset: undefined, wrist_shift: undefined, finger_curl: undefined, finger_curls: undefined }) : "");
  /**
   * 위치 확인과 관련된 모든 진행 중 작업·임시값·경고·캐시를 한 번에 폐기한다.
   * 영상·프로젝트를 바꿀 때, 실행 취소·다시 실행, 편집 설정 초기화, 서버 재검사 때 부른다. 폐기하지 않으면 늦게 온 응답이
   * 지금 열려 있는 다른 영상에 보정을 저장한다.
   */
  const cancelShiftWork = useCallback(() => {
    reachGate.current.invalidate();
    reachCtrl.current?.abort();
    reachCtrl.current = null;
    reachKnown.current = { ctx: "", shifts: [] };
    reachBounds.current = null;
    prewarmed.current = "";
    setShiftPreview(undefined);
    setReachNote(null);
    setReachError(null);
    setDragLimit(false);
    viewer.current?.setMoveLimits(null, null, null);
    previewGate.current.invalidate();
    previewCtrl.current?.abort();
    setExact(null);
    viewer.current?.setExactPose(null);
  }, []);
  const undo = () => { cancelShiftWork(); undoRaw(); };
  const redo = () => { cancelShiftWork(); redoRaw(); };
  const reachKnown = useRef<{ ctx: string; shifts: Vec3[] }>({ ctx: "", shifts: [] });
  const reachBody = useRef<() => api.Clip | null>(() => null);
  const armOnRef = useRef(false);
  armOnRef.current = armOn;
  /** extra: 같은 이력 한 단계로 함께 바꿀 다른 설정(예: "이 영상의 보정 모두 삭제"). */
  const commitShift = useCallback((next: Vec3 | null, recheck = false, extra?: Partial<Settings>) => {
    const token = recheck ? reachToken.current : (reachToken.current = reachGate.current.next());
    const body = reachBody.current();
    // 같은 (영상·구간·손·모델·팔 설정)에서 이미 팔이 닿는 것으로 확인된 값을 같은 방향으로 줄인 이동은 서버에 다시 묻지 않는다.
    const ctx = ctxOf(body);
    if (reachKnown.current.ctx !== ctx) reachKnown.current = { ctx, shifts: [] };
    const covered = !!next && reachCovered(reachKnown.current.shifts, next);
    const check = !!next && !!body && armOnRef.current && !covered;
    if (!recheck) {
      setReachNote(null);
      setReachError(null);
      reachCtrl.current?.abort();
      if (check) {
        setShiftPreview(next); // 화면에는 바로 보여 주고, 저장은 닿는 값을 확인한 뒤에 한다(계산을 두 번 하지 않으려고)
        if (extra) update(extra);
      } else {
        setShiftPreview(undefined);
        update({ wristShift: next, ...extra });
      }
    }
    if (!check) return;
    const ctrl = new AbortController();
    reachCtrl.current = ctrl;
    // 응답이 돌아왔을 때 세대와 (영상·구간·모델·팔 설정)이 그대로일 때만 저장한다.
    const stillCurrent = () => reachGate.current.valid(token) && ctxOf(reachBody.current()) === ctx;
    api.computeReach({ ...body, wrist_shift: next }, ctrl.signal).then((res) => {
      if (!stillCurrent()) return;
      if (recheck && !res.limited) return;
      const applied = (res.limited ? res.wrist_shift.map((v) => Math.round(v * 1000) / 1000) : next) as Vec3;
      reachKnown.current.shifts = [applied, ...reachKnown.current.shifts].slice(0, 12);
      update({ wristShift: applied.every((v) => v === 0) ? null : applied });
      setShiftPreview(undefined);
      if (res.limited) setReachNote({ asked: res.requested, applied });
    }).catch((e: unknown) => {
      if (ctrl.signal.aborted || !stillCurrent() || recheck) return;
      // 확인에 실패한 값을 조용히 저장하지 않는다: 미리보기를 거두고 오류와 다시 시도를 보여 준다.
      setShiftPreview(undefined);
      setReachError({ next, message: errText(e) });
    });
  }, [update]);
  // 서버가 이 표본 하나를 같은 풀이로 계산한 팔·손목 자세(약 0.1초): 끄는 동안과 놓은 뒤 전체 계산이 올 때까지 쓴다.
  const dragActive = useRef(false);
  const capTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const capCtrl = useRef<AbortController | null>(null);
  const previewGate = useRef(makeGate());
  const previewCtrl = useRef<AbortController | null>(null);
  const [exact, setExact] = useState<{ pose: NonNullable<Parameters<Hand3D["setExactPose"]>[0]>; frame: number; key: number[] | null } | null>(null);
  const frameIdxRef = useRef(0);
  const wristNodeRef = useRef<number | undefined>(undefined);
  const requestPreview = useCallback((over: { offset?: Quat4 | null; shift?: Vec3 | null }, key: number[] | null = null) => {
    const body = reachBody.current();
    if (!body || !armOnRef.current) return;
    const idx = frameIdxRef.current;
    const token = previewGate.current.next();
    previewCtrl.current?.abort();
    const ctrl = new AbortController();
    previewCtrl.current = ctrl;
    const clip: api.Clip & { frame: number } = { ...body, frame: idx };
    if (over.offset !== undefined) { if (over.offset) clip.wrist_offset = over.offset; else delete clip.wrist_offset; }
    if (over.shift !== undefined) { if (over.shift) clip.wrist_shift = over.shift; else delete clip.wrist_shift; }
    api.computeArmPreview(clip, ctrl.signal).then((res) => {
      // 늦게 온 응답은 버린다: 더 새 요청이 나갔거나, 영상·구간·모델 설정이 바뀌었거나, 표본이 바뀌었거나, 원본 보기이거나, 서버 결과가 이미 같은 값을 담았을 때.
      if (!previewGate.current.valid(token) || ctxOf(reachBody.current()) !== ctxOf(body) || compareRef.current === "raw") return;
      if ((res.frame ?? idx) !== frameIdxRef.current || (corrAppliedRef.current && !dragActive.current)) return;
      setPreviewFailure(null);
      if (!res.arm) return;
      const a = res.arm;
      const pose = {
        nodes: a.nodes.map((n, i) => ({ node: n.node, q: a.frames[0].q[i] })),
        ...(a.translation_node != null && a.frames[0].t ? { translation: { node: a.translation_node, t: a.frames[0].t } } : {}),
        ...(res.wrist && wristNodeRef.current != null ? { wrist: { node: wristNodeRef.current, q: res.wrist } } : {}),
      };
      setExact({ pose, frame: res.frame ?? idx, key });
      viewer.current?.setExactPose(pose, key);
    }).catch((e: unknown) => {
      if (ctrl.signal.aborted || !previewGate.current.valid(token)) return;
      if (e instanceof api.ApiError && e.status === 409) return; // 서버가 더 새 요청 때문에 이 계산을 그만두었다(오류가 아님)
      setPreviewFailure(e instanceof api.ApiError && e.status === 404 ? "서버에 /api/arm_preview 가 없습니다(예전 서버)" : errText(e));
    });
  }, []);
  const compareRef = useRef<"corrected" | "raw">("corrected");
  compareRef.current = compare;
  const corrAppliedRef = useRef(true);
  useEffect(() => {
    if (!viewer.current) return;
    viewer.current.onHeadBlocked = (reason) => {
      setViewNote(`${reason} 자유 카메라로 바꿨습니다.`);
      if (viewNoteTimer.current) clearTimeout(viewNoteTimer.current);
      viewNoteTimer.current = setTimeout(() => setViewNote(null), 7000);
    };
    viewer.current.onWristDragEnd = () => { capCtrl.current?.abort(); if (capTimer.current) clearTimeout(capTimer.current); dragActive.current = false; viewer.current?.setMoveCap(null); };
    viewer.current.onDragPreview = (info) => {
      if (info.kind === "rotate") requestPreview({ offset: composeTurn(info.q, offsetRef.current) }, [...info.q]);
      else {
        const total = addShift(shiftRef.current, info.delta);
        requestPreview({ shift: total }, [...info.delta]);
        // 잠깐 멈추면 서버에 이 방향의 실제 도달 이동을 물어, 그 안으로 미리보기를 더 정확히 제한한다.
        if (capTimer.current) clearTimeout(capTimer.current);
        capTimer.current = setTimeout(() => {
          const body = reachBody.current();
          if (!body || !total || !dragActive.current) return;
          capCtrl.current?.abort(); // 앞 확인은 서버 계산까지 멈춘다
          capCtrl.current = new AbortController();
          api.computeReach({ ...body, wrist_shift: total }, capCtrl.current.signal).then((res) => { if (dragActive.current) viewer.current?.setMoveCap(res.limited ? res.wrist_shift : null); }).catch(() => undefined);
        }, 150);
      }
    };
    viewer.current.onWristTurn = (turn) => { setTouched(true); setLastEdit("손목 회전"); update({ wristOffset: composeTurn(turn, offsetRef.current) }); };
    viewer.current.onMoveLimit = (hit) => setDragLimit(hit);
    viewer.current.onViewChange = () => setViewTick((t) => t + 1);
    viewer.current.onWristShift = (d) => { setTouched(true); setLastEdit("손목 이동"); commitShift(addShift(shiftRef.current, d)); };
    viewer.current.onWristDragStart = () => { // 재생 중에 돌리면 프레임이 바뀌며 돌린 모양이 사라지므로 멈춘다
      dragActive.current = true;
      setExact(null);
      viewer.current?.setExactPose(null);
      videoEl.current?.pause();
      setPlaying(false);
    };
  }, [viewerReady, update, commitShift, requestPreview]);
  useEffect(() => {
    if (video) setStoreOk(storeHandCorrections(video.id, { rot: s.wristOffset ?? null, shift: s.wristShift ?? null, curl: s.fingerCurl ?? 0, curls: s.fingerCurls ?? {}, ranges: s.fingerRanges ?? [], linked: s.linkedFingers ?? [], lock: s.fingerLock ?? false, free: s.fingerFree ?? [] }));
  }, [video, s.wristOffset, s.wristShift, s.fingerCurl, s.fingerCurls, s.fingerRanges, s.linkedFingers, s.fingerLock, s.fingerFree]);
  useEffect(
    () => {
      viewer.current?.setLayers({ mesh: layers.mesh, joints: layers.joints, grid: layers.grid, cubes: layers.cubes, meshOpacity: layers.meshOpacity, sphereFingerMm: layers.sphereFingerMm, sphereOtherMm: layers.sphereOtherMm, unitMpu: layers.unitMpu });
      const info = viewer.current?.sphereInfo();
      if (info) { setAutoSphereMm(info.autoMm); setUnitGuess(info.unit); }
    },
    [meshInfo, layers.mesh, layers.joints, layers.grid, layers.cubes, layers.meshOpacity, layers.sphereFingerMm, layers.sphereOtherMm, layers.unitMpu, rig, effMapping],
  );
  useEffect(() => viewer.current?.setCameraMode(fixedCam), [fixedCam]);
  useEffect(() => viewer.current?.setFov(fov), [fov]);

  // ---------- 결과 계산 (보정) ----------
  const clipBody = useCallback(
    (smoothing: number, gap: GapPolicy, withComposite = true, tuned = true): api.Clip | null => {
      if (!video || !rig) return null;
      return {
        video: video.id,
        start: s.start,
        end: s.end,
        side: s.side,
        fps: s.fps,
        rig: rig.id,
        mapping: s.both && s.side === "Left" ? effOther : effMapping,
        ...(s.both ? { both: true, mapping_left: s.side === "Left" ? effMapping : effOther } : {}),
        selected,
        smoothing,
        gap,
        backend: s.backend,
        outliers: tuned ? s.outliers : 0,
        denoise: tuned ? s.denoise : 0,
        gap_limit_ms: tuned ? s.gapLimit : 80,
        edge_hold: true,
        ...(s.reference != null ? { reference: s.reference } : {}),
        ...(s.swaps.length ? { swaps: s.swaps } : {}),
        ...(s.anyHand ? { any_hand: true } : {}),
        ...(withComposite && s.composite && mode !== "numeric" && !s.both ? { composite: s.composite } : {}),
        arm: {
          enabled: armOn,
          first_person: (s.view ?? "first_person") === "first_person",
          strength: s.arm.strength,
          correct_from_wrist: tuned && !!s.arm.correctFromWrist,
          ...(tuned && s.arm.elbow ? { elbow_deg: s.arm.elbow } : {}),
          ...(tuned && s.arm.elbowRanges?.length ? { elbow_ranges: s.arm.elbowRanges } : {}),
          ...(s.armForearm != null ? { forearm: s.armForearm } : {}),
          ...(s.armSkip.length ? { skip: s.armSkip } : {}),
        },
        ...(s.strict ? { strict: true } : {}),
        view: s.view ?? "first_person",
        ...((s.mirror ?? "auto") !== "auto" ? { mirror: s.mirror } : {}),
        // 손으로 정한 보정은 "원본(무보정)" 비교용 계산에는 넣지 않는다.
        ...(tuned && s.wristOffset ? { wrist_offset: s.wristOffset } : {}),
        ...(tuned && s.wristShift ? { wrist_shift: s.wristShift } : {}),
        ...(tuned && s.fingerCurl ? { finger_curl: s.fingerCurl } : {}),
        ...(tuned && Object.keys(s.fingerCurls ?? {}).length ? { finger_curls: s.fingerCurls } : {}),
        ...(tuned && s.fingerRanges?.length ? { finger_ranges: s.fingerRanges } : {}),
        ...(tuned && s.linkedFingers?.length ? { linked_fingers: s.linkedFingers } : {}),
        ...(s.fingerLock && !s.composite ? { finger_lock: true, ...(s.fingerFree?.length ? { finger_free: s.fingerFree } : {}) } : {}),
      };
    },
    [video, rig, s.view, s.mirror, s.wristOffset, s.wristShift, s.fingerCurl, s.fingerCurls, s.fingerRanges, s.linkedFingers, s.fingerLock, s.fingerFree, s.start, s.end, s.side, s.fps, s.reference, s.swaps, s.anyHand, s.both, s.backend, s.outliers, s.denoise, s.gapLimit, s.composite, s.strict, s.arm.strength, s.arm.correctFromWrist, s.arm.elbow, s.arm.elbowRanges, s.armForearm, s.armSkip, armOn, mode, effMapping, effOther, selected],
  );
  reachBody.current = () => clipBody(s.smoothing, s.gap);
  // 서버가 돌아온 뒤: 끊겨 있는 동안 실패한 것들을 같은 설정으로 다시 요청한다.
  recover.current = () => {
    setPreviewFailure(null);
    previewWarm.current = "";
    prewarmed.current = "";
    api.getCapabilities().then(setCaps).catch(() => undefined);
    api.listProjects().then(setProjects).catch(() => undefined);
    if (!rig) { setRigError(null); loadStartRig(); }
    if (reachError) commitShift(reachError.next);
    setAxesRetry((n) => n + 1);
  };
  const hasCurls = Object.keys(s.fingerCurls ?? {}).length > 0;
  const ready = !!selRaw && mappingOk && !!rig;
  useEffect(() => {
    if (!ready) {
      setAxes(null);
      setRawResult(null);
      setAxesPending(false);
      setAxesError(null);
      return;
    }
    setAxesPending(true);
    let live = true;
    const ctrl = new AbortController();
    let retry: ReturnType<typeof setTimeout> | undefined;
    const id = setTimeout(async () => {
      try {
        const body = clipBody(s.smoothing, s.gap)!;
        const a = await api.computeAxes(body, ctrl.signal);
        if (!live) return;
        const asked = ignoredCorrectionFields(body as unknown as Record<string, unknown>, a.settings);
        const sent = CORRECTION_FIELDS.some((f) => (body as unknown as Record<string, unknown>)[f] != null);
        if (sent) setStaleReply(asked); // 가장 최신 응답이 판정한다(빈 목록이면 해제)
        // 손가락 보정을 보냈는데 응답에 hinge·적용각이 없으면 이 서버는 손가락 미리보기를 정확히 할 수 없다.
        const fingersSent = !!body.finger_curl || Object.keys(body.finger_curls ?? {}).length > 0;
        setSoftReply(fingersSent && !a.finger_hinges ? ["finger_applied"] : []);
        setAxes(a);
        setAxesOffset((body.wrist_offset as Quat4 | undefined) ?? null);
        setAxesShift((body.wrist_shift as Vec3 | undefined) ?? null);
        setAxesCurls(fingerTotals(body.finger_curls, body.finger_curl ?? 0));
        setAxesError(null);
        setAxesPending(false);
      } catch (e) {
        if (live) {
          setAxes(null);
          setAxesError(errText(e));
          setAxesPending(false);
          // 연결 자체가 안 될 때(서버 재시작 중)는 서버가 돌아오는 대로 같은 설정으로 다시 계산한다.
          if (e instanceof api.ApiError && e.status === 0) retry = setTimeout(() => setAxesRetry((n) => n + 1), 2000);
        }
      }
    }, 300);
    return () => {
      live = false;
      ctrl.abort(); // 새 값이 나왔으니 앞 요청은 기다리지 않는다
      clearTimeout(id);
      clearTimeout(retry);
    };
  }, [ready, clipBody, s.smoothing, s.gap, s.outliers, s.denoise, s.gapLimit, axesRetry]);

  // 원본(무보정) 결과는 "원본" 보기를 켰을 때만 계산한다(보정 때마다 두 번째 계산을 하지 않는다).
  // 보정은 원본 요청에 들어가지 않으므로 보정을 바꿔도 다시 계산하지 않고, 영상·구간·손·모델 등이 바뀌면 키가 바뀌어 이전 결과는 쓰지 않는다.
  const rawKey = ready && compare === "raw" ? JSON.stringify(clipBody(0, null, false, false)) : "";
  useEffect(() => {
    if (!rawKey) return;
    let live = true;
    const ctrl = new AbortController();
    api.computeAxes(JSON.parse(rawKey) as api.Clip, ctrl.signal).then((data) => { if (live) setRawResult({ key: rawKey, data }); }).catch(() => undefined);
    return () => { live = false; ctrl.abort(); };
  }, [rawKey]);
  const rawAxes = rawResult && rawResult.key === rawKey ? rawResult.data : null;
  // 핵심 자세: 추출할 때의 설정과 지금 설정이 같을 때만 3D 화면에 씌운다.
  const [keyed, setKeyed] = useState<{ motion: KeyMotion; clipKey: string } | null>(null);
  const [keysOn, setKeysOn] = useState(true);
  const clipKey = useMemo(() => (ready ? JSON.stringify(clipBody(s.smoothing, s.gap)) : ""), [ready, clipBody, s.smoothing, s.gap]);
  const keyedAxes = useMemo(() => (axes && keyed && keysOn && keyed.clipKey === clipKey ? withKeys(axes, keyed.motion) : null), [axes, keyed, keysOn, clipKey]);
  const shown = compare === "raw" && rawAxes ? rawAxes : keyedAxes ?? axes;
  useEffect(() => {
    setReadyArms([]);
    if (!rig || !armOn || !s.arm.strength) return;
    let live = true;
    const active: Side[] = !video || s.both ? ["Right", "Left"] : [s.side];
    const right = s.side === "Right" ? effMapping : s.both ? effOther : undefined;
    const left = s.side === "Left" ? effMapping : s.both ? effOther : undefined;
    void api.getStance(rig.id, active, right, left)
      .then(({ arms }) => { if (live) setReadyArms(arms); })
      .catch(() => { if (live) setReadyArms([]); });
    return () => { live = false; };
  }, [rig, armOn, s.arm.strength, video, s.both, s.side, effMapping, effOther]);
  const axesIndex =
    video && shown
      ? Math.max(0, Math.min(shown.count - 1, Math.floor((time - (times[s.start] ?? 0)) * shown.fps + 1e-6)))
      : 0;
  // 추적 전에는 준비 자세, 추적 후에는 손 회전과 내린 반대쪽 팔을 함께 적용한다.
  const poseList = useMemo(() => {
    const staticArms = shown ? (shown.offhand ? [shown.offhand] : []) : readyArms;
    const idle = staticArms.map((info) => ({ rotations: null, mapping: {}, missing: false, arm: { info, frame: info.frames[0] } }));
    if (!shown) return idle;
    const per: AxesResult[] = s.both && shown.hands ? (Object.values(shown.hands) as AxesResult[]) : [shown];
    return [...per.map((one) => {
      let i = Math.max(0, Math.min(axesIndex, one.count - 1));
      const missing = one.frames[i]?.rotations == null;
      while (i > 0 && !one.frames[i]?.rotations) i--;
      return {
        rotations: one.frames[i]?.rotations ?? null,
        mapping: one.mapping ?? effMapping,
        missing,
        arm: armOn && one.arm ? { info: one.arm, frame: armFrameAt(one.arm, axesIndex) } : null,
      };
    }), ...idle];
  }, [shown, readyArms, axesIndex, s.both, effMapping, armOn]);
  const poseInfo = useMemo(() => ({ missing: poseList.some((p) => p.missing), has: poseList.some((p) => p.rotations || p.arm?.frame) }), [poseList]);
  const frameState = status && frame >= s.start && frame <= s.end ? status[frame - s.start] : 0;
  const meshHint =
    !meshInfo || mode === "numeric" || rig?.id === "standard"
      ? null
      : meshInfo.meshes === 0
        ? "이 모델에는 메시가 없어 본(화살표)만 보입니다. 본은 추적값대로 움직입니다."
        : meshInfo.skinned === 0
          ? "이 모델의 메시는 본에 연결(스킨)되어 있지 않아 메시는 움직이지 않고 본만 움직입니다."
          : !layers.mesh
            ? "‘캐릭터 메시’가 꺼져 있어 본(화살표)만 보입니다."
            : null;
  const notice3d = poseNotice(frameState) ?? (poseInfo.missing ? { text: "이 시점은 포즈가 없어 직전 포즈를 표시합니다", level: "bad" as const } : null);
  const comp = compare === "corrected" && !s.both ? axes?.composite : undefined;
  const compTime = comp && shown ? comp.insert + (shown.frames[axesIndex]?.time ?? 0) : 0;
  // 손목 회전 기즈모: 추적 결과가 있고 손목이 출력에 포함될 때만, 기존 애니메이션 합성 중에는 쓰지 않는다.
  // 손 보정 제어마다 같은 규칙: 막힌 이유가 있으면 그 이유를 옆에 보여 주고 제어를 잠근다.
  const corrWhy: string | null = s.composite || comp
    ? "기존 애니메이션과 합성 중에는 손 보정을 쓸 수 없습니다."
    : s.both
      ? "양손 모드에서는 손 보정을 쓸 수 없습니다(한 손만 선택하세요)."
      : !shown
        ? "분석 결과가 있어야 보정할 수 있습니다."
        : staleServer.length
          ? "서버가 예전 버전이라 잠겼습니다(위 경고 참고)."
          : compare === "raw"
            ? "원본(무보정) 보기는 읽기 전용입니다."
            : null;
  const rotWhy = corrWhy ?? (selected.includes("wrist") ? null : "손목이 출력에 포함되어야 합니다(본 매핑에서 손목 ‘적용’을 켜세요).");
  // 손가락은 손가락 관절이 하나라도 출력에 포함되어야 한다(손목만 선택했다면 서버가 손가락 보정을 적용할 곳이 없다).
  const fingerWhy = corrWhy ?? (selected.some((r) => r !== "wrist") ? null : "손가락 관절이 출력에 포함되어야 합니다(본 매핑에서 손가락 ‘적용’을 켜세요).");
  const gizmoWrist = gizmoOn && !rotWhy ? (effMapping.wrist ?? null) : null;
  // 팔 추적이 꺼지면 이동 기즈모는 쓸 수 없으므로(버튼도 비활성) 회전으로 돌아간다. 이동 모드가 남아 있으면 옮겨도 아무 일도 일어나지 않는다.
  const translateWhy = !armCapable
    ? "이 모델에 상완·전완 팔 본이 연결되어 있지 않아 쓸 수 없습니다(‘대상 선택’에서 UE 마네킹 같은 팔이 있는 모델을 고르세요)."
    : "이동하려면 팔 추적을 켜세요(아래 버튼, 또는 편집 패널 ‘팔·어깨 구조’).";
  const posWhy: string | null = rotWhy ?? (armOn ? null : translateWhy);
  /** 서버가 알려 준 제한 경고(손목 가동 범위·손가락 이름·팔 도달 범위)를 그대로 보여 준다. */
  const [touched, setTouched] = useState(false);
  const [lastEdit, setLastEdit] = useState<string | null>(null);
  const fingerLimits = parseFingerLimits(shown?.warnings);
  const wristLimit = (shown?.warnings ?? []).find((w) => w.includes("손목 가동 범위")) ?? null;
  const reachLimit = wantShift && armOn ? (shown?.warnings ?? []).find((w) => w.includes("도달 범위")) ?? null : null;
  // 지금 모델에서 실제로 쓰이는 구 크기(mm): 모델·메시·값이 바뀔 때 뷰어에서 읽는다.
  // 자동 크기만 뷰어(모델 크기·메시)에서 읽고, 사용자가 정한 값은 화면 상태에서 바로 쓴다(뷰어 갱신을 기다리면 한 박자 늦는다).
  const [autoSphereMm, setAutoSphereMm] = useState(0);
  const [unitGuess, setUnitGuess] = useState<UnitGuess | null>(null);
  const sphereInfo = { autoMm: autoSphereMm, fingerMm: layers.sphereFingerMm ?? autoSphereMm, otherMm: layers.sphereOtherMm ?? autoSphereMm };
  const [rightTab, setRightTab] = useState<"correction" | "keys" | "settings">("settings");
  const tabAutoDone = useRef(false);
  // 분석 결과가 처음 나오면 보정 탭을 앞에 보여 준다(그 뒤에는 사용자가 고른 탭을 유지한다).
  useEffect(() => { if (shown && !tabAutoDone.current) { tabAutoDone.current = true; setRightTab("correction"); } }, [shown]);
  const correctionCount = (s.wristOffset ? 1 : 0) + (wantShift ? 1 : 0) + (s.arm.elbow ? 1 : 0) + (s.arm.elbowRanges?.length ? 1 : 0) + (s.fingerRanges?.length ? 1 : 0) + (s.linkedFingers?.length ? 1 : 0) + (s.fingerLock ? 1 : 0) + FINGER_NAMES.filter((f) => effectiveCurl(s.fingerCurls, s.fingerCurl ?? 0, f) !== 0).length;
  // 요청 상태: 값을 바꾼 뒤 결과가 올 때까지의 시각(패널에 "계산 중 · N초 경과"를 보인다).
  const busyCorrection = (axesPending || shiftPreview !== undefined) && (touched || correctionCount > 0);
  const [pendingSince, setPendingSince] = useState<number | null>(null);
  useEffect(() => { setPendingSince((prev) => (busyCorrection ? prev ?? Date.now() : null)); }, [busyCorrection]);
  // 손가락 구부림 미리보기: 화면의 결과(axes)에 들어 있는 값과 지금 원하는 값의 차이만큼 관절을 먼저 돌린다.
  // 지금 화면에 쓰이는 표본(누락이면 직전 유효 표본): 서버가 그 표본에서 관절마다 실제로 더한 각(finger_applied)을 쓴다.
  const shownFrame = (() => {
    if (!axes) return null;
    let i = Math.max(0, Math.min(axesIndex, axes.count - 1));
    while (i > 0 && !axes.frames[i]?.rotations) i--;
    return axes.frames[i] ?? null;
  })();
  const fingerTurns = (shown && shown === axes && !corrWhy)
    ? fingerPreviewTurns(axes?.finger_hinges, fingerTotals(s.fingerCurls, s.fingerCurl ?? 0), axesCurls, shownFrame?.finger_applied)
        .flatMap((t) => (effMapping[t.role] != null ? [{ node: effMapping[t.role], axis: t.axis, want: t.want, applied: t.applied, limits: t.limits }] : []))
    : [];
  const fingerTurnKey = fingerTurns.map((t) => `${t.node}:${t.want.toFixed(3)}:${t.applied.toFixed(3)}`).join();
  useEffect(() => { if (!axesPending && shiftPreview === undefined) setTouched(false); }, [axesPending, shiftPreview]);
  // 이동 핸들을 켜는 순간 서버가 이 클립의 팔 계산 준비(손 자세 계산·기준 계산)를 미리 해 두게 한다. 첫 이동의 대기가 그만큼 줄어든다.
  useEffect(() => {
    const pane = document.querySelector<HTMLElement>(".stage .video-pane");
    const scr = gizmoWrist != null ? viewer.current?.wristScreen() : null;
    if (!pane || !scr) { if (!gizmoWrist) setInsetCorner("tr"); return; }
    const w = pane.offsetWidth, h = pane.offsetHeight, m = 8, reach = 130; // 핸들은 손목 중심에서 대략 130px 안에 있다
    const spots: Record<string, [number, number]> = { bl: [m, scr.h - h - m], br: [scr.w - w - m, scr.h - h - m], tl: [m, m], tr: [scr.w - w - m, m] };
    const gap = (c: string) => { // 손목 중심과 영상 창 사각형의 거리
      const [x, y] = spots[c];
      return Math.hypot(Math.max(x - scr.x, 0, scr.x - (x + w)), Math.max(y - scr.y, 0, scr.y - (y + h)));
    };
    const order = ["tr", "tl", "br", "bl"] as const; // 팔은 아래에서 올라오므로 위쪽부터
    const free = order.find((c) => gap(c) > reach);
    const next = free ?? order.reduce((a, c) => (gap(c) > gap(a) ? c : a), "tr" as (typeof order)[number]);
    setInsetCorner((cur) => (gap(cur) > reach ? cur : next)); // 지금 모서리가 비어 있으면 그대로 둔다
  }, [gizmoWrist, gizmoMode, poseList, only3d, fixedCam, layers.video, viewTick]);
  const moveReady = gizmoOn && gizmoMode === "translate" && !posWhy;
  // 이동 핸들을 켜면 팔이 닿는 범위를 축·방향별로 한 번 확인해 둔다(서버 준비를 겸한다). 끄는 동안의 미리보기는 이 범위 안에서만 움직인다.
  useEffect(() => {
    if (!moveReady) return;
    const body = reachBody.current();
    if (!body) return;
    const ctx = ctxOf(body);
    if (prewarmed.current === ctx) return;
    prewarmed.current = ctx;
    const ctrl = new AbortController();
    let finished = false;
    const lim = { ctx, min: [-1, -1, -1] as Vec3, max: [1, 1, 1] as Vec3 };
    (async () => {
      for (let axis = 0; axis < 3; axis++) {
        for (const sign of [1, -1]) {
          const req: Vec3 = [0, 0, 0];
          req[axis] = sign;
          const res = await api.computeReach({ ...body, wrist_shift: req }, ctrl.signal);
          if (ctxOf(reachBody.current()) !== ctx) return;
          (sign > 0 ? lim.max : lim.min)[axis] = res.wrist_shift[axis];
          reachBounds.current = { ctx, min: [...lim.min], max: [...lim.max] };
          viewer.current?.setMoveLimits(lim.min, lim.max, shiftRef.current);
        }
      }
      finished = true;
    })().catch(() => undefined).finally(() => { if (!finished && !ctrl.signal.aborted) prewarmed.current = ""; });
    return () => { ctrl.abort(); if (!finished) prewarmed.current = ""; };
  }, [moveReady, rig, video, s.side, s.start, s.end, s.arm, selRaw]);
  // 이미 저장되어 있던(예: 예전에 끌어 둔) 위치 보정이 팔 도달 범위를 넘으면, 값별로 한 번만 닿는 범위로 맞춘다.
  const reachChecked = useRef("");
  const outOfReach = armOn && !!s.wristShift && !axesPending && !!shown?.warnings?.some((w) => w.includes("도달 범위"));
  useEffect(() => {
    const key = outOfReach ? JSON.stringify(s.wristShift) : "";
    if (!key || reachChecked.current === key) return;
    reachChecked.current = key;
    commitShift(s.wristShift ?? null, true); // 이미 있는 값을 확인만 한다(알림을 지우거나 값을 다시 쓰지 않는다)
  }, [outOfReach, s.wristShift, commitShift]);
  const gizmoModeNow = gizmoMode === "translate" && !armOn ? "rotate" : gizmoMode;
  const [planeAssist, setPlaneAssist] = useState<"XY" | "YZ" | "XZ" | null>(null);
  const assistNow = gizmoOn && gizmoModeNow === "translate" ? planeAssist : null;
  useEffect(() => { void rigReady.current.then(() => viewer.current?.setPlaneAssist(assistNow)); }, [assistNow, gizmoWrist, rig]);
  useEffect(() => {
    void rigReady.current.then(() => viewer.current?.setWristGizmo(gizmoWrist, gizmoModeNow));
  }, [gizmoWrist, gizmoModeNow, rig]);
  // 서버 계산이 끝나기 전에도 방금 돌린 손목 보정이 화면에서 되돌아가지 않게, 결과에 아직 없는 만큼을 얹어 둔다.
  const pendingRot = shown && shown === axes ? pendingTurn(s.wristOffset ?? null, axesOffset) : null;
  const pendingKey = pendingRot ? pendingRot.map((v) => v.toFixed(6)).join() : "";
  const pendingMove: Vec3 | null =
    armOn && shown && shown === axes && wantShift
      ? (wantShift.map((v, i) => v - (axesShift?.[i] ?? 0)) as Vec3)
      : armOn && shown && shown === axes && axesShift
        ? (axesShift.map((v) => -v) as Vec3)
        : null;
  const pendingMoveKey = pendingMove ? pendingMove.map((v) => v.toFixed(4)).join() : "";
  // 서버 결과(axes)가 지금 원하는 회전·이동을 아직 담지 못했을 때만, 이 표본에 대한 정확한 미리보기를 쓴다.
  const sameVec = (a: readonly number[] | null | undefined, b: readonly number[] | null | undefined) =>
    (a ?? []).length === (b ?? []).length && (a ?? []).every((v, i) => Math.abs(v - (b as readonly number[])[i]) < 1e-9);
  const corrApplied = sameVec(s.wristOffset, axesOffset) && sameVec(wantShift, axesShift);
  corrAppliedRef.current = corrApplied;
  // 서버 결과가 지금 값을 담게 되면 아직 오지 않은 미리보기 응답은 모두 무효로 한다(토큰 폐기).
  useEffect(() => { if (corrApplied) previewGate.current.invalidate(); }, [corrApplied]);
  // 핸들을 켜면 서버가 이 클립의 팔 계산을 지금 보고 있는 표본까지 미리 준비하게 조용히 불러 둔다(이전 이력을 그 표본까지 풀어야 해서 첫 호출이 오래 걸린다).
  // 표본이 바뀌면(재생 위치 이동) 잠깐 기다렸다가 새 위치로 다시 준비한다: 가장 최근 위치만 남기고 앞선 요청은 취소한다.
  const previewWarm = useRef("");
  const curFrameIdx = axes ? Math.max(0, Math.min(axesIndex, axes.count - 1)) : 0;
  frameIdxRef.current = curFrameIdx;
  useEffect(() => {
    if (!gizmoOn || !armOn || !axes || dragActive.current) return;
    const body = reachBody.current();
    if (!body) return;
    const key = ctxOf(body) + "|" + curFrameIdx;
    if (previewWarm.current === key) return;
    const ctrl = new AbortController();
    const timer = setTimeout(() => {
      previewWarm.current = key;
      api.computeArmPreview({ ...body, frame: curFrameIdx }, ctrl.signal).catch((e: unknown) => {
        if (ctrl.signal.aborted) { if (previewWarm.current === key) previewWarm.current = ""; return; }
        previewWarm.current = "";
        if (e instanceof api.ApiError && e.status === 409) return;
        setPreviewFailure(e instanceof api.ApiError && e.status === 404 ? "서버에 /api/arm_preview 가 없습니다(예전 서버)" : errText(e));
      });
    }, previewWarm.current === "" ? 0 : 250);
    return () => { clearTimeout(timer); ctrl.abort(); };
  }, [gizmoOn, armOn, axes, rig, video, s.side, s.start, s.end, curFrameIdx]);
  wristNodeRef.current = effMapping.wrist;
  const exactForView = exact && shown === axes && armOn && exact.frame === curFrameIdx && (dragActive.current || !corrApplied) ? exact.pose : null;
  const exactKey = exactForView ? `${exact!.frame}:${exact!.pose.nodes[0]?.q.join(",")}:${exact!.pose.wrist?.q.join(",") ?? ""}` : "";
  // 놓은 뒤: 확정된 값(도달 한계로 줄었을 수도 있다)에 대한 정확한 자세를 다시 받아 둔다.
  useEffect(() => {
    if (!armOn || !axes || shown !== axes || corrApplied || dragActive.current || (!s.wristOffset && !wantShift && !axesOffset && !axesShift)) return;
    requestPreview({ offset: s.wristOffset ?? null, shift: wantShift ?? null });
  }, [armOn, axes, shown, corrApplied, s.wristOffset, wantShift, curFrameIdx, requestPreview]);
  useEffect(() => {
    void rigReady.current.then(() => {
      viewer.current?.setPendingWristTurn(effMapping.wrist ?? null, pendingRot);
      viewer.current?.setExactPose(exactForView, exact?.key ?? null);
      viewer.current?.setPendingWristShift(effMapping.wrist ?? null, pendingMove);
      viewer.current?.setMoveLimits(reachBounds.current?.min ?? null, reachBounds.current?.max ?? null, wantShift);
      viewer.current?.setPendingFingers(fingerTurns);
      if (comp) viewer.current?.setComposite(comp.animation, compTime, comp.tracks);
      else if (poseInfo.has) viewer.current?.setPoses(poseList);
      else viewer.current?.resetPose();
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [poseInfo, poseList, rig, comp, compTime, pendingKey, pendingMoveKey, fingerTurnKey, exactKey, effMapping.wrist]);

  // ---------- 재생 ----------
  useEffect(() => {
    const v = videoEl.current;
    if (!v || !video || previewUnavailable) return;
    let raf = 0;
    const tick = () => {
      raf = requestAnimationFrame(tick);
      if (loop && !v.paused && v.currentTime >= (times[s.end + 1] ?? video.duration) - 1e-3)
        v.currentTime = times[s.start];
      setTime(v.currentTime);
    };
    tick();
    return () => cancelAnimationFrame(raf);
  }, [video, loop, s.start, s.end, times, previewUnavailable]);
  useEffect(() => {
    if (!previewUnavailable || !video || !playing) return;
    const start = loop ? times[s.start] : 0;
    const end = loop ? (times[s.end + 1] ?? video.duration) : video.duration;
    let last = performance.now();
    let raf = 0;
    const tick = (now: number) => {
      const elapsed = Math.min(0.25, (now - last) / 1000) * speed;
      last = now;
      setTime((value) => {
        const next = Math.max(start, value) + elapsed;
        return loop && next >= end ? start + (next - start) % Math.max(end - start, 0.001) : Math.min(end, next);
      });
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [previewUnavailable, playing, video, loop, times, s.start, s.end, speed]);
  useEffect(() => {
    if (previewUnavailable && video && !loop && time >= video.duration) setPlaying(false);
  }, [previewUnavailable, video, loop, time]);
  useEffect(() => {
    if (videoEl.current) videoEl.current.playbackRate = speed;
  }, [speed, video]);
  const seek = useCallback(
    (f: number) => {
      if (!video) return;
      const c = Math.max(0, Math.min(video.times.length - 1, f));
      const gapToNext = (video.times[c + 1] ?? video.duration) - video.times[c];
      const t = video.times[c] + Math.min(1e-4, gapToNext / 2);
      if (videoEl.current && !previewUnavailable) videoEl.current.currentTime = t;
      setTime(t);
    },
    [video, previewUnavailable],
  );
  const togglePlay = () => {
    if (previewUnavailable && video) {
      if (!playing && (time >= video.duration || (loop && (frame < s.start || frame > s.end)))) seek(loop ? s.start : 0);
      setPlaying((value) => !value);
      return;
    }
    const v = videoEl.current;
    if (!v) return;
    if (v.paused) {
      if (loop && (frame < s.start || frame > s.end)) seek(s.start);
      void v.play().catch((e: unknown) => {
        if (v.error || (e instanceof DOMException && e.name === "NotSupportedError")) {
          setPreviewUnavailable(true);
          setPlaying(true);
        } else if (!(e instanceof DOMException && e.name === "AbortError")) {
          setOperationError("브라우저에서 원본 영상 재생을 시작할 수 없습니다.");
        }
      });
    } else v.pause();
  };

  // 영상 위 21점 표시
  useEffect(() => {
    const c = overlay.current;
    if (!c || !video) return;
    c.width = video.width;
    c.height = video.height;
    const g = c.getContext("2d")!;
    g.clearRect(0, 0, c.width, c.height);
    if (!layers.joints || !rawAll || frame < rawAll.start || frame > rawAll.end) return;
    const row = rawAll.frames[frame - rawAll.start];
    for (const h of row?.hands ?? []) {
      const main = s.both || h.side === s.side;
      const col = s.both && h.side === "Left" ? "#4f8ef7" : main ? "#10b89d" : "#9aa6b2";
      g.strokeStyle = col;
      g.lineWidth = Math.max(2, video.width / 400);
      for (const [a, b] of HAND_LINES) {
        g.beginPath();
        g.moveTo(h.image[a][0] * c.width, h.image[a][1] * c.height);
        g.lineTo(h.image[b][0] * c.width, h.image[b][1] * c.height);
        g.stroke();
      }
      h.image.forEach((p, i) => {
        const hot =
          main && activeRole && (FINGER_OF_POINT(i) === activeRole.slice(0, -1) || (i === 0 && activeRole === "wrist"));
        g.fillStyle = hot ? "#ff9a1a" : col;
        g.beginPath();
        g.arc(p[0] * c.width, p[1] * c.height, Math.max(3, video.width / 300) * (hot ? 1.6 : 1), 0, 7);
        g.fill();
      });
    }
  }, [frame, rawAll, layers.joints, s.side, s.both, video, activeRole]);

  // 키보드
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (document.querySelector("dialog[open]")) return;
      const t = e.target as HTMLElement;
      // Ctrl+Z / Shift+Ctrl+Z(Ctrl+Y): 글자를 입력하는 곳 밖에서만 편집 되돌리기
      if ((e.ctrlKey || e.metaKey) && !e.altKey && t instanceof HTMLElement && !t.isContentEditable && !t.closest("textarea, select, input:not([type=range]):not([type=checkbox]):not([type=button])")) {
        const k = e.key.toLowerCase();
        if (k === "z" && !e.shiftKey) { undo(); setLastEdit(null); e.preventDefault(); return; }
        if ((k === "z" && e.shiftKey) || k === "y") { redo(); e.preventDefault(); return; }
      }
      if (!video || !(t instanceof HTMLElement) || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || t.isContentEditable || t.closest("input, select, textarea, [role=tablist], [role=slider]")) return;
      if (e.key === " " && t.closest("button, summary, a, [role=button]")) return;
      const step = e.shiftKey ? 10 : 1;
      if (e.key === "i" || e.key === "I") update({ start: frame, end: Math.max(frame, s.end) });
      else if (e.key === "o" || e.key === "O") update({ end: frame, start: Math.min(frame, s.start) });
      else if (e.key === "ArrowLeft") seek(frame - step);
      else if (e.key === "ArrowRight") seek(frame + step);
      else if (e.key === " ") togglePlay();
      else if (e.key === "l" || e.key === "L") setLoop((x) => !x);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const jumpGap = (dir: 1 | -1) => {
    const list = gaps.map((g) => g.firstFrame);
    const target = dir > 0 ? list.find((f) => f > frame) : [...list].reverse().find((f) => f < frame);
    if (target != null) seek(target);
  };

  // ---------- 출력 ----------
  const stem = video ? `${safeProjectId(projectId) ?? "HandMotion"}_${rig?.id.slice(0, 9) ?? "standard"}_${video.id.slice(0, 8)}_${s.start}-${s.end}_${s.both ? "LR" : s.side === "Right" ? "R" : "L"}` : "";
  const glbBlockers: string[] = [];
  if (mode === "numeric") glbBlockers.push("수치 모드입니다. 애니메이션을 저장하려면 대상 리그를 선택하세요.");
  if (!selRaw) glbBlockers.push("선택한 구간을 먼저 분석하세요.");
  if (s.both && mode !== "numeric" && !otherReady)
    glbBlockers.push(`양손 모드: ${otherSide === "Right" ? "오른손" : "왼손"} 본이 모델에서 모두 연결되지 않았습니다. 이 모델에 그쪽 손이 없으면 ${s.side === "Right" ? "오른손" : "왼손"} 모드를 쓰세요.`);
  if (!mappingOk) glbBlockers.push("본 매핑 오류가 있어 리그 출력이 차단됩니다. 오류 행을 교체하거나 제외하세요.");
  if (stats?.unresolved && s.gap == null && s.strict)
    glbBlockers.push("엄격 모드: 남은 누락 구간의 처리 방식(이전 포즈 유지 · 기준 자세 혼합)을 먼저 확정하세요.");
  const anim = rig?.animations?.find((x) => x.index === s.composite?.animation);
  if (s.composite && mode !== "numeric" && anim && !compositeFits(s.composite.insert, duration, anim.duration))
    glbBlockers.push(`합성 구간(삽입 ${s.composite.insert}초 + 길이 ${duration.toFixed(3)}초)이 기존 애니메이션 길이 ${anim.duration.toFixed(3)}초를 넘습니다.`);
  // 옛 서버는 보정 항목을 모르고 버리므로, 그대로 저장하면 보정이 빠진 파일이 조용히 만들어진다.
  if (staleServer.length && (s.wristOffset || s.wristShift || s.fingerCurl || hasCurls))
    glbBlockers.push("실행 중인 서버가 손 보정을 지원하지 않는 예전 코드라 보정이 빠진 파일이 저장됩니다. 서버를 완전히 종료하고 start.cmd로 다시 시작하세요.");
  if (axesError) glbBlockers.push("결과 계산 오류: " + axesError);
  else if (tracking) glbBlockers.unshift("영상 분석 중입니다.");
  else if (selRaw && (axesPending || (!axes && mappingOk))) glbBlockers.unshift("현재 설정으로 모션을 계산하고 있습니다.");
  const busyGuard = async (label: string, fn: () => Promise<void>) => {
    if (operationBusy.current) return;
    operationBusy.current = true;
    setBusy(label);
    setNotice(null);
    setOperationError(null);
    try {
      await fn();
    } catch (e) {
      setOperationError(errText(e));
    } finally {
      operationBusy.current = false;
      setBusy(null);
    }
  };
  const exportRaw = () =>
    busyGuard("원본 관측 내보내는 중…", async () => {
      const frames = await api.getRaw(video!.id, s.start, s.end, s.backend);
      saveJson(
        { video: video!.id, start: s.start, end: s.end, space: { image: "normalized screen xyz", world: "hand-centered meters" }, frames },
        `${stem}_raw.json`,
      );
    });
  const exportAxes = () =>
    busyGuard("축·회전 JSON 만드는 중…", async () => {
      saveJson(await api.computeAxes(clipBody(s.smoothing, s.gap)!), `${stem}_${s.fps}fps_axes.json`);
    });
  const runExport = (snapshot: ExportSnapshot) =>
    busyGuard(snapshot.format === "fbx" ? "FBX 만드는 중… (Blender 변환)" : snapshot.format === "blend" ? "Blender 파일 만드는 중…" : "GLB 만드는 중…", async () => {
      setReport(null);
      const out = await (snapshot.format === "fbx" ? api.buildFbx : snapshot.format === "blend" ? api.buildBlend : api.buildGlb)(snapshot.clip);
      saveBlob(out.blob, snapshot.filename);
      setReport(out.report);
      setLastExport(snapshot);
      try { localStorage.setItem(LAST_EXPORT_KEY, JSON.stringify(snapshot)); } catch { /* The current session still retains the settings. */ }
      setNotice(`${snapshot.filename} 다운로드를 시작했습니다.`);
    });
  const exportMotion = (format: ExportSnapshot["format"], preset = s.fbxPreset) => {
    const clip = clipBody(s.smoothing, s.gap);
    if (!clip || glbBlockers.length || busy || (format !== "glb" && fbxBlocked)) return;
    const ue5 = format === "fbx" && preset === "ue5";
    void runExport({ format, clip: { ...clip, ...(format === "fbx" ? { fbx_preset: preset } : {}) }, filename: `${stem}_${s.fps}fps${ue5 ? "_ue5" : ""}.${format}` });
  };
  const fbxBlocked = caps ? !caps.blender.available : false;
  const target: ExportTarget = s.exportTarget ?? "blend";
  const targetBlocked = !!busy || (target === "axes" ? !axes : glbBlockers.length > 0 || (target !== "glb" && (!caps || fbxBlocked)));
  const exportTargetNow = () => {
    if (target === "axes") void exportAxes();
    else if (target === "ue5") exportMotion("fbx", "ue5");
    else exportMotion(target, "default");
  };
  const longestInterp = gaps.filter((g) => g.kind === "interp").reduce<(typeof gaps)[number] | null>((a, g) => (!a || g.ms > a.ms ? g : a), null);
  const ueExportHint = !caps ? "Blender 확인 중" : fbxBlocked ? "FBX는 Blender가 필요합니다." : glbBlockers[0] ?? `${duration.toFixed(2)}초`;
  const saveExportPreset = () => {
    const name = presetName.trim();
    if (!name) return;
    const { fps, fbxPreset, smoothing, denoise, outliers, gap, gapLimit, strict, arm } = s;
    const next = [...exportPresets.filter((preset) => preset.name !== name), { name, settings: { fps, fbxPreset, smoothing, denoise, outliers, gap, gapLimit, strict, arm } }];
    try {
      localStorage.setItem(EXPORT_PRESET_KEY, JSON.stringify(next));
      setExportPresets(next);
      setOperationError(null);
      setNotice(`출력 프리셋 ${name} 저장 완료`);
    } catch { setOperationError("이 브라우저에서 출력 프리셋을 저장할 수 없습니다."); }
  };

  // ---------- 프로젝트 ----------
  const projectState = () => ({
    version: 1,
    video: video?.id,
    settings: s,
    mode,
    rig: rig?.id,
    mapping,
    locked,
    excluded,
    tracked: rawAll ? { start: rawAll.start, end: rawAll.end } : null,
    ui: { layers, fixedCam, fov, only3d, loop, speed },
  });
  const pid = safeProjectId(projectId);
  const saveProj = () =>
    busyGuard("프로젝트 저장 중…", async () => {
      await api.saveProject(pid!, projectState());
      setProjects(await api.listProjects());
      setNotice(`프로젝트 "${pid}" 를 저장했습니다.`);
    });
  const [recent, setRecent] = useState<api.RecentWork[]>([]);
  useEffect(() => {
    if (!video) void api.getRecent().then(setRecent).catch(() => undefined);
  }, [video, offline]);
  const continueRecent = (id: string) => {
    const named = id.replace(/^auto-[0-9a-f]{12}-/, "");
    if (named !== "unnamed" && named !== "autosave") setProjectId(named);
    void loadProj(id);
  };
  const loadProj = (from: string = pid!) =>
    busyGuard("프로젝트 불러오는 중…", async () => {
      await startLoad.current;
      const p = (await api.loadProject(from)) as ReturnType<typeof projectState>;
      const { settings: saved, flat } = projectSettings(p as unknown as Record<string, unknown>);
      // 영상과 모델을 모두 읽은 뒤에 화면을 바꾼다: 모델 조회가 실패하면 새 영상에 이전 모델이 섞이지 않고 오류가 보인다.
      const v = await api.getVideo(p.video!);
      const r = await api.getRig(p.rig ?? "standard");
      // 보정 없이(또는 보정 기능 이전에) 저장한 프로젝트가 이 브라우저에 기억해 둔 영상별 보정을 지우지 않게 한다.
      const loaded = { ...DEFAULTS, ...saved, ...mergeHandCorrections(saved, loadHandCorrections()[v.id]) } as Settings;
      adoptVideo(v, loaded);
      const m = p.mapping ?? r.mapping;
      setMode(p.mode ?? (r.id === "standard" ? "standard" : r.id === "mannequin" ? "mannequin" : "custom"));
      setRig(r);
      setLocked(p.locked ?? []);
      setExcluded(p.excluded ?? []);
      try {
        const res = await api.mapRig(r.id, m, p.locked ?? [], loaded.side ?? "Right");
        setMapErrors(res.errors);
      } catch {
        /* 오류 표시는 다음 매핑 갱신에서 */
      }
      setMapping(m);
      if (p.ui) {
        const pl = p.ui.layers as typeof p.ui.layers & { sphereFingerMm?: unknown; sphereOtherMm?: unknown; unitMpu?: unknown };
        // 프로젝트에 값이 있으면 쓰고(범위 밖이면 맞춘다), 없으면 이 브라우저의 값을 유지한다.
        setLayers((cur) => ({ ...cur, ...p.ui.layers, grid: p.ui.layers.grid ?? true, cubes: p.ui.layers.cubes ?? true, meshOpacity: p.ui.layers.meshOpacity ?? 1,
          sphereFingerMm: pl.sphereFingerMm !== undefined ? clampSphereMm(pl.sphereFingerMm) : cur.sphereFingerMm,
          sphereOtherMm: pl.sphereOtherMm !== undefined ? clampSphereMm(pl.sphereOtherMm) : cur.sphereOtherMm,
          unitMpu: pl.unitMpu !== undefined ? parseUnit(pl.unitMpu) : cur.unitMpu }));
        setFixedCam(p.ui.fixedCam);
        setFov(p.ui.fov ?? FOV_DEFAULT);
        setOnly3d(p.ui.only3d ?? false);
        setLoop(p.ui.loop);
        setSpeed(p.ui.speed);
      }
      if (p.tracked) await runTrack(v, p.tracked.start, p.tracked.end, loaded.backend ?? "auto", false);
      setNotice(
        `프로젝트 "${from}" 를 복원했습니다: ${projectSummary(loaded)}. ${p.tracked ? "영상 재분석 없이 저장된 추적 캐시를 사용합니다." : "추적 결과는 저장되어 있지 않으니 ‘구간 분석’을 다시 실행하세요."}${flat ? " (clip.json 형식)" : ""}`,
      );
    });
  // 저장할 내용 전체를 비교한다: 시점·화각·속도처럼 설정 밖의 값만 바꿔도 자동 저장한다.
  const autosaveKey = video ? JSON.stringify(projectState()) : "";
  useEffect(() => {
    if (!video) return;
    const id = setTimeout(() => {
      api.saveProject(`auto-${video.id.slice(0, 12)}-${pid ?? "unnamed"}`.slice(0, 64), projectState()).then(() => setAutosaveFailed(false)).catch(() => setAutosaveFailed(true));
    }, 2000);
    return () => clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autosaveKey, offline]); // 연결이 돌아오면 실패한 저장을 다시 한다

  const videoErr = videoError ? explainVideoError(videoError) : null;
  const outSamples = video ? sampleCount(duration, s.fps) : 0;
  const nodesById = useMemo(() => new Map((rig?.nodes ?? []).map((n) => [n.id, n])), [rig]);
  useEffect(() => {
    if (s.composite && rig && !(rig.animations ?? []).some((x) => x.index === s.composite!.animation)) update({ composite: null });
  }, [rig, s.composite, update]);
  const needle = nodeFilter.trim().toLowerCase();
  const toggleSel = (role: string) =>
    update({
      selected: s.selected.includes(role)
        ? s.selected.filter((r) => r !== role)
        : ROLES.filter((r) => r === role || s.selected.includes(r)),
    });
  const presets: [string, Partial<Settings>][] = [
    ["무보정", { smoothing: 0, outliers: 0, denoise: 0 }],
    ["자연스러운 동작", { smoothing: 0.2, outliers: 0.5, denoise: 0.4 }],
    ["빠른 탭", { smoothing: 0.05, outliers: 0.3, denoise: 0.15 }],
    ["정밀 편집(보간 300ms)", { gapLimit: 300 }],
    ["1인칭 손가락 전용", { smoothing: 0.2, selected: ROLES.filter((r) => r !== "wrist"), arm: { ...s.arm, enabled: false } }],
  ];

  return (
    <div className={`app${showInput ? "" : " input-closed"}${showInspector ? "" : " inspector-closed"}`}>
      <header ref={headerEl}>
        <b className="logo">HandMotion Studio</b>
        <span className="spacer" />
        <input className="pid" value={projectId} onChange={(e) => setProjectId(e.target.value)} list="projlist" aria-label="프로젝트 이름" />
        <datalist id="projlist">{projects.map((p) => <option key={p} value={p} />)}</datalist>
        <button onClick={saveProj} disabled={!video || !pid}>프로젝트 저장</button>
        <button onClick={() => void loadProj()} disabled={!pid || !projects.includes(projectId)}>불러오기</button>
        <details className="menu" data-testid="app-menu">
          <summary aria-label="프로젝트 메뉴" title="편집 설정 초기화 · 앱 정보">⋯</summary>
          <div className="menu-body">
            <button
              onClick={() => video && (cancelShiftWork(), reset({ ...DEFAULTS, arm: s.arm, armForearm: s.armForearm, armSkip: s.armSkip, wristOffset: s.wristOffset, wristShift: s.wristShift, fingerCurl: s.fingerCurl, fingerCurls: s.fingerCurls, fingerRanges: s.fingerRanges, linkedFingers: s.linkedFingers, fingerLock: s.fingerLock, fingerFree: s.fingerFree, end: Math.min(video.times.length - 1, Math.round(video.fps * 2) - 1) }))}
              disabled={!video}
              title="편집 설정(범위·필터·출력 등)을 처음 값으로 되돌립니다. 팔 추적 설정과 이 영상의 손 보정은 그대로 둡니다."
            >
              편집 설정 초기화
            </button>
            <span className="muted">로컬 처리 · AI 분석을 보낼 때만 외부 전송</span>
            <span className="build mono" data-testid="build" hidden={build?.sha === "unknown"} title={build ? `실행 폴더 ${build.folder} · 추적 ${s.backend}` : ""}>
              {build ? `빌드 ${build.sha}${build.dirty ? "+수정" : ""}` : "빌드 확인 중…"}
            </span>
          </div>
        </details>
        <span className="spacer" />
        <button className="hdr-undo" onClick={undo} disabled={!canUndo}>실행 취소</button>
        <button className="hdr-undo" onClick={redo} disabled={!canRedo}>다시 실행</button>
        {autosaveFailed && <span className="warn" role="status" data-testid="autosave-failed">⚠ 자동 저장 실패: 프로젝트 저장을 직접 하세요</span>}
        <div className="export" ref={exportRef}>
          <button type="button" className="primary" data-testid="export-open" aria-haspopup="dialog" aria-expanded={exportOpen} disabled={!video} title={ueExportHint} onClick={() => setExportOpen((v) => !v)}>내보내기</button>
          <div className="export-body" role="dialog" aria-label="내보내기" hidden={!exportOpen}>
          <div className="row">
            <label>형식
          <select aria-label="내보내기 형식" data-testid="export-target" value={target} onChange={(e) => update({ exportTarget: e.target.value as ExportTarget })}>
            {EXPORT_TARGETS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
            </label>
            <label>출력 FPS
              <select value={s.fps} onChange={(e) => update({ fps: +e.target.value as Fps })}>
                <option value={24}>24fps</option><option value={30}>30fps</option><option value={60}>60fps</option>
              </select>
            </label>
          </div>
          <span className="muted" data-testid="export-readiness" role="status">{ueExportHint}</span>
          <div className="muted">
            원본 {video ? fpsText(video) : "—"} → 출력 {s.fps}fps
            {video && video.fps < s.fps - 0.5 && " · 출력률이 원본보다 높아 보간된 표본이 생길 수 있습니다"}
            {axes && axes.interpolated > 0 && ` · 실제 보간 표본 ${axes.interpolated}개`}
          </div>
          <button className="primary" data-testid="export-now" onClick={exportTargetNow} disabled={targetBlocked}>{target === "axes" ? "JSON 저장" : `${target === "ue5" ? "FBX" : target.toUpperCase()} 저장`} · {s.fps}fps</button>
          {longestInterp && <button type="button" data-testid="longest-interp" title="추정으로 채운 가장 긴 구간으로 이동" onClick={() => { setExportOpen(false); seek(longestInterp.firstFrame); }}>최장 보간 {Math.round(longestInterp.ms)}ms</button>}
          {axes?.warnings.map((w, i) => <div className="warn" key={i}>⚠ {w}</div>)}
          {axesError && <div className="error" role="alert">{axesError} <button type="button" className="mini" onClick={retryServer}>다시 시도</button></div>}
          <div className="col">
            <details className="more"><summary>진단 자료 (JSON)</summary>
              <div className="col">
                <button disabled={!video || !selRaw} onClick={exportRaw}>원본 관측 JSON 저장 (보정 없음)</button>
                <button disabled={!axes} onClick={exportAxes}>축·회전 JSON 저장</button>
              </div>
            </details>
            {fbxBlocked && <p className="warn">FBX 저장에는 <b>Blender 필요</b>: {caps?.blender.install}</p>}
            {target === "ue5" && caps?.blender.available && <p className="muted">FBX는 Blender {caps.blender.version ?? ""}로 변환합니다. 프레임율은 위 출력 FPS({s.fps}fps)입니다. 크기 단위는 FBX 단위 정보에 기록됩니다.</p>}
          </div>
          {glbBlockers.length > 1 && <ul className="muted blockers">{glbBlockers.slice(1).map((b) => <li key={b}>{b}</li>)}</ul>}
          <details>
            <summary>출력 프리셋과 마지막 내보내기</summary>
            <div className="col preset-panel">
              {exportPresets.length > 0 && <label>저장한 프리셋
                <select value="" onChange={(e) => {
                  const preset = exportPresets.find((p) => p.name === e.target.value);
                  if (preset) { update(preset.settings); setPresetName(preset.name); }
                }}>
                  <option value="" disabled>적용할 프리셋 선택</option>
                  {exportPresets.map(({ name }) => <option key={name} value={name}>{name}</option>)}
                </select>
              </label>}
              <div className="row wrap">
                <input aria-label="출력 프리셋 이름" value={presetName} maxLength={40} onChange={(e) => setPresetName(e.target.value)} placeholder="예: UE5 기본 모션" />
                <button disabled={!presetName.trim()} onClick={saveExportPreset}>{exportPresets.some(({ name }) => name === presetName.trim()) ? "프리셋 갱신" : "프리셋 저장"}</button>
              </div>
              {lastExport && <>
                <span className="muted mono last-export">{lastExport.filename}</span>
                <div className="row wrap">
                  <button disabled={!!busy || (lastExport.format !== "glb" && fbxBlocked)} onClick={() => runExport(lastExport)}>같은 설정으로 다시 저장</button>
                  <button onClick={() => saveJson(lastExport, `${lastExport.filename}.settings.json`)}>출력 설정 JSON</button>
                </div>
              </>}
            </div>
          </details>
          {report && (
            <div className="report" role="status">
              <b>저장한 파일 처리 내용</b>
              <ul>{reportLines(report).map((l, i) => <li key={i}>{l}</li>)}</ul>
              {report.warnings.length > 0 && <ul className="warn">{report.warnings.map((w, i) => <li key={i}>⚠ {w}</li>)}</ul>}
            </div>
          )}
          <p className="muted">저장 위치: 브라우저 다운로드 폴더(같은 이름은 브라우저가 번호를 붙임). 원본 영상과 모델은 수정하지 않습니다.</p>
          <details className="more"><summary>출력 상세</summary>
          <dl className="meta">
            <dt>원본 구간</dt><dd>{video ? `프레임 ${s.start}~${s.end} (${duration.toFixed(3)}초)` : "—"}</dd>
            <dt>원본 FPS</dt><dd>{video ? fpsText(video) : "—"}</dd>
            <dt>출력 FPS</dt><dd>{s.fps}fps · 표본 {outSamples}개</dd>
            <dt>손 적용 본</dt><dd>손당 {selected.length}개 ({selected.map(roleLabel).join(", ") || "없음"})</dd>
            <dt>손</dt><dd>{s.both ? "양손" : `${s.side === "Right" ? "오른손" : "왼손"}만 · 반대쪽 ${armOn ? "내림" : "기본 자세"}`}</dd>
            <dt>팔</dt><dd>{armOn ? `어깨부터 추적 · 강도 ${Math.round(s.arm.strength * 100)}% (추정)` : "정지 자세 유지"}</dd>
            <dt>리그</dt><dd>{mode === "numeric" ? "수치만" : mode === "mannequin" ? "UE 마네킹" : rig?.id === "standard" ? "기본 손" : "내 모델"}</dd>
            {s.composite && mode !== "numeric" && (<><dt>합성</dt><dd>{anim?.name || `애니메이션 ${s.composite.animation}`} · {s.composite.insert}초 지점</dd></>)}
            {axes && axes.interpolated > 0 && (<><dt>보간 표본</dt><dd>{axes.interpolated}개</dd></>)}
            <dt>파일명</dt><dd className="mono">{stem ? `${stem}_${s.fps}fps.*` : "—"}</dd>
            <dt>보정</dt><dd>부드럽게 {s.smoothing} · 떨림 {s.denoise} · 이상치 {s.outliers}</dd>
            <dt>누락</dt><dd>{s.gap === "hold" ? "직전 자세 유지" : s.gap === "rest" ? "기준 자세" : s.strict ? "엄격 검사" : "자동 처리"} · 보간 한도 {s.gapLimit}ms</dd>
          </dl>
          </details>
          </div>
        </div>
      </header>
      {offline && <div className="banner failure" role="alert" data-testid="offline-banner">
        <span>서버에 연결할 수 없습니다. 자동으로 다시 연결하는 중…{retries > 0 && ` (${retries}번째 시도)`} 계속되면 서버(start.cmd)가 켜져 있는지 확인하세요.</span>
        <button onClick={retryServer}>지금 다시 연결</button>
      </div>}
      {!offline && (busy || operationError || notice) && <div className={`banner ${operationError ? "failure" : busy ? "" : "ok"}`} role={operationError ? "alert" : "status"}>
        {busy ?? operationError ?? notice}
        {operationError && <button onClick={() => setOperationError(null)}>닫기</button>}
      </div>}

      <aside className="left" id="input-panel" aria-label="가져오기 및 분석" hidden={!showInput}>
        <section>
          <div className="panel-head"><h3>1 · 영상</h3><button type="button" className="drawer-close" aria-label="영상·모델 패널 닫기" onClick={() => setShowInput(false)}>×</button></div>
          <label className="drop">
            MP4 / MOV 영상 선택
            <input type="file" accept=".mp4,.mov,video/mp4,video/quicktime" hidden onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ""; if (file) void openVideo(file); }} />
          </label>
          {!video && recent.length > 0 && (
            <div className="col" data-testid="recent-work">
              <span className="muted">최근 작업 계속</span>
              {recent.map((r) => (
                <button key={r.id} type="button" disabled={!!busy} onClick={() => continueRecent(r.id)} title={r.id}>
                  {new Date(r.saved * 1000).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })} · {r.side === "Left" ? "왼손" : "오른손"}{r.start != null && ` · ${r.start}–${r.end}`} · {r.id.replace(/^auto-[0-9a-f]{12}-/, "")}
                </button>
              ))}
            </div>
          )}
          {videoErr && (
            <div className="error" role="alert">
              <b>영상을 디코딩하지 못했습니다.</b>
              <div>코덱: {videoErr.codec}</div>
              <div>실패 위치: {videoErr.position}</div>
              <div>원인: {videoErr.reason}</div>
              <div>{videoErr.guide}</div>
            </div>
          )}
          {video && (
            <details className="more"><summary>{video.duration.toFixed(1)}초 · 영상 정보</summary>
            <dl className="meta">
              <dt>크기</dt><dd>{video.width}×{video.height}</dd>
              <dt>길이</dt><dd>{video.duration.toFixed(3)}초 · {video.times.length}프레임</dd>
              <dt>원본 FPS</dt><dd>{fpsText(video)}</dd>
              <dt>코덱</dt><dd>{video.codec}</dd>
              <dt>서버 디코딩</dt><dd>✓ 가능</dd>
            </dl>
            </details>
          )}
          {video?.vfr && <p className="warn">⚠ 가변 프레임률 영상입니다. 프레임 번호가 아닌 디코더의 표시 시각을 사용합니다.</p>}
        </section>

        <section>
          <h3>2 · 손</h3>
          {video ? (
            <>
              <div className="seg" role="radiogroup" aria-label="손 선택">
                {(["Left", "Both", "Right"] as HandMode[]).map((x) => (
                  <button key={x} className={(x === "Both" ? s.both : !s.both && s.side === x) ? "on" : ""} onClick={() => setHandMode(x)}>{x === "Right" ? "오른손" : x === "Left" ? "왼손" : "양손"}</button>
                ))}
              </div>
              <p className="muted">
                {s.both
                  ? `두 손을 각각 추적합니다. 영상에 보이지 않는 쪽은 ${armOn ? "팔을 내립니다." : "리그 기본 자세를 유지합니다."}`
                  : `${s.side === "Right" ? "오른손" : "왼손"}만 추적합니다. 반대쪽은 ${armOn ? "팔을 내립니다." : "리그 기본 자세를 유지합니다."}`}
              </p>
              {s.both && (
                <div className="seg" aria-label="매핑 편집 대상">
                  {(["Left", "Right"] as Side[]).map((x) => (
                    <button key={x} className={s.side === x ? "on" : ""} onClick={() => changeSide(x)}>본 매핑 편집: {x === "Right" ? "오른손" : "왼손"}</button>
                  ))}
                </div>
              )}
            </>
          ) : (
            <p className="muted">영상을 먼저 가져오세요.</p>
          )}
        </section>

        <section>
          <h3>3 · 모델</h3>
          <div className="seg" role="radiogroup" aria-label="대상 모드">
            <button className={mode === "numeric" ? "on" : ""} onClick={() => chooseMode("numeric")}>수치만 받기</button>
            <button className={mode === "standard" ? "on" : ""} onClick={() => chooseMode("standard")}>기본 손</button>
            {caps?.mannequin_available && <button className={mode === "mannequin" ? "on" : ""} onClick={() => chooseMode("mannequin")}>UE 마네킹</button>}
            {mode === "custom" && <span className="target-current">내 모델</span>}
          </div>
          <label className="drop small">
            내 GLB / FBX 모델 불러오기
            <input type="file" accept=".glb,.fbx" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void openRig(f); }} />
          </label>
          {caps && !caps.blender.available && (
            <p className="warn" role="note">FBX 읽기·쓰기에는 <b>Blender 필요</b> — 이 PC에서 찾지 못했습니다. {caps.blender.install} GLB는 Blender 없이 사용할 수 있습니다.</p>
          )}
          {rigError && (
            <div className="error" role="alert">
              {rigError}
              {rigIssue && fallbackActions(rigIssue).length > 0 && (
                <div className="row wrap">
                  {fallbackActions(rigIssue).includes("standard") && <button onClick={() => { setRigError(null); setRigIssue(null); void chooseMode("standard"); }}>기본 손 사용</button>}
                  {fallbackActions(rigIssue).includes("numeric") && <button onClick={() => { setRigError(null); setRigIssue(null); void chooseMode("numeric"); }}>수치 모드(JSON)로 계속</button>}
                </div>
              )}
            </div>
          )}
          {rigWarnings.length > 0 && rig?.id !== "standard" && (
            <ul className="warn issues">
              {rigWarnings.map((w) => (
                <li key={w.code}>
                  ⚠ {w.message} <span className="muted">{w.fix}</span>
                  {w.fallback === "exclude" && Array.isArray(w.data?.exclude) && rolesOnNodes(effMapping, w.data.exclude as number[]).length > 0 && (
                    <button onClick={() => rolesOnNodes(effMapping, w.data!.exclude as number[]).forEach(excludeRole)}>중복 본 자동 제외</button>
                  )}
                </li>
              ))}
            </ul>
          )}
          {rig?.source === "fbx" && <p className="muted">FBX를 Blender로 읽어 본 계층을 그대로 가져왔습니다. 이후 매핑·출력은 GLB와 같습니다.</p>}
          {mode === "custom" && diagnosis === "no-bones" && (
            <div className="error" role="alert">
              이 모델에는 본(리그)이 없습니다. 본이 없는 메시는 매핑할 수 없습니다. 수치 모드 또는 기본 손을 선택하세요.
              <div className="row">
                <button onClick={() => chooseMode("numeric")}>수치 모드로 전환</button>
                <button onClick={() => chooseMode("standard")}>기본 손 사용</button>
              </div>
            </div>
          )}
          {mode === "custom" && diagnosis === "no-candidates" && (
            <p className="warn">⚠ 손 본 후보를 자동으로 찾지 못했습니다. 오른쪽 표에서 본을 직접 지정하거나 수치 모드를 사용하세요.</p>
          )}
          {mode === "numeric" && <p className="muted">매핑 없이 관절 회전·축 수치(JSON)만 내보냅니다.</p>}
        </section>

        {mode !== "numeric" && (
          <section>
            <details className="more" id="mapping-details" open={Object.keys(relErrors).length > 0 || (mode === "custom" && diagnosis !== null) || undefined}>
            <summary>본 매핑 · {Object.keys(relErrors).length ? `오류 ${Object.keys(relErrors).length}개` : "확인·교체"}</summary>
            {Object.keys(relErrors).length > 0 && (
              <p className="warn">⚠ 오류 {Object.keys(relErrors).length}개 — 해당 행에서 교체하거나 제외하세요. 리그 출력이 차단됩니다.</p>
            )}
            <input placeholder="본 이름·경로 검색" value={nodeFilter} onChange={(e) => setNodeFilter(e.target.value)} />
            <table className="map">
              <thead><tr><th>적용</th><th>소스</th><th>대상 본</th><th>상태</th><th /></tr></thead>
              <tbody>
                {ROLES.map((role) => {
                  const isEx = excluded.includes(role);
                  const err = relErrors[role];
                  const id = effMapping[role];
                  const options = (rig?.nodes ?? []).filter((n) => n.id === id || !needle || (n.name + n.path).toLowerCase().includes(needle));
                  return (
                    <tr key={role} ref={(el) => { rowRefs.current[role] = el; }} className={(activeRole === role ? "active " : "") + (err ? "err" : "")} onClick={() => setActiveRole(role)}>
                      <td><input type="checkbox" disabled={isEx} checked={s.selected.includes(role) && !isEx} onChange={() => toggleSel(role)} aria-label={`${roleLabel(role)} 적용`} /></td>
                      <td>{roleLabel(role)}</td>
                      <td>
                        {isEx ? <span className="muted">제외됨</span> : (
                          <select value={id ?? ""} onChange={(e) => replaceBone(role, +e.target.value)} title={id != null ? nodesById.get(id)?.path : ""}>
                            <option value="" disabled>미연결</option>
                            {options.map((n) => <option key={n.id} value={n.id}>{n.name} — {n.path}</option>)}
                          </select>
                        )}
                      </td>
                      <td className="st">
                        {isEx ? "– 제외" : err ? <span className="bad" title={translateMapError(err)}>⚠ 오류</span> : id != null ? <span className="good">✓ 정상</span> : rigMeta.ambiguous?.[role] ? <span className="bad" title={rigMeta.ambiguous[role].map((n) => nodesById.get(n)?.path).join("\n")}>⚠ 모호 · 후보 {rigMeta.ambiguous[role].length}개</span> : <span className="muted">– 미연결</span>}
                      </td>
                      <td className="act">
                        <button className={locked.includes(role) ? "on" : ""} title="잠금: 자동 매핑을 다시 해도 유지" onClick={(e) => { e.stopPropagation(); toggleLock(role); }}>{locked.includes(role) ? "잠김" : "잠금"}</button>
                        {role !== "wrist" && (isEx
                          ? <button onClick={(e) => { e.stopPropagation(); includeRole(role); }}>포함</button>
                          : <button onClick={(e) => { e.stopPropagation(); excludeRole(role); }}>제외</button>)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {Object.entries(relErrors).map(([role, msg]) => (
              <div className="error" key={role}><b>{roleLabel(role)}</b>: {translateMapError(msg)}</div>
            ))}
            <p className="muted">본을 직접 교체하면 그 행은 자동으로 잠깁니다. 3D 뷰의 관절 점을 클릭하면 해당 행이 강조됩니다.</p>
            {rigMeta.arm && (
              <div className="armchain">
                <h4>팔·어깨 구조</h4>
                <p className="muted">{structureText(rigMeta.structure, rigMeta.arm.some((a) => a.candidates.length > 0))}</p>
                {rigMeta.structure?.wrist_path && <p className="muted">손목 경로: {rigMeta.structure.wrist_path}</p>}
                <table className="map">
                  <thead><tr><th>역할</th><th>본</th><th>상태</th><th /></tr></thead>
                  <tbody>
                    {rigMeta.arm.map((a) => {
                      const skippable = a.role === "clavicle" || a.role === "deltoid";
                      const off = skippable && s.armSkip.includes(a.role as "clavicle" | "deltoid");
                      const id = a.role === "forearm" ? (s.armForearm ?? a.id ?? a.suggested ?? undefined) : (a.id ?? undefined);
                      return (
                        <tr key={a.role}>
                          <td>{armLabel(a.role)}</td>
                          <td>
                            {off ? <span className="muted">제외됨</span> : a.role === "forearm" && a.candidates.length > 1 ? (
                              <select value={id ?? ""} onChange={(e) => update({ armForearm: +e.target.value })} title="팔꿈치에서 굽는 전완 본">
                                <option value="" disabled>선택</option>
                                {a.candidates.map((n) => (
                                  <option key={n} value={n}>{nodesById.get(n)?.path}{n === a.suggested ? " (추천: 상완 아래)" : n === rigMeta.structure?.wrist_parent ? " (손 가지)" : ""}</option>
                                ))}
                              </select>
                            ) : <span className="mono">{id != null ? nodesById.get(id)?.name : "—"}</span>}
                          </td>
                          <td className="st">
                            {off ? "– 제외" : id != null ? <span className="good">✓ {armOn ? "움직임" : "연결됨"}</span> : <span className="muted">– 없음</span>}
                          </td>
                          <td className="act">
                            {skippable && a.candidates.length > 0 && (
                              <button onClick={() => update({ armSkip: off ? s.armSkip.filter((r) => r !== a.role) : [...s.armSkip, a.role as "clavicle" | "deltoid"] })}>{off ? "포함" : "제외"}</button>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                {rigMeta.arm.find((a) => a.role === "forearm")?.candidates.length! > 1 && (
                  <p className="muted">전완 후보가 둘입니다. 상완 아래의 본이 팔꿈치를 굽히고, 나머지(.001)는 손 가지로 손목 위치를 따라갑니다. 선택은 프로젝트에 저장되고 출력에 쓰입니다.</p>
                )}
                <label>
                  <input type="checkbox" checked={s.arm.enabled} disabled={!armCapable} onChange={(e) => update({ arm: { ...s.arm, enabled: e.target.checked } })} />{" "}
                  팔을 앞으로 뻗은 자세에서 손목 움직임 따라가기 <b className="est">추정</b>
                </label>
                {!armCapable && <p className="warn">⚠ 상완·전완·손목 본이 모두 연결되어야 팔을 움직일 수 있습니다. 지금은 손가락만 출력하고 팔은 정지 자세를 유지합니다.</p>}
                {s.composite && armCapable && <p className="warn">⚠ 기존 애니메이션과 합성 중에는 팔 추적을 쓰지 않습니다.</p>}
                <label className="slider">팔 이동 반영 강도 {Math.round(s.arm.strength * 100)}%
                  <input type="range" min={0} max={100} step={5} value={Math.round(s.arm.strength * 100)} disabled={!s.arm.enabled || !armCapable} onChange={(e) => update({ arm: { ...s.arm, strength: +e.target.value / 100 } }, "arm")} onDoubleClick={() => update({ arm: { ...s.arm, strength: DEFAULTS.arm.strength } }, "arm")} />
                </label>
                <label>
                  <input type="checkbox" checked={!!s.arm.correctFromWrist} disabled={!armOn || !selected.includes("wrist") || s.arm.strength === 0} onChange={(e) => update({ arm: { ...s.arm, correctFromWrist: e.target.checked } })} />{" "}
                  손 각도로 팔꿈치·손목 보정
                </label>
                <p className="muted">{ARM_ESTIMATE_NOTE}</p>
                <p className="muted">끄면(또는 0%) 팔·어깨는 정지 자세를 유지하고 손가락만 출력합니다.</p>
              </div>
            )}
          <div className="fingers">
            <b>적용할 본</b>
            {Object.entries(FINGER_KO).map(([f, ko]) => (
              <div key={f}>
                {ko}
                {[1, 2, 3].map((n) => (
                  <label key={n}><input type="checkbox" disabled={excluded.includes(f + n)} checked={selected.includes(f + n)} onChange={() => toggleSel(f + n)} />{n}</label>
                ))}
              </div>
            ))}
            <label><input type="checkbox" checked={s.selected.includes("wrist")} onChange={() => toggleSel("wrist")} /> 손목 회전 포함</label>
            <p className="muted">선택하지 않은 본은 기존 애니메이션을 그대로 둡니다.</p>
          </div>
            </details>
          </section>
        )}

        <section>
          <details className="more" id="camera-details">
            <summary>구도·반전 · {(s.view ?? "first_person") === "first_person" ? "1인칭" : "3인칭"} · {(s.mirror ?? "auto") === "auto" ? "자동" : s.mirror === "on" ? "켬" : "끔"}</summary>
              <label>카메라 구도{" "}
                <select id="camera-view" value={s.view ?? "first_person"} onChange={(e) => update({ view: e.target.value as Settings["view"] })} aria-label="카메라 구도">
                  <option value="first_person">1인칭 (카메라가 캐릭터 시선)</option>
                  <option value="third_person">3인칭 (카메라가 캐릭터를 마주 봄)</option>
                </select>
              </label>
              <label>좌우 반전{" "}
                <select value={s.mirror ?? "auto"} onChange={(e) => update({ mirror: e.target.value as Settings["mirror"] })} aria-label="좌우 반전">
                  <option value="auto">자동 (손 라벨 기준)</option>
                  <option value="off">끔</option>
                  <option value="on">켬 (셀피 거울 영상)</option>
                </select>
              </label>
              <p className="muted">구도는 영상만으로 알 수 없어 직접 고릅니다. 카메라가 손바닥을 마주 보는 촬영이면 3인칭을 고르세요. 손목 방향이 이 선택에 따라 달라집니다.</p>
              <p className="muted">일반(거울상이 아닌) 촬영본은 MediaPipe 좌우 라벨이 뒤집히거나 깜박여 누락처럼 보입니다. 영상에 한 손만 나오면 켜 두세요. 두 손이 함께 나오면 끄세요.</p>
          </details>
              <details className="more"><summary>추적 상세 설정</summary>
              <label>추적 방식
                <select value={s.backend} onChange={(e) => update({ backend: e.target.value as api.Backend })}>
                  <option value="auto">자동 (영상 추적 + 실패 프레임 재검출)</option>
                  <option value="mediapipe">MediaPipe 영상 추적만</option>
                  <option value="legacy">이전 방식 (프레임별 독립 검출)</option>
                </select>
              </label>
              <label><input type="checkbox" checked={s.anyHand || s.both} disabled={s.both} onChange={(e) => update({ anyHand: e.target.checked })} /> 좌우 라벨 무시하고 한 손 따라가기</label>
          <fieldset>
            <legend>남은 누락 처리 (보간 한도 초과·데이터 없음)</legend>
            <label><input type="radio" name="gap" checked={s.gap == null} onChange={() => update({ gap: null })} /> 자동(권장): 직전 포즈 유지로 채우고 처리 내용을 알려 줌</label>
            <label><input type="radio" name="gap" checked={s.gap === "hold"} onChange={() => update({ gap: "hold" })} /> 이전 포즈 유지</label>
            <label><input type="radio" name="gap" checked={s.gap === "rest"} onChange={() => update({ gap: "rest" })} /> 기준 자세로 혼합</label>
            <label><input type="checkbox" checked={s.strict} onChange={(e) => update({ strict: e.target.checked })} /> 엄격 모드: 누락이 남으면 출력을 막음</label>
          </fieldset>
              </details>
        </section>
      </aside>

      <main>
        <div className="toolbar view-bar">
          <button type="button" className="panel-toggle" aria-controls="input-panel" aria-expanded={showInput} onClick={() => setShowInput((v) => !v)}>{showInput ? "‹" : "›"} 영상·모델</button>
          <div className="seg">
            <button className={!fixedCam ? "on" : ""} onClick={() => setFixedCam(false)}>자유 카메라</button>
            <button className={fixedCam ? "on" : ""} title="눈 높이에서 몸 정면을 봅니다. 이미 머리 시점이면 시점을 처음으로 되돌립니다. 마우스를 쓰면 자유 카메라로 바뀝니다." onClick={() => { setFixedCam(true); viewer.current?.setCameraMode(true, true); }}>머리 시점</button>
          </div>
          <div className="seg" title="같은 시점에서 비교">
            <button className={compare === "corrected" ? "on" : ""} onClick={() => setCompare("corrected")}>보정 후</button>
            <button className={compare === "raw" ? "on" : ""} onClick={() => setCompare("raw")} disabled={!ready}>보정 전</button>
          </div>
          <span className="sep" />
          <button type="button" aria-pressed={!only3d && layers.video} className="toggle" data-testid="toggle-video" title="원본 영상 창을 보이거나 숨깁니다" onClick={() => { const show = only3d || !layers.video; setOnly3d(!show); if (show && !layers.video) setLayers({ ...layers, video: true }); }}>원본 영상</button>
          <button type="button" aria-pressed={layers.joints} className="toggle" title="관절선(본)을 보이거나 숨깁니다" data-testid="toggle-joints" onClick={() => setLayers({ ...layers, joints: !layers.joints })}>관절선</button>
          <button type="button" aria-pressed={layers.mesh} className="toggle" title="캐릭터 메시를 보이거나 숨깁니다" data-testid="toggle-mesh" onClick={() => setLayers({ ...layers, mesh: !layers.mesh })}>메시</button>
          <button type="button" aria-pressed={layers.cubes} className="toggle" title="머리 시점 정면에 5cm 큐브 9개(3×3)를 둡니다. 손과의 앞뒤·거리 감을 잡는 기준입니다(출력에는 들어가지 않습니다)." data-testid="toggle-cubes" onClick={() => setLayers({ ...layers, cubes: !layers.cubes })}>기준 큐브</button>
          {viewNote && <span className="warn" role="status" data-testid="view-note">{viewNote}</span>}
          <details className="viewopts">
            <summary>보기 상세</summary>
            <div className="viewopts-body">
              {!!meshInfo?.meshes && <label>메시 투명도 {Math.round((1 - layers.meshOpacity) * 100)}%
            <input type="range" min={0} max={100} step={1} value={Math.round((1 - layers.meshOpacity) * 100)} disabled={!layers.mesh} onChange={(e) => setLayers({ ...layers, meshOpacity: 1 - +e.target.value / 100 })} onDoubleClick={() => setLayers({ ...layers, meshOpacity: 1 })} />
          </label>}
              <label><input type="checkbox" checked={layers.grid} onChange={(e) => setLayers({ ...layers, grid: e.target.checked })} /> 바닥 그리드</label>
              <UnitControl guess={unitGuess} value={layers.unitMpu} onChange={(mpu) => setLayers({ ...layers, unitMpu: mpu })} />
              <SphereControl id="sphere-finger" label="손가락 관절 구" value={layers.sphereFingerMm} effectiveMm={sphereInfo.fingerMm} autoMm={sphereInfo.autoMm}
                disabled={!layers.joints} why={layers.joints ? null : "‘관절선’이 꺼져 있어 보이지 않습니다"} onChange={(mm) => setLayers({ ...layers, sphereFingerMm: mm })} />
              <SphereControl id="sphere-other" label="팔·몸통 관절 구" value={layers.sphereOtherMm} effectiveMm={sphereInfo.otherMm} autoMm={sphereInfo.autoMm}
                disabled={!layers.joints} why={layers.joints ? null : "‘관절선’이 꺼져 있어 보이지 않습니다"} onChange={(mm) => setLayers({ ...layers, sphereOtherMm: mm })} />
              <label title="머리 시점의 수평 시야각(화면 가로 기준)">시야각 {fov}°
            <input type="range" min={FOV_MIN} max={FOV_MAX} step={1} value={fov} onChange={(e) => setFov(+e.target.value)} onDoubleClick={() => setFov(FOV_DEFAULT)} />
          </label>
            </div>
          </details>
          <span className="spacer" />
          <button type="button" className="panel-toggle" aria-controls="inspector-panel" aria-expanded={showInspector} onClick={() => setShowInspector((v) => !v)}>편집 {showInspector ? "›" : "‹"}</button>
        </div>
        <div className={only3d ? "stage only-3d" : "stage"}>
          <div className="pane three-pane">
            <div ref={host3d} className="host3d" />
            {meshHint && <span className="badge bad low">{meshHint}</span>}
            {axes && notice3d && <span className={notice3d.level === "bad" ? "badge bad" : "badge info"}>{notice3d.level === "bad" ? "⚠ " : "ⓘ "}{notice3d.text}</span>}
            {!axes && <span className="badge">{selRaw ? (axesError ? "결과 계산 불가" : "계산 중…") : poseInfo.has ? "준비 자세" : "분석 후 3D 결과가 표시됩니다"}</span>}
          </div>
          <PipPane aspect={video ? video.width / video.height : 16 / 9} corner={insetCorner}>
            {video ? (
              <div className="vwrap" style={{ aspectRatio: `${video.width}/${video.height}` }}>
                <video key={video.id} ref={videoEl} src={video.url} muted playsInline style={{ visibility: layers.video && !previewUnavailable ? "visible" : "hidden" }} onPlay={() => setPlaying(true)} onPause={() => { if (!previewUnavailable) setPlaying(false); }} onEnded={() => { const v = videoEl.current; if (loop && v) { v.currentTime = times[s.start] ?? 0; void v.play().catch(() => undefined); } }} onSeeked={() => { if (!previewUnavailable && videoEl.current) setTime(videoEl.current.currentTime); }} onError={() => setPreviewUnavailable(true)} />
                <canvas ref={overlay} />
              </div>
            ) : (
              <div className="empty">원본 영상이 여기에 표시됩니다</div>
            )}
            {previewUnavailable && <span className="badge info">이 브라우저에서 원본 영상을 재생할 수 없습니다. 3D 재생과 출력은 계속 사용할 수 있습니다.</span>}
          </PipPane>
        </div>
        {video && (
          <div className="analyze-bar" data-testid="analyze-bar">
            <details className="rangepop">
              <summary title="눌러서 시작·끝 프레임을 직접 입력합니다">{s.both ? "양손" : s.side === "Right" ? "오른손" : "왼손"} · {s.start}–{s.end} · {duration.toFixed(2)}초</summary>
              <div className="rangepop-body">
              <div className="row">
                <RangeEdgeInput label="시작" edge="start" range={s} last={video.times.length - 1} onCommit={(r) => update(r, "s")} />
                <RangeEdgeInput label="끝" edge="end" range={s} last={video.times.length - 1} onCommit={(r) => update(r, "e")} />
              </div>
              <div className="muted">양 끝 프레임 포함 · 0부터 · {fmtTime(times[s.start])} ~ {fmtTime(times[s.end + 1] ?? video.duration)}</div>
              <div className="calc">
                선택 <b>{s.end - s.start + 1}</b> / 전체 {video.times.length}프레임<br />
                {duration.toFixed(3)} / {video.duration.toFixed(3)}초<br />
                원본 {fpsText(video)} → 출력 {s.fps}fps · 표본 <b>{outSamples}개</b>
              </div>
                <button disabled={tracking} onClick={() => {
                  const end = video.times.length - 1;
                  update({ start: 0, end });
                  setTrimWindow(null);
                  void runTrack(video, 0, end);
                }}>전체 영상 분석</button>
              </div>
            </details>
            <button onClick={() => update({ start: frame, end: Math.max(frame, s.end) })}>시작 지정 (I)</button>
            <button onClick={() => update({ end: frame, start: Math.min(frame, s.start) })}>끝 지정 (O)</button>
            {!tracking ? (
              <>
                <button className={selRaw ? "" : "primary"} onClick={() => runTrack(video, s.start, s.end)}>{selRaw ? "다시 분석" : "선택 구간 분석"}</button>
              </>
            ) : (
              <button className="danger" disabled={!jobId.current} onClick={cancelTrack}>분석 취소</button>
            )}
            {job && job.status !== "complete" && (
              <span className="progress">
                <progress aria-label="영상 분석 진행률" value={job.done} max={job.total} />
                <span className="muted">{job.status === "running" ? `분석 중 ${job.done}/${job.total}` : job.status === "cancelled" ? `취소됨 (${job.done}/${job.total}). 완료분은 재사용됩니다.` : ""}</span>
              </span>
            )}
            {!selRaw && !tracking && <span className="muted">손을 고르고 분석하면 3D 손이 표시됩니다.</span>}
            {trackError && <span className="error" role="alert">{trackError} <button onClick={retryTrack} disabled={tracking}>실패한 분석 다시 시도</button></span>}
          </div>
        )}
        <div className="transport">
          <button onClick={togglePlay} disabled={!video}>{playing ? "정지 (Space)" : "재생 (Space)"}</button>
          <button onClick={() => seek(frame - 1)} disabled={!video}>◀</button>
          <button onClick={() => seek(frame + 1)} disabled={!video}>▶</button>
          <label><input type="checkbox" checked={loop} onChange={(e) => setLoop(e.target.checked)} /> 선택 범위 반복 (L)</label>
          <select value={speed} onChange={(e) => setSpeed(+e.target.value)} aria-label="재생 속도">
            <option value={0.25}>0.25배속</option><option value={0.5}>0.5배속</option><option value={1}>1배속</option>
          </select>
          <button onClick={() => {
            if (trimWindow) setTrimWindow(null);
            else if (video) {
              const padding = Math.max(4, Math.ceil((s.end - s.start + 1) * 0.15));
              setTrimWindow({ start: Math.max(0, s.start - padding), end: Math.min(video.times.length - 1, s.end + padding) });
            }
          }} aria-pressed={!!trimWindow} disabled={!video}>{trimWindow ? "전체 타임라인" : "선택 구간 확대"}</button>
          <span className="spacer" />
          <span className="mono">프레임 {frame} · {fmtTime(time)}</span>
        </div>
        <div className="tlwrap" title="Space 재생 · ← / → 한 프레임 · Shift + ← / → 열 프레임 · I / O 구간 지정 · L 반복">
          {video ? (
            <Timeline count={video.times.length} start={s.start} end={s.end} frame={frame} status={status} statusStart={s.start} view={trimWindow} onSeek={seek} onRange={(a, b) => update({ start: a, end: b }, "drag")} />
          ) : (
            <div className="empty small">타임라인</div>
          )}
          <div className="legend">
            {stats && (
              <span className="summary" data-testid="summary" aria-label="선택 구간 검출 요약">
                검출 {(stats.detectedRatio * 100).toFixed(0)}% · 보간 {(stats.interpRatio * 100).toFixed(0)}% · 유지 {(stats.heldRatio * 100).toFixed(0)}%
                {stats.noneFrames > 0 && ` · 데이터 없음 ${(stats.noneRatio * 100).toFixed(0)}%`}
              </span>
            )}
            {[
              ["#2fb59b", "검출", "영상에서 손이 검출된 프레임"],
              ["#e0b43c", "보간", "잠깐 안 보인 구간을 앞뒤 검출로 이어 계산"],
              ["#e8873a", "길게 보간", "80ms보다 길게 안 보여 앞뒤 검출로 이어 계산했습니다(신뢰 낮음)"],
              ["#9b8fd6", "경계 누락 유지", "구간 맨 앞/뒤에서 손이 안 보여 가장 가까운 검출 포즈로 유지합니다"],
              ["#d9534f", "한도 초과", "보간 최대 길이를 넘어 직전 포즈를 유지합니다"],
              ["#7a838c", "데이터 없음", "선택 구간에서 손이 한 번도 검출되지 않았습니다"],
            ].filter((_, i) => status?.includes(i)).map(([c, name, tip]) => (
              <span key={name} title={tip} className="lg"><i style={{ background: c }} />{name}</span>
            ))}
            <span className="spacer" />
            {gaps.length > 0 && <>
              <button onClick={() => jumpGap(-1)}>◀ 이전 문제 구간</button>
              <button onClick={() => jumpGap(1)}>다음 문제 구간 ▶</button>
            </>}
          </div>
        </div>
      </main>

      <aside className="right" id="inspector-panel" aria-label="편집 및 출력" hidden={!showInspector}>
        <div className="tabs" role="tablist" aria-label="편집 패널">
          <button type="button" role="tab" id="tab-correction" aria-selected={rightTab === "correction"} aria-controls="panel-correction" tabIndex={rightTab === "correction" ? 0 : -1} className={rightTab === "correction" ? "on" : ""}
            onClick={() => setRightTab("correction")} onKeyDown={(e) => { if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); e.stopPropagation(); const next = e.key === "ArrowRight" ? "keys" : "settings"; setRightTab(next); document.getElementById(`tab-${next}`)?.focus(); } }}>
            손 보정{correctionCount > 0 && <span className="count" aria-label={`보정 중인 항목 ${correctionCount}개`}>{correctionCount}</span>}
          </button>
          <button type="button" role="tab" id="tab-keys" aria-selected={rightTab === "keys"} aria-controls="panel-keys" tabIndex={rightTab === "keys" ? 0 : -1} className={rightTab === "keys" ? "on" : ""}
            onClick={() => setRightTab("keys")} onKeyDown={(e) => { if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); e.stopPropagation(); const next = e.key === "ArrowRight" ? "settings" : "correction"; setRightTab(next); document.getElementById(`tab-${next}`)?.focus(); } }}>
            핵심 자세
          </button>
          <button type="button" role="tab" id="tab-settings" aria-selected={rightTab === "settings"} aria-controls="panel-settings" tabIndex={rightTab === "settings" ? 0 : -1} className={rightTab === "settings" ? "on" : ""}
            onClick={() => setRightTab("settings")} onKeyDown={(e) => { if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); e.stopPropagation(); const next = e.key === "ArrowRight" ? "correction" : "keys"; setRightTab(next); document.getElementById(`tab-${next}`)?.focus(); } }}>
            분석 결과{gaps.length > 0 && <span className="count" aria-label={`문제 구간 ${gaps.length}개`}>{gaps.length}</span>}
          </button>
          <AiPanel provider={aiProvider} clip={() => clipBody(s.smoothing, s.gap)} disabled={!!busy || !selRaw || mode === "numeric"} videoId={video?.id ?? ""} videoUrl={video?.url ?? ""} times={times}
            start={s.start} end={s.end} frame={frame} status={status} seek={seek}
            onProvider={(next) => { setAiProvider(next); try { localStorage.setItem("handmotion-ai-provider", next); } catch { /* 저장소가 막힘 */ } }}
            why={s.both ? "왼손이나 오른손 하나를 선택해야 AI 수정을 쓸 수 있습니다." : s.composite ? "기존 동작 합성 중에는 AI 수정을 쓸 수 없습니다." : null}
            ranges={s.fingerRanges ?? []}
            onRanges={(next) => { setTouched(true); setLastEdit("AI 손가락 수정"); update({ fingerRanges: next.slice(-FINGER_RANGE_LIMIT) }); }} />
        </div>
        <div role="tabpanel" id="panel-correction" aria-labelledby="tab-correction" hidden={rightTab !== "correction"}>
          <HandPanel
            wristOffset={s.wristOffset ?? null} wantShift={wantShift} fingerCurl={s.fingerCurl ?? 0} fingerCurls={s.fingerCurls ?? {}} side={s.side} both={s.both}
            gizmoOn={gizmoOn} gizmoMode={gizmoModeNow} setGizmoOn={setGizmoOn} setGizmoMode={setGizmoMode}
            rotWhy={rotWhy} posWhy={posWhy} fingerWhy={fingerWhy} canEnableArm={!armOn && armCapable && !s.composite && !staleServer.length} enableArm={() => update({ arm: { ...s.arm, enabled: true } })}
            staleServer={staleServer} recheckServer={() => { cancelShiftWork(); schemaSeq.current += 1; void api.getOpenApi().then((doc) => { if (doc) { setStaleSchema(unsupportedCorrectionFields(doc)); setStaleReply([]); setAxesRetry((n) => n + 1); } }); }}
            rotRequestedDeg={turnDegrees(s.wristOffset ?? null)} frameIndex={curFrameIdx} approx={approxReasons} previewFailure={previewFailure}
            retryApprox={() => { setPreviewFailure(null); setSoftReply([]); previewWarm.current = ""; schemaSeq.current += 1; void api.getOpenApi().then((doc) => { if (doc) setSoftSchema(missingOptionalFeatures(doc)); }); setAxesRetry((n) => n + 1); }}
            planeAssist={planeAssist} setPlaneAssist={setPlaneAssist}
            elbow={s.arm.elbow ?? 0} elbowWhy={!armOn ? "팔 추적을 켜야 바꿀 수 있습니다." : compare === "raw" ? "보정 전 보기에서는 바꿀 수 없습니다." : null}
            elbowRanges={s.arm.elbowRanges ?? []} sourceFrame={frame} clipStart={s.start} clipEnd={s.end} seekFrame={seek}
            onElbowRanges={(next) => { setLastEdit("팔꿈치 구간"); update({ arm: { ...s.arm, elbowRanges: next } }, "arm"); }}
            onElbow={(deg) => { setLastEdit("팔꿈치 방향"); update({ arm: { ...s.arm, elbow: deg } }, "arm"); }}
            nudge={(axis, cm) => { const cur = shiftRef.current ?? [0, 0, 0]; const next: Vec3 = [...cur]; next[axis] = Math.round((next[axis] + cm / 100) * 1000) / 1000; setTouched(true); setLastEdit("손목 이동"); commitShift(clampShift(next).every((x) => x === 0) ? null : clampShift(next)); }}
            correction={shown === axes && armOn && s.wristOffset ? axes?.arm?.correction ?? null : null}
            jumpToCameraSettings={() => { setShowInput(true); setTimeout(() => { const box = document.getElementById("camera-details") as HTMLDetailsElement | null; if (box) box.open = true; const el = document.getElementById("camera-view"); el?.scrollIntoView({ block: "center" }); el?.focus(); }, 60); }}
            readOnlyRaw={compare === "raw"} readOnlyLock={corrWhy} reachError={reachError} retryReach={() => { if (reachError) commitShift(reachError.next); }} dragLimit={dragLimit} backToCorrected={() => setCompare("corrected")} storeOk={storeOk} reachNote={reachNote}
            fingerLimits={fingerLimits} wristLimit={wristLimit} reachLimit={reachLimit} pendingSince={pendingSince} axesError={axesError} offline={offline} retryAxes={retryServer}
            lastEdit={lastEdit} canUndo={canUndo} canRedo={canRedo} undo={() => { undo(); setLastEdit(null); }} redo={redo}
            onRotate={(euler) => { setTouched(true); setLastEdit("손목 회전"); update({ wristOffset: eulerTurn(euler) }); }}
            onShift={(next) => { setTouched(true); setLastEdit("손목 이동"); commitShift(next); }}
            onFinger={(f, v, coalesce) => { const next = { ...s.fingerCurls }; if (v) next[f] = v; else delete next[f]; setTouched(true); setLastEdit("손가락 보정"); update({ fingerCurls: next }, coalesce ? "curl-" + f : ""); }}
            onAllFingers={(v, coalesce) => { setTouched(true); setLastEdit("손가락 보정"); update({ fingerCurl: v }, coalesce ? "curl" : ""); }}
            resetRotation={() => { setLastEdit("손목 회전"); update({ wristOffset: null }); }}
            resetPosition={() => { setLastEdit("손목 이동"); commitShift(null); }}
            resetFingers={() => { setLastEdit("손가락 보정"); update({ fingerCurl: 0, fingerCurls: {}, fingerRanges: [], linkedFingers: [], fingerLock: false, fingerFree: [] }); }}
            linkedFingers={s.linkedFingers ?? []}
            onLinkedFingers={(next) => { setTouched(true); setLastEdit("관절 함께 굽히기"); update({ linkedFingers: next }); }}
            fingerLock={s.fingerLock ?? false}
            onFingerLock={(next) => { setTouched(true); setLastEdit("손가락 옆·비틀림 잠금"); update({ fingerLock: next }); }}
            fingerFree={s.fingerFree ?? []}
            onFingerFree={(next) => { setTouched(true); setLastEdit("잠금 예외 구간"); update({ fingerFree: next }); }}
            lockWhy={s.composite ? "기존 동작 합성 중에는 잠글 수 없습니다" : null}
            fingerRanges={s.fingerRanges ?? []}
            resetAll={() => { commitShift(null, false, { wristOffset: null, fingerCurl: 0, fingerCurls: {}, fingerRanges: [], linkedFingers: [], fingerLock: false, fingerFree: [], arm: { ...s.arm, elbow: 0, elbowRanges: [] } }); setLastEdit("보정 삭제"); }}
          />
        </div>
        <div role="tabpanel" id="panel-keys" aria-labelledby="tab-keys" hidden={rightTab !== "keys"}>
          <KeyPanel clip={() => clipBody(s.smoothing, s.gap)} clipKey={clipKey} visible={rightTab === "keys"}
            why={s.both ? "왼손이나 오른손 하나를 선택해야 쓸 수 있습니다." : s.composite ? "기존 동작 합성 중에는 쓸 수 없습니다." : mode === "numeric" ? "손 모델을 고르면 쓸 수 있습니다." : !selRaw ? "먼저 영상을 분석하세요." : !axes ? (axesError ? "분석 결과를 계산하지 못해 쓸 수 없습니다." : "분석 결과를 계산하는 중입니다.") : null}
            motion={keyed?.motion ?? null} stale={!!keyed && keyed.clipKey !== clipKey} onMotion={(motion, key) => setKeyed(motion && { motion, clipKey: key })}
            applied={keysOn} onApplied={setKeysOn} now={Math.max(0, time - (times[s.start] ?? 0))} seek={(t) => seek(frameAt(times, (times[s.start] ?? 0) + t + 1e-4))} />
        </div>
        <div role="tabpanel" id="panel-settings" aria-labelledby="tab-settings" hidden={rightTab !== "settings"}>
        <section>
          <h3>신뢰도</h3>
          {stats ? (
            <>
              <dl className="meta">
                <dt>검출 프레임</dt><dd>{(stats.detectedRatio * 100).toFixed(1)}%</dd>
                <dt>보간</dt><dd>{stats.interp + 0}곳 · {stats.interpFrames}프레임</dd>
                <dt>보간 한도 초과</dt><dd>{stats.long}곳</dd>
                <dt>경계 누락(유지)</dt><dd>{stats.edge}곳</dd>
                <dt>최장 연속 누락</dt><dd>{Math.round(stats.longestMissingMs)}ms</dd>
                <dt>보조 재검출</dt><dd>{fallbackFrames}프레임</dd>
              </dl>
              {dropped && dropped.count > 0 && <p className="warn" title={dropped.reason}>⚠ 손은 보이지만 선택한 손과 이어지지 않아 제외된 프레임 {dropped.count}개. {dropped.reason}</p>}
              <p className="muted">검출률은 동작 정확도를 보장하지 않습니다. 가려진 손끝과 손가락 비틀림은 수동 보정이 필요할 수 있습니다.</p>
              {gaps.length > 0 && (
                <ul className="gaps">
                  {gaps.map((g) => (
                    <li key={g.firstFrame} className={g.kind} onClick={() => seek(g.firstFrame)}>
                      {g.kind === "interp" ? "△" : "✕"} {gapText(g)}
                    </li>
                  ))}
                </ul>
              )}
              {stats.edge > 0 && (
                <p className="muted">경계 누락: 구간 맨 앞/뒤에서 손이 안 보여 앞뒤 두 점을 이을 수 없습니다. 오류가 아니며 가장 가까운 검출 포즈로 자동 유지합니다. 출력은 막지 않습니다.</p>
              )}
            </>
          ) : (
            <p className="muted">분석 후 표시됩니다.</p>
          )}
        </section>

        <section>
          <details className="more">
          <summary>추적 흔들림 보정 · 떨림 {s.smoothing.toFixed(2)}</summary>
          <div className="row wrap">
            {presets.map(([name, patch]) => (
              <button key={name} onClick={() => update(patch)}>{name}</button>
            ))}
          </div>
          <label className="slider">떨림 완화 {s.smoothing.toFixed(2)}
            <input type="range" min={0} max={1} step={0.05} value={s.smoothing} onChange={(e) => update({ smoothing: +e.target.value }, "smooth")} onDoubleClick={() => update({ smoothing: DEFAULTS.smoothing }, "smooth")} />
          </label>
          <p className="muted">빠른 탭이 뭉개지면 강도를 낮추세요.</p>
          <label className="slider">속도 적응 필터 {s.denoise.toFixed(2)}
            <input type="range" min={0} max={1} step={0.05} value={s.denoise} onChange={(e) => update({ denoise: +e.target.value }, "denoise")} onDoubleClick={() => update({ denoise: DEFAULTS.denoise }, "denoise")} />
          </label>
          <label className="slider">이상치 제거 {s.outliers.toFixed(2)}
            <input type="range" min={0} max={1} step={0.05} value={s.outliers} onChange={(e) => update({ outliers: +e.target.value }, "outliers")} onDoubleClick={() => update({ outliers: DEFAULTS.outliers }, "outliers")} />
          </label>
          <p className="muted">한두 프레임만 튀는 자세를 찾아 앞뒤 프레임으로 다시 보간합니다. 0이면 끕니다.</p>
          <label className="slider">누락 보간 최대 길이 {s.gapLimit}ms
            <input type="range" min={80} max={2000} step={20} value={s.gapLimit} onChange={(e) => update({ gapLimit: +e.target.value }, "gapLimit")} onDoubleClick={() => update({ gapLimit: DEFAULTS.gapLimit }, "gapLimit")} />
          </label>
          <p className="muted">앞뒤 검출이 모두 있으면 기본 2000ms까지 보간합니다. 80ms를 넘는 구간은 신뢰 낮음으로 표시합니다. 길수록 오차가 커집니다(약 0.3초까지는 대체로 안전).</p>
          <div className="row">
            <span>기준 자세: <span className="muted">{s.reference == null ? "자동(손가락을 편 자세)" : `프레임 ${s.reference}`}</span></span>
            <button disabled={!selRaw || frame < s.start || frame > s.end || !handOf(selRaw[frame - s.start], s.side, s.swaps)} onClick={() => update({ reference: frame })}>현재 프레임으로</button>
            <button disabled={s.reference == null} onClick={() => update({ reference: null })}>자동</button>
          </div>
          </details>
        </section>

        <section>
          <h3>좌우 라벨 교환 구간</h3>
          <p className="muted">잘못 분류된 구간만 소스 좌우 라벨을 바꿉니다(양 끝 프레임 포함). 구간 밖은 유지됩니다.</p>
          {s.swaps.map(([x, y], i) => (
            <div className="row" key={i}>
              <span className="mono">프레임 {x}~{y}</span>
              <button onClick={() => update({ swaps: s.swaps.filter((_, j) => j !== i) })}>삭제</button>
            </div>
          ))}
          <button disabled={!video} onClick={() => update({ swaps: normalizeSwaps([...s.swaps, [s.start, s.end]]) })}>선택 구간 {video ? `(${s.start}~${s.end})` : ""} 교환 추가</button>
        </section>

        {mode !== "numeric" && (rig?.animations?.length ?? 0) > 0 && (
          <section>
            <h3>기존 동작에 합성</h3>
            <label><input type="checkbox" checked={!!s.composite} onChange={(e) => update({ composite: e.target.checked ? { animation: rig!.animations![0].index, insert: 0, weight: 1, fadeIn: 0.1, fadeOut: 0.1 } : null })} /> 모델의 기존 애니메이션 위에 선택한 본만 합성</label>
            {s.composite && (
              <>
                <label>애니메이션
                  <select value={s.composite.animation} onChange={(e) => update({ composite: { ...s.composite!, animation: +e.target.value } })}>
                    {rig!.animations!.map((x) => <option key={x.index} value={x.index}>{x.index}: {x.name || "이름 없음"} ({x.duration.toFixed(2)}초)</option>)}
                  </select>
                </label>
                {([["insert", "삽입 시각(초)", 0, 0.01], ["fadeIn", "진입 시간(초)", 0, 0.01], ["fadeOut", "이탈 시간(초)", 0, 0.01]] as const).map(([k, label, min, step]) => (
                  <label key={k}>{label}
                    <input type="number" min={min} step={step} value={s.composite![k]} onChange={(e) => update({ composite: { ...s.composite!, [k]: Math.max(0, +e.target.value) } }, k)} />
                  </label>
                ))}
                <label className="slider">혼합 강도 {s.composite.weight.toFixed(2)} (0 기존 · 1 새 동작)
                  <input type="range" min={0} max={1} step={0.05} value={s.composite.weight} onChange={(e) => update({ composite: { ...s.composite!, weight: +e.target.value } }, "weight")} onDoubleClick={() => update({ composite: { ...s.composite!, weight: 1 } }, "weight")} />
                </label>
                {anim && !compositeFits(s.composite.insert, duration, anim.duration) && (
                  <p className="warn">⚠ 삽입 구간 전체가 기존 애니메이션({anim.duration.toFixed(2)}초) 안에 들어가야 합니다.</p>
                )}
                <p className="muted">적용 본 외의 트랙과 구간 밖 포즈는 기존 동작을 유지합니다. 남은 누락이 있으면 합성할 수 없으니 위에서 처리 방식을 정하세요. 원본 애니메이션도 GLB에 그대로 남고 합성 결과가 마지막에 추가됩니다.</p>
              </>
            )}
          </section>
        )}

        </div>
      </aside>
    </div>
  );
}
