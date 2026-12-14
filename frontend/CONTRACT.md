# frontend 예상 API 계약 (frontend/src/api.ts 한 곳에서만 호출)
기준: API.md + codex/p0 브랜치의 server.py. base = same-origin /api (dev: Vite proxy -> http://127.0.0.1:8000).

사용 엔드포인트
- POST /videos (multipart file) -> {id,url,width,height,fps,vfr,duration,times[],codec}. 실패는 422 {detail:"<codec> frame N: ... Try H.264 MP4."} 를 그대로 보여주고 변환 안내(H.264 MP4)를 덧붙임.
- GET /videos/{id}: 프로젝트 복원 시 사용.
- POST /track {video,start,end} -> {id,status,done,total,cached}; GET /jobs/{id} 폴링(300ms); DELETE /jobs/{id} 취소. status: running|complete|cancelled|error(+error).
- GET /raw/{video}?start&end -> {frames:[{frame,time,duration,hands:[{side,score,image,world}]}]}. 409 이면 "먼저 추적" 안내. 응답의 sides(라벨별 검출 수)·suggested_side(가장 많은 라벨)도 제공한다. 편집기는 같은 규칙으로 선택 구간을 직접 세어, 선택한 손 라벨이 하나도 없고 반대쪽만 있으면 side를 검출된 쪽으로 바꾸고 "기본 손 선택을 바꿨습니다" 안내를 띄운다.
- Clip.any_hand(기본 true): 라벨이 맞지 않는 프레임도 직전/직후 추적 손목과 위치가 이어지면(정규화 거리 0.2 이하) 같은 손으로 이어 붙인다. 라벨이 맞는 프레임과 수동 교환(swaps) 구간은 기존 side 필터 그대로다. 편집기의 follow 규칙(logic.ts followSingleHand)과 백엔드(follow.py)는 같아야 한다.
- GET /rigs/standard, POST /rigs (GLB) -> {id,url,nodes,mapping}. GLB 파일은 url 로 GET 하여 Three.js 로 렌더.
- POST /map {rig,mapping,locked,side} -> {mapping,errors}. 행 단위 오류 표시, 잠금 유지 확인.
- POST /axes Clip -> {duration,fps,count,frames[{time,rotations|null,(axes,missing,interpolated)}],warnings[],interpolated,(mapping)}. 미리보기와 축 JSON 저장에 사용.
- POST /glb Clip -> 바이너리 GLB (다운로드).
- PUT/GET /projects/{id}, GET /projects.
- 사용 안 함(API.md 에 없음): /poses, /health. 버튼도 만들지 않음.

API.md 와 어긋나거나 확인이 필요한 점
1. server.py 의 /axes 응답에 mapping, 프레임별 axes/missing/interpolated, settings, space 가 추가됨. API.md 에 없음 -> 있으면 사용, 없어도 동작(선택 필드로 취급).
2. /axes,/glb 의 매핑 오류는 HTTP 422 detail 이 문자열이 아니라 {role: message} 객체. 프론트는 객체/문자열 둘 다 처리.
3. 80ms 보간 규칙: 백엔드는 warnings 문자열 "Missing frames a..b" 만 줌. 프론트는 /raw 의 시각으로 누락 구간 길이(ms)를 직접 계산해 "80ms 초과"/경계 누락을 표시. 구조화된 gaps 필드가 있으면 좋음(요청 아님).
4. 원본 FPS = /videos 의 fps (프레임수/길이 평균), VFR 은 vfr 플래그와 times 로 판단. 출력 FPS = Clip.fps. 보간 개수는 응답 interpolated>0 일 때만 표시.
5. /videos 의 times 는 선두 pts 기준 0 시작. /axes frames[].time 은 클립 시작 기준 상대초.
6. 본 없는 GLB(nodes 에 손가락 본 후보 0개) 는 별도 오류 없이 mapping 이 비어 옴 -> 프론트가 수치 모드/기본 손 안내.
7. 손 반전/좌우 교환/양손 교차 수정 API 없음 -> 해당 버튼은 만들지 않음. 개별 구간 재추적, 기존 클립 합성, FBX, CSV/NPZ 도 같음.
8. 정적 서빙: server.py 가 frontend/dist 를 / 에 mount -> 빌드 산출물은 frontend/dist (이 저장소의 frontend/ 하위).
