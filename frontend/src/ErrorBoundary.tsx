import { Component, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { describeError } from "./logic";

interface State {
  error: string | null;
}

/**
 * 화면 그리기 중 예외가 나도 앱이 하얗게 죽지 않게 하고, 한국어 안내와 복구 버튼을 보여 준다.
 * 스택트레이스는 화면에 내지 않는다(콘솔에만 남는다).
 */
export class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { error: null };
  static getDerivedStateFromError(e: unknown): State {
    return { error: describeError(e) };
  }
  componentDidCatch(e: unknown) {
    console.error(e);
  }
  render() {
    if (this.state.error == null) return this.props.children;
    return (
      <div className="fatal" role="alert">
        <h2>화면을 그리는 중 문제가 생겼습니다</h2>
        <p>작업 내용은 서버에 자동 저장되어 있습니다(프로젝트 &quot;autosave&quot;). 아래 버튼으로 화면만 다시 시작할 수 있습니다.</p>
        <p className="muted">{this.state.error}</p>
        <button className="primary" onClick={() => this.setState({ error: null })}>화면 다시 시작</button>
        <button onClick={() => location.reload()}>페이지 새로고침</button>
      </div>
    );
  }
}

/** 처리되지 않은 비동기 오류를 상단 띠로 알린다(앱은 계속 동작). */
export function GlobalErrors() {
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    const onRejection = (e: PromiseRejectionEvent) => {
      e.preventDefault();
      setMessage(describeError(e.reason));
    };
    const onError = (e: ErrorEvent) => setMessage(describeError(e.error ?? e.message));
    window.addEventListener("unhandledrejection", onRejection);
    window.addEventListener("error", onError);
    return () => {
      window.removeEventListener("unhandledrejection", onRejection);
      window.removeEventListener("error", onError);
    };
  }, []);
  if (!message) return null;
  return (
    <div className="banner err" role="alert">
      처리하지 못한 오류: {message}
      <button onClick={() => setMessage(null)}>닫기</button>
    </div>
  );
}
