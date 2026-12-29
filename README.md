# HandMotion Studio

**손을 찍은 영상에서 1인칭(FPS) 팔·손 애니메이션을 만드는 로컬 웹 앱입니다.**

휴대폰 등으로 찍은 손동작 영상을 분석해 3D 리그의 손가락·손목·팔 움직임으로 바꾸고, 화면에서 보정한 뒤 Blender나 Unreal Engine에서 바로 가공할 수 있는 파일로 내보냅니다. 영상과 모델은 이 PC 안에서 처리합니다. 예외는 선택 기능인 [AI 분석](#5-ai-분석-선택)(보낼 이미지를 확인하고 버튼을 눌러야 전송)과 [AI 에이전트 연결](#6-ai-에이전트가-조작하기-mcp)(직접 등록해야 동작)입니다.

![보정 화면](docs/images/main.png)

## 무엇을 할 수 있나

- **영상 → 모션**: MP4/MOV의 원하는 구간에서 오른손·왼손·양손을 추적합니다. 보간하거나 신뢰가 낮은 구간은 타임라인에 색으로 표시합니다.
- **리그에 적용**: 내장 UE5 마네킹, 기본 손 리그, 직접 가져온 GLB/FBX 모델에 본을 자동 매핑합니다.
- **보정**: 손목 회전·위치(3D 핸들 드래그), 팔꿈치 방향(전체·구간별), 손가락 구부림을 조절합니다.
- **내보내기**: `.blend`, UE5 FBX, FBX, GLB, JSON.
- **AI 에이전트 연결**: Claude Code, Codex 같은 에이전트가 [MCP](#6-ai-에이전트가-조작하기-mcp)로 분석·수정·내보내기를 대신합니다.

영상 한 대로 촬영한 것이므로 깊이 방향의 위치는 **추정값**입니다. 결과는 보정을 전제로 사용하세요.

## 설치 (Windows)

### 1. 필요한 프로그램

| 프로그램 | 버전 | 비고 |
| --- | --- | --- |
| Windows | 10 / 11 | |
| [Python](https://www.python.org/downloads/windows/) | **3.13** | Python Launcher(`py`) 포함해서 설치 |
| [Node.js](https://nodejs.org/) | 24 (npm 포함) | 화면 빌드에 사용 |
| [Git](https://git-scm.com/) | 아무 버전 | ZIP 다운로드로 대신할 수 있음 |
| [Blender](https://www.blender.org/download/) | 3.6 이상 (5.0에서 확인) | 선택. `.blend`·FBX 입출력에만 필요 |

### 2. 내려받아 실행

```powershell
git clone https://github.com/ArgX2/HandMotion-Studio.git
cd HandMotion-Studio
.\start.cmd
```

`start.cmd`를 더블클릭해도 됩니다. **첫 실행은 인터넷 연결이 필요**하며 다음을 자동으로 준비합니다.

1. `.venv` 가상환경과 Python 패키지 설치
2. Google Hand Landmarker 모델(`hand.task`) 다운로드 및 SHA-256 검증
3. 보조 손 검출 모델(`rtmdet_hand.onnx`) 다운로드 (실패해도 동작)
4. 화면 빌드 후 `http://127.0.0.1:8000` 서버 실행, 브라우저 열기

종료는 콘솔 창에서 `Ctrl+C`입니다. 업데이트는 `git pull` 후 `start.cmd`를 다시 실행하면 됩니다.

Blender를 기본 위치가 아닌 곳에 설치했다면 실행 전에 경로를 지정하세요.

```powershell
$env:HANDMOTION_BLENDER = 'D:\Blender\blender.exe'
```

## 사용법

### 1. 영상 가져오기

![시작 화면](docs/images/start.png)

왼쪽 **1 · 영상**에서 MP4/MOV를 선택합니다. 이전에 하던 작업은 **최근 작업 계속**에서 바로 이어집니다.

좋은 결과를 위한 촬영 팁:
- 손 전체가 화면 안에 있게, 밝은 곳에서 찍습니다.
- 가능하면 만들려는 1인칭 시점과 같은 눈높이·방향에서 찍습니다.

### 2. 구간과 손 고르고 분석하기

- **2 · 구간 · 손**에서 시작·끝 프레임(단축키 `I` / `O`)과 `오른손` · `왼손` · `양손`을 고릅니다.
- **카메라 구도**를 고릅니다. 카메라가 내 눈처럼 손을 보면 `1인칭`, 마주 보고 찍었으면 `3인칭`입니다.
- **3 · 대상 선택**에서 출력할 리그를 고릅니다(기본: UE 마네킹).
- 타임라인 위의 `선택 구간 분석`을 누릅니다. 분석 결과는 저장되므로 이후 보정할 때 다시 분석하지 않습니다.

### 3. 보정하기

![손 보정](docs/images/correction.png)

오른쪽 **손 보정** 탭에서 `회전` 또는 `이동`을 켜고 3D 화면의 핸들을 드래그하거나 숫자를 입력합니다. 손목을 옮기면 팔이 따라옵니다.

<img src="docs/images/elbow-fingers.png" alt="팔꿈치 방향과 손가락 구부림" width="338">

- **팔꿈치 방향**: −는 몸 안쪽, +는 바깥쪽. 구간별로 다른 값을 줄 수 있습니다.
- **손가락 구부림**: 손가락별 또는 전체를 굽히고 폅니다. 관절 한계에 걸리면 `제한됨`으로 표시합니다.
- **관절 함께**(손가락별 스위치): 끄면(기본) 추적한 대로 마디마다 따로, 켜면 그 손가락의 마디가 같이 굽습니다. 손가락 관절은 뒤로 꺾이지 않습니다.
- **옆·뒤·비틀림 잠금**(전체 On/Off, 기본 꺼짐): 끝·가운데 마디는 굽히고 펴기만, 첫 마디는 좌우 20°(옆 손가락을 넘지 않음)·뒤로 20°까지 움직입니다. 굽힘 한도는 첫 마디부터 90°·110°·90°이고 엄지 뿌리는 제외합니다. 손가락 꼬기 같은 동작은 예외 구간과 손가락을 지정해 풉니다.
- **구간별 손가락 수정**: 정한 프레임 구간의 손가락 하나만 앞뒤 자세로 메우거나 굽히고 폅니다.
- `Ctrl+Z` 실행 취소, `Shift+Ctrl+Z` 다시 실행.

`Space` 재생, `←` `→` 프레임 이동, `L` 선택 구간 반복.

### 4. 내보내기

![출력 설정](docs/images/output.png)

오른쪽 위 **내보내기**를 눌러 형식과 출력 FPS를 고르고 저장 버튼을 누릅니다. 구간, 파일명 등은 같은 창의 **출력 상세**에서 확인합니다.

| 목적 | 형식 |
| --- | --- |
| Blender에서 다듬기 | `Blender 편집용 (.blend)` |
| Unreal Engine 5 | `UE5 FBX` (UE 안에서의 임포트는 아직 검증 전) |
| 다른 도구·웹 | `FBX (Y 위)` · `GLB` · `축·회전 JSON` |

### 5. AI 수정 (선택)

영상에서 고칠 부분을 고르면 **그 부분의 손가락 동작을 AI가 다시 만듭니다.** **AI 수정** 창 위쪽에서 고른 CLI와 그 계정이 필요합니다: [Codex](https://github.com/openai/codex)(OpenAI), [Claude Code](https://claude.com/claude-code)(Anthropic), [Antigravity CLI](https://antigravity.google)(Google Gemini, 직접 설치). 왼손이나 오른손 하나를 선택했을 때 쓸 수 있습니다.

1. 오른쪽 패널 위의 **AI 수정**을 누르고 사용할 AI를 고릅니다. 고른 AI의 CLI가 없으면 설치 창이, 로그인이 안 돼 있으면 로그인 창이 열립니다.
2. 영상을 보면서 노란 손잡이로 고칠 부분을 고르고 **보낼 장면 확인**을 누릅니다.
3. 보낼 손 장면(최대 12장, 짧은 구간일수록 적음)을 확인하고 **(AI 회사)에 N장 보내기**를 누릅니다.
4. 결과를 확인하고 **결과 적용**을 누릅니다. `Ctrl+Z`나 같은 창의 **이 구간 AI 수정 제거**로 취소할 수 있고 내보내기에도 반영됩니다.

이때 **잘라 낸 손 이미지가 고른 AI의 회사로 전송**되며, 사용량은 그 계정에 반영됩니다. Antigravity CLI는 대화 기록을 이 PC의 자기 폴더에 남깁니다. AI 판단은 틀릴 수 있습니다. 손목과 팔은 바꾸지 않습니다.


### 6. AI 에이전트가 조작하기 (MCP)

Claude Code, Codex처럼 MCP를 지원하는 에이전트가 앱을 직접 다룰 수 있습니다. 예: *"이 영상 120~300프레임을 분석해서 검지가 튀는 곳을 고치고 UE5 FBX로 뽑아줘."* 먼저 `start.cmd`를 한 번 실행해 설치를 끝내세요.

- **Claude Code**: 저장소 폴더에서 실행하면 `.mcp.json`의 `handmotion` 서버를 쓸지 묻습니다.
- **다른 폴더나 다른 에이전트**: 두 경로를 저장소 위치의 절대 경로로 바꿔 등록합니다.

```powershell
claude mcp add handmotion -- D:\HandMotion-Studio\.venv\Scripts\python.exe D:\HandMotion-Studio\src\agent\mcp_server.py
codex mcp add handmotion -- D:\HandMotion-Studio\.venv\Scripts\python.exe D:\HandMotion-Studio\src\agent\mcp_server.py
```

등록한 뒤에는 에이전트를 새로 시작하고 말로 시키면 됩니다. 앱 서버가 꺼져 있으면 에이전트 쪽에서 자동으로 켭니다.

```text
D:\videos\hand.mp4 를 열어서 손 동작을 확인하고, 어색한 곳을 알려줘.
최근 작업을 이어서 손가락이 튀는 구간을 고치고 agent-fix 로 저장해줘.
왼손 팔꿈치를 바깥으로 10도 돌리고 GLB로 내보내줘.
```

에이전트는 보통 **열기 → 리포트 확인 → `look`으로 그림 확인 → 수정 → 다시 확인 → 저장·내보내기** 순서로 일합니다. 프레임 번호는 원본 영상 기준(0부터)이고, 내보낸 파일은 경로를 정하지 않으면 `.data/exports`에 쌓입니다.

| 도구 | 하는 일 |
| --- | --- |
| `open_video` | 영상을 열고 구간의 손을 추적 |
| `list_projects`, `open_project` | 저장한 작업(자동 저장 포함) 이어받기 |
| `get_report` | 설정, 빠지거나 불확실한 구간, 갑자기 튀는 관절, 경고 |
| `look` | 검출한 손 · 결과(영상과 같은 시점) · 옆에서 본 팔을 그림으로 확인 |
| `adjust`, `undo` | 구간, 손, 손목, 팔꿈치, 손가락 수정과 되돌리기 |
| `save`, `export` | 화면에서 불러올 프로젝트 저장, `.blend`·FBX·GLB·JSON 내보내기 |

- 에이전트의 작업은 열어 둔 화면에 자동으로 반영되지 않습니다. 에이전트가 `save`한 이름을 화면의 프로젝트 칸에 넣고 **불러오기**를 누르세요.
- 에이전트가 읽는 값(수치, 경고, `look` 그림)은 **그 에이전트의 AI 회사로 전송**됩니다. 기본 `look` 그림에는 영상 픽셀이 없고 관절점과 뼈대만 있습니다. 잘라 낸 손 영상까지 보여 주려면 등록 명령 끝에 `--send-video`를 붙이세요.

## 저장 위치

업로드한 영상 복사본, 분석 캐시, 프로젝트는 저장소 안 `.data` 폴더에 쌓입니다. 원본 영상은 수정하지 않습니다. 공간이 필요하면 서버를 끄고 지우면 됩니다(프로젝트도 함께 사라집니다).

## 개발

```text
src/          서버 코드
  api/        HTTP API (server.py, ai.py)
  ai/         Codex CLI 연결, AI에게 보낼 장면 선택
  agent/      AI 에이전트용 MCP 서버
  capture/    영상에서 손 추적
  core/       리그, 보간·필터, 합성, 출력, 검증, 오류
  arm/        팔 IK, 손목·손가락 보정, 도달 범위, 카메라 좌표
  export/     FBX · .blend 변환 (Blender 스크립트 포함)
tests/        백엔드 테스트
tools/        빌드·배치 변환·검증 도구 (python -m tools.convert --help)
frontend/     화면 (React · three.js)
```

```powershell
.\start.cmd server                 # 브라우저를 열지 않고 서버만
.\start.cmd test                   # 백엔드 테스트
npm.cmd --prefix frontend test     # 화면 테스트
```

다른 포트는 `$env:UVICORN_PORT = '8010'` 설정 후 `.\start.cmd server`로 실행합니다.

## 문서

- [상세 가이드](docs/GUIDE.md): 기능별 동작, 한계, 문제 해결
- [API](API.md)
- [개발 현황](docs/HANDOFF.md)

## 크레딧

- 손 추적: [MediaPipe Hand Landmarker](https://ai.google.dev/edge/mediapipe/solutions/vision/hand_landmarker) (Google, Apache-2.0)
- 보조 손 검출: [RTMDet-hand](https://github.com/open-mmlab/mmpose/tree/main/projects/rtmpose) (OpenMMLab, Apache-2.0)
- 3D 화면: [three.js](https://threejs.org/) (MIT) · [React](https://react.dev/) (MIT)
- 서버·계산: [FastAPI](https://fastapi.tiangolo.com/) (MIT) · [NumPy](https://numpy.org/) · [SciPy](https://scipy.org/) · [OpenCV](https://opencv.org/) · [PyAV](https://github.com/PyAV-Org/PyAV)
- 떨림 완화: [1€ Filter](https://gery.casiez.net/1euro/) (Casiez, Roussel, Vogel, CHI 2012)
- 파일 변환: [Blender](https://www.blender.org/) (별도 설치)

전체 목록과 라이선스는 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)를 보세요.

## 라이선스 관련

내장 마네킹 `assets/manny.glb`(UE5 `SKM_Manny_Simple`)는 © Epic Games이며 Unreal Engine EULA가 적용됩니다. 직접 만든 `.data/mannequin.glb`가 있으면 그 파일을 대신 씁니다.
