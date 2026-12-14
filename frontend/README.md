# HandMotion Studio 웹 편집기 (frontend)

React + TypeScript + Three.js (Vite). 모든 서버 통신은 `src/api.ts` 한 곳, 같은 출처 `/api`.

- 개발: `npm install && npm run dev` (포트 5173, `/api` → http://127.0.0.1:8000 프록시). 서버를 먼저 실행하세요.
- 빌드: `npm run build` → `frontend/dist` (server.py 가 `/` 로 서빙)
- 테스트: `npm test` (vitest, 순수 로직)
- 계약: `CONTRACT.md`, 서버 쪽 `API.md`
