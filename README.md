# HandMotion Studio

**손을 찍은 영상에서 1인칭(FPS) 팔·손 애니메이션을 만드는 로컬 웹 앱입니다.**

휴대폰 등으로 찍은 손동작 영상을 분석해 3D 리그의 손가락·손목·팔 움직임으로 바꾸고, 화면에서 보정한 뒤 Blender나 Unreal Engine에서 바로 가공할 수 있는 파일로 내보냅니다. 영상과 모델은 이 PC 안에서만 처리하며 외부로 업로드하지 않습니다.

![보정 화면](docs/images/main.png)

## 무엇을 할 수 있나

- **영상 → 모션**: MP4/MOV의 원하는 구간에서 오른손·왼손·양손을 추적합니다. 보간하거나 신뢰가 낮은 구간은 타임라인에 색으로 표시합니다.
- **리그에 적용**: 내장 UE5 마네킹, 기본 손 리그, 직접 가져온 GLB/FBX 모델에 본을 자동 매핑합니다.
- **보정**: 손목 회전·위치(3D 핸들 드래그), 팔꿈치 방향(전체·구간별), 손가락 구부림을 조절합니다.
- **내보내기**: `.blend`, UE5 FBX, FBX, GLB, JSON.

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

왼쪽 **1 · 가져오기**에서 MP4/MOV를 선택합니다. 이전에 하던 작업은 **최근 작업 계속**에서 바로 이어집니다.

좋은 결과를 위한 촬영 팁:
- 손 전체가 화면 안에 있게, 밝은 곳에서 찍습니다.
- 가능하면 만들려는 1인칭 시점과 같은 눈높이·방향에서 찍습니다.

### 2. 구간과 손 고르고 분석하기

- **2 · 구간 · 손**에서 시작·끝 프레임(단축키 `I` / `O`)과 `오른손` · `왼손` · `양손`을 고릅니다.
- **카메라 구도**를 고릅니다. 카메라가 내 눈처럼 손을 보면 `1인칭`, 마주 보고 찍었으면 `3인칭`입니다.
- **3 · 대상 선택**에서 출력할 리그를 고릅니다(기본: UE 마네킹).
- `선택 구간 분석`을 누릅니다. 분석 결과는 저장되므로 이후 보정할 때 다시 분석하지 않습니다.

### 3. 보정하기

![손 보정](docs/images/correction.png)

오른쪽 **손 보정** 탭에서 `회전` 또는 `이동`을 켜고 3D 화면의 핸들을 드래그하거나 숫자를 입력합니다. 손목을 옮기면 팔이 따라옵니다.

<img src="docs/images/elbow-fingers.png" alt="팔꿈치 방향과 손가락 구부림" width="338">

- **팔꿈치 방향**: −는 몸 안쪽, +는 바깥쪽. 구간별로 다른 값을 줄 수 있습니다.
- **손가락 구부림**: 손가락별 또는 전체를 굽히고 폅니다. 관절 한계에 걸리면 `제한됨`으로 표시합니다.
- `Ctrl+Z` 실행 취소, `Shift+Ctrl+Z` 다시 실행.

`Space` 재생, `←` `→` 프레임 이동, `L` 선택 구간 반복.

### 4. 내보내기

![출력 설정](docs/images/output.png)

위쪽 작업 표시줄에서 형식을 고르고 저장 버튼을 누릅니다. **출력 설정**에서 출력 FPS, 구간, 파일명 등을 확인할 수 있습니다.

| 목적 | 형식 |
| --- | --- |
| Blender에서 다듬기 | `Blender 편집용 (.blend)` |
| Unreal Engine 5 | `UE5 FBX` (UE 안에서의 임포트는 아직 검증 전) |
| 다른 도구·웹 | `FBX (Y 위)` · `GLB` · `축·회전 JSON` |

## 저장 위치

업로드한 영상 복사본, 분석 캐시, 프로젝트는 저장소 안 `.data` 폴더에 쌓입니다. 원본 영상은 수정하지 않습니다. 공간이 필요하면 서버를 끄고 지우면 됩니다(프로젝트도 함께 사라집니다).

## 개발

```text
src/          서버 코드
  api/        HTTP API (server.py)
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
