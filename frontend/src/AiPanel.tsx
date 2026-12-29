import { useCallback, useEffect, useRef, useState } from "react";
import * as api from "./api";
import { FINGER_KO, type FingerRange } from "./logic";
import { Timeline } from "./Timeline";
import "./aiPanel.css";

/** AI 수정: 영상에서 고칠 부분을 고르면 그 부분의 손 장면만 보내 손가락 동작을 다시 만든다. */
type Step = "checking" | "install" | "login" | "range" | "preparing" | "confirm" | "running" | "done";

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

interface Props {
  clip: () => api.Clip | null;
  disabled: boolean;
  videoId: string;
  videoUrl: string;
  /** 원본 프레임 → 표시 시각(초) */
  times: number[];
  /** 선택 구간(원본 프레임) */
  start: number;
  end: number;
  frame: number;
  status: Uint8Array | null;
  seek: (frame: number) => void;
  /** 쓸 수 없는 이유. null 이면 쓸 수 있다. */
  why: string | null;
  /** 적용되어 있는 손가락 수정 */
  ranges: FingerRange[];
  onRanges: (next: FingerRange[]) => void;
  provider: api.AiProvider;
  onProvider: (next: api.AiProvider) => void;
}

export default function AiPanel(p: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const abort = useRef<AbortController | null>(null);
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState<Step>("checking");
  const [status, setStatus] = useState<api.AiStatus | null>(null);
  const [sheet, setSheet] = useState<api.AiSheet | null>(null);
  const [review, setReview] = useState<api.AiReview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [range, setRange] = useState<[number, number]>([0, 0]); // 고칠 부분(원본 프레임, 양 끝 포함)
  const [head, setHead] = useState(0);
  const [first, last] = range;

  useEffect(() => {
    if (open) dialog.current?.showModal();
    else dialog.current?.close();
  }, [open]);
  useEffect(() => { abort.current?.abort(); setOpen(false); }, [p.videoId]);

  const follow = useCallback((st: api.AiStatus) => {
    setStatus(st);
    setStep(!st.installed ? "install" : !st.logged_in ? "login" : "range");
  }, []);
  const choose = async (next: api.AiProvider) => {
    p.onProvider(next);
    setSheet(null); setReview(null); setError(""); setWaiting(false); setStep("checking");
    try { follow(await api.aiStatus(next)); } catch (e) { setError(message(e)); }
  };
  const check = useCallback(async () => {
    setStep("checking"); setError("");
    try { follow(await api.aiStatus(p.provider)); } catch (e) { setError(message(e)); }
  }, [follow, p.provider]);

  // 로그인은 브라우저에서 끝난다: 끝날 때까지 상태를 확인한다.
  useEffect(() => {
    if (!open || step !== "login" || !waiting) return;
    const id = setInterval(() => {
      void api.aiStatus(p.provider).then((st) => { if (st.logged_in) { setWaiting(false); follow(st); } }).catch(() => undefined);
    }, 3000);
    return () => clearInterval(id);
  }, [open, step, waiting, follow, p.provider]);

  const frameAt = useCallback((t: number) => {
    let i = 0;
    while (i + 1 < p.times.length && p.times[i + 1] <= t + 1e-4) i++;
    return i;
  }, [p.times]);
  const show = (f: number) => {
    const v = video.current;
    if (v) { v.pause(); v.currentTime = p.times[f] ?? 0; }
    setHead(f);
  };
  // 재생하는 동안 고른 부분만 되풀이한다.
  useEffect(() => {
    if (!open || step !== "range") return;
    let id = 0;
    const tick = () => {
      const v = video.current;
      if (v && !v.paused) {
        const stop = p.times[last + 1] ?? v.duration;
        if (v.currentTime >= stop - 1e-3 || v.ended) { v.currentTime = p.times[first] ?? 0; void v.play().catch(() => undefined); }
        setHead(frameAt(v.currentTime));
      }
      id = requestAnimationFrame(tick);
    };
    id = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(id);
  }, [open, step, first, last, p.times, frameAt]);

  const play = () => {
    const v = video.current;
    if (!v) return;
    if (!v.paused) { v.pause(); return; }
    if (head < first || head >= last) v.currentTime = p.times[first] ?? 0;
    void v.play().catch(() => setError("이 브라우저에서는 영상을 재생할 수 없습니다. 구간 선택과 AI 수정은 그대로 할 수 있습니다."));
  };

  const start = () => {
    const at = Math.max(p.start, Math.min(p.end, p.frame));
    setRange([Math.max(p.start, at - 15), Math.min(p.end, at + 15)]);
    setHead(at);
    setSheet(null); setReview(null); setError("");
    setOpen(true);
    void check();
  };
  const close = () => {
    abort.current?.abort();
    video.current?.pause();
    setWaiting(false);
    setOpen(false);
  };
  const install = async () => {
    setBusy(true); setError("");
    try { follow(await api.aiInstall(p.provider)); } catch (e) { setError(message(e)); } finally { setBusy(false); }
  };
  const login = async () => {
    setError("");
    try { await api.aiLogin(p.provider); setWaiting(true); } catch (e) { setError(message(e)); }
  };
  const prepare = async () => {
    const clip = p.clip();
    if (!clip) return;
    video.current?.pause();
    setStep("preparing"); setError("");
    const ctl = (abort.current = new AbortController());
    try {
      const made = await api.aiPrepare(clip, first, last, ctl.signal);
      if (!ctl.signal.aborted) { setSheet(made); setStep("confirm"); }
    } catch (e) {
      if (!ctl.signal.aborted) { setError(message(e)); setStep("range"); }
    }
  };
  const send = async () => {
    if (!sheet) return;
    setStep("running"); setError("");
    const ctl = (abort.current = new AbortController());
    try {
      const got = await api.aiRun(sheet.id, p.provider, ctl.signal);
      if (!ctl.signal.aborted) { setReview(got); setStep("done"); }
    } catch (e) {
      if (!ctl.signal.aborted) { setError(message(e)); setStep("confirm"); }
    }
  };
  const apply = () => {
    if (!review?.fixes.length) return;
    // 새 설계가 통째로 덮는 이전 수정은 버린다.
    const kept = p.ranges.filter((r) => !review.fixes.some((f) => f.finger === r.finger && f.start <= r.start && r.end <= f.end));
    p.onRanges([...kept, ...review.fixes]);
    p.seek(review.fixes[0].start);
    close();
  };

  // 적용한 것은 구간별로 묶어 보여 준다.
  const applied = [...new Set(p.ranges.map((r) => `${r.start}-${r.end}`))];
  const seconds = Math.max(0, (p.times[last] ?? 0) - (p.times[first] ?? 0));

  return (
    <>
      <button data-testid="ai-open" onClick={start} disabled={p.disabled} title="영상에서 고를 부분의 손가락 동작을 AI가 다시 만듭니다">AI 수정</button>
      <dialog ref={dialog} className="ai-modal" data-testid="ai-modal" aria-labelledby="ai-title" onClose={close}>
        <div className="ai-head">
          <span className="row">
            <strong id="ai-title">AI 수정</strong>
            <select data-testid="ai-provider" aria-label="사용할 AI" value={p.provider} disabled={busy || step === "preparing" || step === "running"} onChange={(e) => void choose(e.target.value as api.AiProvider)}>
              {api.AI_PROVIDERS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </span>
          <button onClick={close} aria-label="닫기">×</button>
        </div>
        {error && <p className="warn ai-error" role="alert">{error}</p>}
        {step === "checking" && <p>설치 상태를 확인하는 중… {error && <button onClick={() => void check()}>다시 확인</button>}</p>}
        {step === "install" && status && (
          <div data-testid="ai-install">
            <p><strong>{status.name}</strong>가 이 PC에 설치되어 있지 않습니다. 다른 AI를 쓰려면 ‘분석 · 설정’ 탭에서 바꾸세요.</p>
            {!status.npm ? (
              <p><a href={status.url} target="_blank" rel="noreferrer">{status.url}</a> 안내에 따라 설치한 뒤 다시 확인하세요.</p>
            ) : (
              <>
                {status.can_install ? <p>아래 버튼을 누르면 다음 명령을 실행합니다.</p> : <p className="warn">npm이 없습니다. <a href="https://nodejs.org/" target="_blank" rel="noreferrer">Node.js</a>를 설치하고 서버를 다시 시작하세요.</p>}
                <code className="ai-command">{status.command}</code>
              </>
            )}
            <div className="ai-actions">
              {status.npm && <button className="primary" onClick={() => void install()} disabled={busy || !status.can_install}>{busy ? "설치하는 중… (몇 분 걸릴 수 있습니다)" : "설치"}</button>}
              <button onClick={() => void check()} disabled={busy}>직접 설치했어요 · 다시 확인</button>
            </div>
          </div>
        )}
        {step === "login" && (
          <div data-testid="ai-login">
            <p>{status?.name} {status?.version} 이(가) 설치되어 있습니다. {status?.company} 계정으로 로그인해 주세요.</p>
            <div className="ai-actions">
              <button className="primary" onClick={() => void login()}>로그인 창 열기</button>
              <button onClick={() => void check()}>다시 확인</button>
            </div>
            {waiting && <p className="muted">열린 창이나 브라우저에서 로그인을 마치면 자동으로 다음 단계로 넘어갑니다.</p>}
          </div>
        )}
        {(step === "range" || step === "preparing") && (
          <div data-testid="ai-range">
            <p>고칠 부분을 노란 손잡이로 고르세요. <span className="muted">아직 아무것도 전송되지 않습니다.</span></p>
            <video ref={video} className="ai-video" src={p.videoUrl} muted playsInline onLoadedMetadata={() => show(head)} onClick={play} />
            <Timeline count={p.times.length} start={first} end={last} frame={head} status={p.status} statusStart={p.start}
              view={{ start: p.start, end: p.end }} bounded onSeek={show}
              onRange={(a, b) => { const next: [number, number] = [Math.max(p.start, a), Math.min(p.end, b)]; setRange(next); show(next[0] !== first ? next[0] : next[1]); }} />
            <div className="ai-actions">
              <button onClick={play}>재생 / 정지</button>
              <span className="muted" data-testid="ai-span">{first}–{last}프레임 · {seconds.toFixed(2)}초</span>
              <button className="primary" data-testid="ai-next" onClick={() => void prepare()} disabled={!!p.why || step === "preparing"}>{step === "preparing" ? "장면을 만드는 중…" : "보낼 장면 확인"}</button>
            </div>
            {p.why && <p className="warn">{p.why}</p>}
            {applied.length > 0 && (
              <ul className="ai-list" data-testid="ai-applied">
                {applied.map((key) => {
                  const own = p.ranges.filter((r) => `${r.start}-${r.end}` === key);
                  return (
                    <li key={key}>
                      <span>적용됨: {own[0].start}–{own[0].end}프레임 ({own.map((r) => FINGER_KO[r.finger]).join("·")})</span>
                      <button className="mini" onClick={() => p.onRanges(p.ranges.filter((r) => `${r.start}-${r.end}` !== key))}>이 구간 AI 수정 제거</button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        )}
        {(step === "confirm" || step === "running") && sheet && (
          <div data-testid="ai-confirm" role="status">
            <p>아래 손 장면 {sheet.items.length}장이 <strong>{status?.company}({status?.name})로 전송</strong>됩니다. 손 주변만 잘랐지만 배경이 일부 보일 수 있으니 확인하세요.</p>
            <img className="ai-sheet" src={sheet.image} alt="AI에게 보낼 손 장면" />
            <div className="ai-actions">
              <button className="primary" data-testid="ai-send" onClick={() => void send()} disabled={step === "running"}>{step === "running" ? `동작을 만드는 중… (1~3분)` : `${status?.company}에 ${sheet.items.length}장 보내기`}</button>
              <button onClick={() => { abort.current?.abort(); setStep("range"); }}>구간 다시 고르기</button>
            </div>
          </div>
        )}
        {step === "done" && review && (
          <div data-testid="ai-result">
            <p>{review.summary}</p>
            {review.fixes.length === 0 ? (
              <p className="muted">AI가 손가락을 알아보지 못했습니다. 손이 잘 보이는 부분을 골라 주세요.</p>
            ) : (
              <ul className="ai-list">
                {review.fixes.map((f) => (
                  <li key={f.finger}><span><strong>{FINGER_KO[f.finger]}</strong> 굽힘 {(f.keys ?? []).map((k) => Math.round(k[1])).join(" → ")}%</span></li>
                ))}
              </ul>
            )}
            <div className="ai-actions">
              <button className="primary" data-testid="ai-apply" onClick={apply} disabled={!!p.why || !review.fixes.length}>결과 적용</button>
              <button onClick={() => { setReview(null); setStep("range"); }}>구간 다시 고르기</button>
            </div>
          </div>
        )}
      </dialog>
    </>
  );
}
