[English](README.md) | **한국어**

# HandMotion Studio

**손을 찍은 영상에서 1인칭(FPS) 팔·손 애니메이션을 만드는 로컬 웹 앱입니다.**

휴대폰 등으로 찍은 손동작 영상을 분석해 3D 리그의 손가락·손목·팔 움직임으로 바꾸고, 화면에서 보정한 뒤 Blender나 Unreal Engine에서 바로 가공할 수 있는 파일로 내보냅니다. 영상과 모델은 이 PC 안에서 처리합니다. 예외는 선택 기능인 [AI 수정](#5-ai-수정-선택)(보낼 이미지를 확인하고 버튼을 눌러야 전송)과 [AI 에이전트 연결](#6-ai-에이전트가-조작하기-mcp)(직접 등록해야 동작)입니다.

## 자료용 영상 촬영 가이드라인

결과의 품질은 대부분 영상에서 정해집니다. 가려지거나 번진 손가락은 추정으로 채워지므로, 나중에 고치는 것보다 잘 찍는 편이 빠릅니다. 중요한 순서대로 적었습니다.

| 순서 | 항목 | 이렇게 찍으세요 | 이유 |
| --- | --- | --- | --- |
| 1 | 각도 | 손가락이 서로 가려지지 않게. 가능하면 만들려는 1인칭 시점과 같은 눈높이·방향 | 가려진 손가락과 카메라 쪽으로 뻗은 손가락이 가장 많이 틀립니다 |
| 2 | 프레임 | 60fps | 핑거스냅의 타격은 2~3프레임 만에 끝나 30fps에서는 놓치기 쉽습니다 |
| 3 | 셔터·조명 | 셔터 1/250초 이하, 그만큼 밝은 조명 | 빠른 손가락이 번지면 관절을 찾지 못합니다 |
| 4 | 카메라 | 삼각대 등으로 고정 | 카메라가 움직이면 손이 움직인 것으로 읽힙니다 |
| 5 | 화면 | 손 전체와 손목이 동작 내내 화면 안에 | 화면을 벗어난 구간은 추적이 끊깁니다 |
| 6 | 배경·소매 | 손과 색이 다른 단색 배경, 소매는 손목 위로 | 손의 윤곽과 손목을 분명하게 합니다 |
| 7 | 앞뒤 여유 | 동작 앞뒤로 1초쯤 손을 펴고 멈춤 | 시작·끝 자세가 안정되고 구간을 자르기 쉽습니다 |
| 8 | 반복 | 같은 동작을 여러 번 | 가장 잘 추적된 것을 고를 수 있습니다 |

## 무엇을 할 수 있나

![보정 화면](docs/images/main.png)

- **영상 → 모션**: MP4/MOV의 원하는 구간에서 오른손·왼손·양손을 추적합니다. 보간하거나 신뢰가 낮은 구간은 타임라인에 색으로 표시합니다.
- **리그에 적용**: 내장 UE5 마네킹, 기본 손 리그, 직접 가져온 GLB/FBX 모델에 본을 자동 매핑합니다.
- **보정**: 손목 회전·위치(3D 핸들 드래그), 팔꿈치 방향(전체·구간별), 손가락 구부림을 조절합니다.
- **핵심 자세** (새 기능): 추적한 동작을 중요한 자세 몇 개로 줄이고, 그 사이를 사람 손처럼 이어 줍니다. [사용법](#7-핵심-자세로-다듬기)
- **내보내기**: `.blend`, UE5 FBX, FBX, GLB, JSON.
- **AI 에이전트 연결**: Claude Code, Codex 같은 에이전트가 [MCP](#6-ai-에이전트가-조작하기-mcp)로 분석·수정·내보내기를 대신합니다.

영상 한 대로 촬영한 것이므로 깊이 방향의 위치는 **추정값**입니다. 결과는 보정을 전제로 사용하세요.

## 업데이트 내역

### 2026-12-29

**핵심 자세 추가** ([사용법](#7-핵심-자세로-다듬기))
- **추출**: 모든 프레임 대신 손이 멈추거나 꺾이는 자세만 남깁니다. 손가락, 손목, 팔은 키를 따로 갖습니다.
- **가속도와 탄성**: 자세 사이를 촬영된 속도에 맞춘 베지어 커브로 잇고, 관성으로 살짝 지나쳤다 돌아옵니다.
- **손목 스냅**: 손목을 튕긴 순간을 찾아 원본의 속도와 타이밍을 살립니다.
- **사람 흐름**: 자세에 도착하면 얼어붙던 느낌을 줄입니다. 떨림을 걸러 낸 실제 손의 잔움직임을 다시 얹습니다.
- **근육 텐션**: 움직이기 전의 버팀, 쥐었다 풀림, 이웃 손가락이 딸려 오는 움직임, 손목과 손가락의 연동을 더합니다.
- **AI로 다듬기**: AI 에이전트가 읽고 고치기 쉬운 자세 목록, 비교 그림, 안내서(`AI_GUIDE.md`)를 함께 만들고 MCP 도구 3개를 추가했습니다.
- **핑거스냅 도구**: 영상에서 핑거스냅을 찾아 다시 만드는 명령 `python -m tools.snap`을 추가했습니다.

**설치 프로그램과 영어 README 추가**
- 필요한 프로그램까지 한 번에 설치하는 [HandMotionSetup.exe](#설치-windows)를 추가했습니다.
- README 기본 언어를 영어로 바꾸고 한국어 버전을 따로 두었습니다.

**화면과 수정**
- 화면 배치를 정리했습니다. 원본 영상 창을 옮기고 크기를 바꿀 수 있으며, 분석 경고가 한국어로 나옵니다.
- 저장한 왼손 작업을 불러올 때 오른손 본 매핑이 덮어써지던 문제를 고쳤습니다.

## 설치 (Windows)

### 설치 프로그램으로 (추천)

1. **[HandMotionSetup.exe 내려받기](https://github.com/ArgX2/HandMotion-Studio/raw/main/HandMotionSetup.exe)** 후 실행합니다. Windows 10 / 11(64비트)에서 동작합니다.
2. 설치할 폴더와 Blender 설치 여부를 고르고 **설치**를 누릅니다.
3. 끝나면 **앱 실행**을 누르거나 바탕 화면의 바로 가기를 엽니다.

설치 프로그램이 하는 일:
- Python 3.13, Node.js, Visual C++ 런타임, Blender 중 **없는 것만** 공식 사이트에서 받아 설치합니다. 받은 파일은 SHA-256으로 확인합니다. 관리자 권한 확인 창은 필요할 때 한 번 뜹니다.
- 앱을 내려받고 Python 패키지, 손 추적 모델, 화면까지 준비합니다. Blender를 포함해 약 1GB를 받으며 여유 공간이 5GB 필요합니다.
- 다시 실행하면 앱을 최신 버전으로 업데이트합니다. 작업이 든 `.data` 폴더는 건드리지 않지만, 앱의 코드 파일을 직접 고쳤다면 덮어씁니다. 업데이트 전에 앱을 끄세요.

코드 서명이 없는 프로그램이라 Windows가 "PC를 보호했습니다"라고 경고할 수 있습니다. **추가 정보 → 실행**을 누르면 됩니다. 소스는 [installer/Setup.cs](installer/Setup.cs)에 있고 `installer\build.cmd`로 직접 만들 수도 있습니다.

### 직접 설치

| 프로그램 | 버전 | 비고 |
| --- | --- | --- |
| Windows | 10 / 11 | |
| [Python](https://www.python.org/downloads/windows/) | **3.13** | Python Launcher(`py`) 포함해서 설치 |
| [Node.js](https://nodejs.org/) | 24 (npm 포함) | 화면 빌드에 사용 |
| [Visual C++ 런타임](https://aka.ms/vs/17/release/vc_redist.x64.exe) | 최신 | 대부분의 PC에는 이미 있음 |
| [Git](https://git-scm.com/) | 아무 버전 | ZIP 다운로드로 대신할 수 있음 |
| [Blender](https://www.blender.org/download/) | 3.6 이상 (5.3에서 확인) | 선택. `.blend`·FBX 입출력에만 필요 |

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

### 종료와 업데이트

종료는 콘솔 창에서 `Ctrl+C`입니다. 업데이트는 설치 프로그램을 다시 실행하거나, git으로 받았다면 `git pull` 후 `start.cmd`를 다시 실행하면 됩니다.

Blender를 기본 위치가 아닌 곳에 설치했다면 실행 전에 경로를 지정하세요.

```powershell
$env:HANDMOTION_BLENDER = 'D:\Blender\blender.exe'
```

## 사용법

### 1. 영상 가져오기

![시작 화면](docs/images/start.png)

왼쪽 **1 · 영상**에서 MP4/MOV를 선택합니다. 이전에 하던 작업은 **최근 작업 계속**에서 바로 이어집니다.

찍기 전에 맨 위의 [자료용 영상 촬영 가이드라인](#자료용-영상-촬영-가이드라인)을 먼저 확인하세요.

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
| `keyposes_make`, `keyposes_show`, `keyposes_edit` | [핵심 자세](#7-핵심-자세로-다듬기)로 줄이고, 표와 그림으로 확인하고, 자세와 타이밍 고치기 |
| `save`, `export` | 화면에서 불러올 프로젝트 저장, `.blend`·FBX·GLB·JSON 내보내기 |

- 에이전트의 작업은 열어 둔 화면에 자동으로 반영되지 않습니다. 에이전트가 `save`한 이름을 화면의 프로젝트 칸에 넣고 **불러오기**를 누르세요.
- 에이전트가 읽는 값(수치, 경고, `look` 그림)은 **그 에이전트의 AI 회사로 전송**됩니다. 기본 `look` 그림에는 영상 픽셀이 없고 관절점과 뼈대만 있습니다. 잘라 낸 손 영상까지 보여 주려면 등록 명령 끝에 `--send-video`를 붙이세요.

### 7. 핵심 자세로 다듬기

추적 결과는 프레임마다 값이 있어 고치기 어렵고 떨림도 섞입니다. 핵심 자세는 `1 2 3 4 5 4 3`처럼 이어진 동작에서 `1`, `5`, `3`만 남기고 그 사이를 다시 만드는 기능입니다. **한 손만** 쓸 수 있고 기존 동작 합성과는 함께 쓸 수 없습니다.

1. 영상을 분석하고 필요하면 **손 보정**까지 마칩니다. 나중에 구간이나 보정을 바꾸면 다시 추출해야 합니다.
2. 오른쪽 **핵심 자세** 탭에서 **추출 정도**를 고르고 **핵심 자세 추출**을 누릅니다. 결과는 3D 화면에 바로 적용되며, **3D 화면에 적용**을 끄면 추적 결과와 비교할 수 있습니다.
3. 전체 느낌을 조절합니다. 모두 0~200%이고 100%가 자연스러운 기본값입니다.

| 조절 | 효과 |
| --- | --- |
| 손가락 탄성 | 늦게 출발하고, 멈출 때 살짝 지나쳤다 돌아오는 정도 |
| 손목 스냅 | 손목을 튕기기 전의 반동과 튕긴 뒤의 여운 |
| 사람 흐름 | 멈춘 동안에도 남아 있는 실제 손의 잔움직임 |
| 근육 텐션 | 버팀과 조임, 이웃 손가락 끌림, 손목과 손가락의 연동 |

4. 목록에서 자세를 골라 고칩니다. 손가락별로 접힌 정도, 다음 자세까지의 속도, 시점을 바꾸거나 자세를 삭제·추가할 수 있습니다. **되돌리기**로 취소합니다.
5. **Blender·UE5 파일 만들기**를 누릅니다(Blender 필요). 오른쪽 위 **내보내기**는 핵심 자세를 적용하지 않은 동작을 저장하니 주의하세요.

파일은 `.data/keyposes/<이름>`에 생깁니다.

| 파일 | 내용 |
| --- | --- |
| `motion.blend` | 자세마다 키가 있는 Blender 파일. 탄성·스냅·흐름·텐션은 `Elasticity` NLA 스트립에 따로 있음 |
| `motion_ue5.fbx`, `motion.glb` | 완성된 동작 |
| `keyposes.json` | 자세와 타이밍 원본. 명령으로 고치면 나머지 파일을 이것으로 다시 만듦 |
| `keyposes_video.png` | 핵심 자세마다 영상과 결과를 나란히 놓은 그림 |
| `AI_GUIDE.md` | AI에게 다듬기를 맡길 때 읽히는 안내서 |

**AI에게 맡기기**: MCP를 등록한 에이전트에게는 말로 시키면 됩니다. 다른 AI에게는 위 폴더의 `AI_GUIDE.md`부터 읽으라고 하세요. `keyposes_video.png`에는 영상 화면이 들어 있으니, 외부 AI에 보여 주면 그 회사로 전송됩니다.

```text
최근 작업을 핵심 자세로 줄이고, 영상과 다른 손가락을 고쳐서 snap-v1 로 저장해줘.
```

**명령으로 쓰기**

```powershell
.venv\Scripts\python.exe -m tools.keyposes make snap-v1 --video D:\videos\hand.mp4 --side Left
.venv\Scripts\python.exe -m tools.keyposes show snap-v1
.venv\Scripts\python.exe -m tools.keyposes edit snap-v1 changes.json --as snap-v2
```

`changes.json` 예: 3번 자세의 검지를 펴고 근육 텐션을 150%로 올립니다. 명령의 자세 번호는 0부터라 화면 번호보다 1 작습니다.

```json
[{"op": "bend", "key": 2, "finger": "index", "percent": 5}, {"op": "feel", "tension": 1.5}]
```

**한계**: 결과는 원본 추적의 품질을 넘기 어렵습니다. 잘못 추적된 자세는 직접 고치거나 다시 찍는 편이 빠릅니다. 주먹을 쥘 때 손가락이 조금 겹칠 수 있고, Unreal Engine 안에서의 재생은 아직 확인하지 않았습니다.

## 저장 위치

업로드한 영상 복사본, 분석 캐시, 프로젝트, 핵심 자세는 저장소 안 `.data` 폴더에 쌓입니다. 원본 영상은 수정하지 않습니다. 공간이 필요하면 서버를 끄고 지우면 됩니다(프로젝트도 함께 사라집니다).

## 개발

```text
src/          서버 코드
  api/        HTTP API (server.py, ai.py, keys.py)
  ai/         Codex CLI 연결, AI에게 보낼 장면 선택
  agent/      AI 에이전트용 MCP 서버
  capture/    영상에서 손 추적
  core/       리그, 보간·필터, 합성, 출력, 검증, 오류
  arm/        팔 IK, 손목·손가락 보정, 도달 범위, 카메라 좌표
  refine/     핵심 자세 추출, 탄성·스냅·흐름·텐션, 핑거스냅
  export/     FBX · .blend 변환 (Blender 스크립트 포함)
tests/        백엔드 테스트
tools/        빌드·배치 변환·검증 도구 (python -m tools.convert --help)
frontend/     화면 (React · three.js)
installer/    HandMotionSetup.exe 소스와 빌드 스크립트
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
