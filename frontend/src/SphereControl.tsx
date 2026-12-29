import { useEffect, useRef, useState } from "react";
import { SPHERE_MAX_MM, SPHERE_MIN_MM, UNIT_CHOICES, parseSphereText, type UnitGuess } from "./sizes";

/** 관절 구 크기 한 종류(반지름 mm): 숫자 입력(Enter/포커스 잃을 때 확정) + 보조 슬라이더 + 현재 실제값 + 기본값 버튼. */
export function SphereControl({ label, id, value, effectiveMm, autoMm, disabled, why, onChange }: {
  label: string;
  id: string;
  /** 사용자가 정한 값(mm). null 이면 자동 크기. */
  value: number | null;
  /** 지금 모델에서 실제로 쓰이는 값(mm). */
  effectiveMm: number;
  autoMm: number;
  disabled: boolean;
  why: string | null;
  onChange: (mm: number | null) => void;
}) {
  const shown = Math.round(effectiveMm * 10) / 10;
  const [text, setText] = useState(String(shown));
  const dirty = useRef(false);
  useEffect(() => { dirty.current = false; setText(String(shown)); }, [shown]);
  const commit = () => {
    if (!dirty.current) return;
    dirty.current = false;
    const v = parseSphereText(text);
    if (v == null) { setText(String(shown)); return; } // 빈 칸·숫자가 아님: 바꾸지 않는다
    setText(String(v));
    onChange(v);
  };
  return (
    <div className="sphere-ctl" role="group" aria-label={label} aria-describedby={`${id}-help`}>
      <label htmlFor={id}>{label} 반지름</label>
      <span className="numfield">
        <input id={id} type="number" min={SPHERE_MIN_MM} max={SPHERE_MAX_MM} step={0.5} value={text} disabled={disabled}
          onChange={(e) => { dirty.current = true; setText(e.target.value); }} onBlur={commit} onKeyDown={(e) => { if (e.key === "Enter") commit(); }} />
        <span className="unit">mm</span>
      </span>
      <input type="range" min={SPHERE_MIN_MM} max={SPHERE_MAX_MM} step={0.5} value={Math.min(SPHERE_MAX_MM, Math.max(SPHERE_MIN_MM, shown))} disabled={disabled} onDoubleClick={() => onChange(null)}
        aria-label={`${label} 반지름 슬라이더(mm)`} aria-valuetext={`${shown}mm`} onChange={(e) => onChange(Number(e.target.value))} />
      <button type="button" className="mini" disabled={disabled || value == null} onClick={() => onChange(null)} title={`자동 크기(${Math.round(autoMm * 10) / 10}mm)로 되돌립니다`}>기본값</button>
      <span className="muted" id={`${id}-help`}>
        {value == null ? `자동 ${shown}mm` : `${shown}mm (자동 ${Math.round(autoMm * 10) / 10}mm)`} · 범위 {SPHERE_MIN_MM}~{SPHERE_MAX_MM}mm{why ? ` · ${why}` : ""}
      </span>
    </div>
  );
}

/** 모델 단위(1 단위가 몇 m): 자동 추정의 근거와 한계를 보이고, 틀리면 직접 고르게 한다. mm 구 크기는 이 단위로 모델 크기에 환산된다. */
export function UnitControl({ guess, value, onChange }: { guess: UnitGuess | null; value: number | null; onChange: (mpu: number | null) => void }) {
  const unitName = (mpu: number) => UNIT_CHOICES.find((u) => u.mpu === mpu)?.label ?? `1 = ${mpu}m`;
  const handCm = guess?.handM != null ? Math.round(guess.handM * 1000) / 10 : null;
  let note = "모델을 불러오면 표시됩니다";
  if (guess) {
    if (guess.source === "manual") note = `직접 고른 단위: ${unitName(guess.mpu)}${handCm != null ? ` · 이 단위로 손 길이 ${handCm}cm` : ""}`;
    else if (guess.source === "hand") note = `자동 추정: ${unitName(guess.mpu)} · 손목→가운뎃손가락 뼈 길이를 사람 손(약 16cm)에 맞춤 → 손 길이 ${handCm}cm`;
    else note = `자동 추정: ${unitName(guess.mpu)} · 손 뼈를 찾지 못해 모델 크기 경계값으로 짐작했습니다`;
  }
  return (
    <div className="sphere-ctl" role="group" aria-label="모델 단위" data-testid="unit-control">
      <label htmlFor="model-unit">모델 단위</label>
      <select id="model-unit" value={value == null ? "auto" : String(value)} onChange={(e) => onChange(e.target.value === "auto" ? null : Number(e.target.value))} aria-describedby="model-unit-help">
        <option value="auto">자동</option>
        {UNIT_CHOICES.map((u) => <option key={u.mpu} value={String(u.mpu)}>{u.label}</option>)}
      </select>
      <span className="muted" id="model-unit-help" data-testid="unit-note">{note}</span>
      {guess && !guess.confident && (
        <span className="warn" role="status" data-testid="unit-warn">
          ⚠ 추정이 틀릴 수 있습니다{handCm != null ? `(이 단위로는 손 길이가 ${handCm}cm)` : ""}. 구 크기(mm)가 모델에서 너무 작거나 크게 보이면 위에서 단위를 직접 고르세요.
        </span>
      )}
    </div>
  );
}
