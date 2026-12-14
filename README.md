# HandMotion Studio · Windows 로컬 P0

## Windows에서 편집기 실행

Python 3.13과 Windows Python Launcher, Node.js 24와 npm을 설치합니다. PowerShell에서 통합 브랜치를 한 번만 내려받습니다.

```powershell
git clone --branch codex/p0 https://github.com/ArgX2/HandMotion-Studio.git
cd HandMotion-Studio
.\start.cmd
```

이미 `codex/p0`를 내려받았다면 저장소 루트에서 `.\start.cmd`만 실행합니다. 첫 실행은 Python 패키지와 Google Hand Landmarker float16 v1을 내려받고 모델 SHA-256을 확인한 뒤 npm으로 편집기를 설치·빌드합니다. 편집기 소스가 바뀌면 다음 실행에서 다시 빌드하며 변경이 없으면 기존 빌드를 사용합니다. 설치와 빌드가 끝나면 브라우저에서 http://127.0.0.1:8000 이 열립니다. 종료하려면 콘솔에서 Ctrl+C를 누릅니다.

브라우저를 자동으로 열지 않으려면 `.\start.cmd server`를 실행합니다. 다른 포트를 쓰려면 실행 전에 PowerShell에서 `$env:UVICORN_PORT = '8010'`을 설정하고 http://127.0.0.1:8010 을 엽니다. [API 계약](API.md)을 참고하세요.

60fps 영상의 120~239번을 선택할 때 시작·끝 입력칸은 Enter 또는 칸 이동(blur) 때 확정되므로 어느 칸부터 한 자리씩 입력해도 됩니다. 분석 전에 2초, 120표본인지 확인하세요.

## 로컬 변환

```powershell
.venv\Scripts\python convert.py --video .\take.mp4 --start 120 --end 239 --overlay --raw-only
.venv\Scripts\python convert.py --video .\take.mp4 --start 120 --end 239 --reference 120 --fps 60 --rig .\arms.glb
.venv\Scripts\python convert.py --project .\.data\exports\저장ID\clip.json
```

0부터 양 끝을 포함합니다. --rig 생략 시 표준 오른손, --side 기본값은 Right입니다. --reference는 분석된 프레임만 지정하세요. 생략하면 첫 검출 손의 손바닥은 그대로 두고 손가락만 곧게 편 자세를 기준(리그의 기본 자세)으로 삼으므로 결과가 손가락 굽힘의 절대값이 됩니다. 기본 적용 대상은 다섯 손가락 15마디이며 손목은 선택 항목입니다. 출력 폴더마다 clip.json과 raw.json을 남깁니다. --overlay는 무음 21점 관절선 영상을 추가합니다. --raw-only를 빼면 axes.json과 motion.glb도 생성합니다. 긴 누락에는 --gap rest 또는 --gap hold를 명시합니다. 첫 포즈가 없으면 hold를 사용할 수 없습니다. clip.json을 수정해 mapping과 selected, swaps 및 gap을 바꾼 뒤 --project로 재실행할 수 있습니다.

입력 복사본과 프레임별 SQLite, 프로젝트 및 출력은 .data 아래에만 보관합니다. 복원하려면 이 폴더 전체와 동일 모델 및 패키지 버전을 유지하세요. 원본은 수정하지 않습니다. --animation을 생략하면 선택한 본의 회전만 포함한 독립 클립을 추가합니다. 독립 클립을 기존 동작과 함께 재생하려면 본 마스크가 필요합니다.

## 기존 팔 동작에 검지 덧입히기

아래 명령은 60fps 영상 120~239번의 오른손 검지 세 마디를 기존 GLB의 첫 애니메이션 1초 이상 3초 미만에 합성합니다. 출력 motion.glb에서 마지막 **HandMotion Composite**를 재생하세요. 기존 애니메이션도 그대로 들어 있습니다.

```powershell
.venv\Scripts\python convert.py --video .\take.mp4 --rig .\arms.glb --start 120 --end 239 --reference 120 --fps 60 --animation 0 --insert 1 --weight 1 --fade-in 0.1 --fade-out 0.1
```

--animation은 0부터 시작합니다. --insert와 양쪽 페이드는 초 단위이며 구간 안에서만 혼합합니다. --weight는 기존 자세 0부터 새 자세 1까지입니다. 페이드가 겹치면 두 가중치 중 작은 값을 적용합니다. 삽입 구간 전체가 기존 클립 안에 있어야 합니다. 선택한 본의 회전은 기존 키가 없거나 LINEAR 보간의 일반 float 키여야 합니다. STEP·CUBICSPLINE 및 희소 회전 트랙은 선택 시 오류를 반환합니다. 비선택 트랙은 그대로 복사합니다. 페이드 0의 급격한 전환은 매우 가까운 두 키를 사용하므로 키를 병합하는 임포터에서는 짧은 페이드를 권장합니다.

실제 영상 없이 합성 예제를 만들고 Blender에서 비교하려면 아래 명령을 실행합니다. .data/T10 아래에 base.glb, combined.glb, preview.json을 생성합니다.

```powershell
.venv\Scripts\python test_composite.py
& 'C:\Program Files\Blender Foundation\Blender 5.1\blender.exe' --background --factory-startup --python-exit-code 1 --python blender_composite.py
```

## 검증

`.\start.cmd test`로 백엔드와 빌드 캐시 시험 15개를 수행합니다. 첫 편집기 빌드 후 `npm.cmd --prefix frontend test`로 화면 로직 시험을 실행합니다. Starlette TestClient의 httpx 지원 중단 예정 경고가 발생합니다. Blender 검사는 아래처럼 실행합니다. sample.py는 기존 sample.glb를 덮어쓰지 않습니다.

```powershell
.venv\Scripts\python sample.py
& 'C:\Program Files\Blender Foundation\Blender 5.1\blender.exe' --background --factory-startup --python-exit-code 1 --python blender_check.py -- "$pwd/sample.glb"
```

|항목|로컬 확인 범위|
|---|---|
|T01|합성 120~239, 2초, 48·60·120 표본과 별도 종료 키|
|T02|합성 가변 시각, 범위 끝 유지와 마지막 한 프레임 GLB. 실제 VFR 촬영본 추가 필요|
|T03·T07|표준 손 검지 세 마디 +90도 오차 0.1도 미만, 다른 본 회전 및 노드·스킨 보존|
|T04|이름 변경, 잠금, 중복·순서 오류 및 GLB 차단|
|T05 부분|구간 라벨 교체와 원본 유지. 실제 교차 영상과 미러 화면 미검증|
|T06|3프레임 보간, 12프레임 경고 및 원본 보존|
|T08|빈 MP4를 실제 MediaPipe로 처리 후 재호출 없이 캐시 사용. 합성 스킨 GLB 재등록과 프로젝트 재로드 후 GLB 바이트 일치|
|T09 부분|Blender 5.1.2 합성 GLB 0~120, 검지 계층과 30프레임 +30도, 중지 유지. 엔진·실제 리그 미검증|
|T10 합성 자료 통과|4초 중 2초간 검지 세 본 합성. Blender 5.1.2에서 241개 시점 비교 시 비선택 본 로컬 행렬 차이 0, 검지 구간 밖 최대 각도 차이 0.00695도, 구간 내 미리보기 대비 최대 0.000014도. 실제 팔 클립 추가 검증 필요|
|T11 백엔드 통과|네트워크 권한 없는 Windows AppContainer 두 프로세스에서 실제 MediaPipe 분석, 취소·재시작, 캐시와 프로젝트 보존 및 JSON·GLB 출력 확인. 웹 브라우저와 실제 동작 품질은 시험 범위 밖|

### Windows 루프백 HTTP 통합 시험

아래 T11 사진과 설치를 준비한 후 `.venv\Scripts\python http_check.py`를 실행합니다. 임시 폴더에서 `start.cmd server`를 두 번 실행하며 프로세스별 UVICORN_PORT로 빈 루프백 포트를 지정합니다. 기본 앱 포트는 8000입니다. 시험 서버의 데이터와 프로세스는 종료 시 정리됩니다.

60fps H.264 MP4의 120~239번 프레임을 실제 MediaPipe로 분석합니다. HTTP 파일 부분 요청, 편집기 출처의 CORS 사전 요청, 합성 스킨 GLB에서 이름을 바꾼 검지 본의 수동 연결과 잠금, 24·30·60fps 출력 수, 검지 세 마디 GLB를 검사합니다. 편집기 형식으로 저장한 프로젝트를 새 서버에서 불러와 120프레임 캐시, 원본, 축 데이터와 GLB 바이트 일치를 비교합니다. 정지 사진을 반복한 영상으로 API 계약을 확인하는 시험이며 브라우저 렌더링과 실제 굽힘 품질은 별도 검증이 필요합니다.

### T11 오프라인 회귀 시험

기본 시험과 별도로 실행합니다. 먼저 온라인에서 `.\start.cmd test`로 의존성과 모델을 설치하고 아래 두 명령으로 [MediaPipe 공개 시험 사진](https://storage.googleapis.com/mediapipe-assets/pointing_up.jpg)을 준비합니다. 사진과 생성 영상은 저장소에 포함하지 않습니다.

```powershell
New-Item -ItemType Directory -Force .data
curl.exe -fsSL https://storage.googleapis.com/mediapipe-assets/pointing_up.jpg -o .data/T11-hand.jpg
```

설치와 자료 준비가 끝나면 `.venv\Scripts\python offline_windows.py`를 실행합니다. 프로젝트의 .data 아래 임시 폴더에 Python 3.13, 패키지, 모델 및 시험 파일을 복사합니다. 임시 AppContainer에만 해당 폴더 접근을 허용하고 종료 시 프로필과 복사본을 정리합니다. 시스템 방화벽이나 네트워크 설정은 변경하지 않습니다.

각 시험 프로세스가 AppContainer 토큰, 부여된 권한 0개, 외부 TCP 연결 거부(10013)를 확인한 뒤 FastAPI TestClient로 로컬 요청을 수행합니다. 첫 프로세스는 사진 한 장을 반복한 60fps MP4를 만들고 실제 추적 중 취소합니다. 두 번째 프로세스는 완료분을 재사용하고 36프레임의 21점 검출, 원본·축 JSON, 검지 3트랙 GLB, 저장본 바이트 일치와 전체 캐시 재사용을 확인합니다. 성공하면 interrupt OK와 resume OK가 표시됩니다. 취소 시점의 완료 수는 실행마다 달라질 수 있습니다. 별도 기본 시험의 합성 관절 데이터는 동작 수학과 출력 검증에 사용합니다.

실제 60fps 손 촬영본, 가림·교차 영상과 사용자 스킨 GLB가 없어 검출 정확도, 실제 굽힘 방향 및 축 호환성은 미확인입니다. 기본 손은 시각화용 단순 스킨입니다. 외부 URI가 없는 GLB 2.0을 사용하세요. 전단 변환·음수 스케일, 다중 리그 자동 선택, 영상 회전 보정 및 교차 자동 판정은 지원하지 않습니다. 이름과 계층으로 후보를 찾고 불명확하면 직접 지정합니다. 좌우 분류 점수는 관절 신뢰도가 아닙니다.

## FBX 출력과 좌우 라벨

편집기의 "애니메이션 FBX 저장"과 `POST /api/fbx`는 GLB를 만든 뒤 Blender를 백그라운드로 실행해 FBX로 변환합니다. Blender 3.6 이상이 필요하며 `C:\Program Files\Blender Foundation\Blender *\blender.exe`나 PATH의 `blender`를 찾습니다. 다른 위치라면 환경 변수 `HANDMOTION_BLENDER`에 blender.exe 경로를 지정하세요. Blender가 없으면 501을 반환하고 GLB 출력은 영향을 받지 않습니다. FBX는 지정한 출력 fps로 키를 굽습니다.

MediaPipe의 좌우 라벨은 거울상이 아닌 일반 촬영본에서 뒤집히거나 프레임마다 깜박입니다. 이 때문에 한 손만 찍어도 누락처럼 보일 수 있습니다. 편집기의 "좌우 라벨 무시하고 한 손 따라가기"(기본 켜짐, API `any_hand`)는 선택한 쪽 라벨이 없는 프레임에서, 직전/직후에 추적한 손목과 위치가 이어지는 손을 같은 손으로 이어 붙입니다. 라벨이 맞는 프레임과 수동 교환 구간은 그대로이며, 두 손이 함께 나오면 위치가 이어지는 손만 인정합니다. 검출된 손이 모두 선택한 쪽과 다른 라벨이면 검출된 쪽으로 자동 전환하고 안내합니다.

## 팔(어깨부터), FBX 입력, 오류 대비
- 편집기 "팔·어깨 구조"에서 손목 위치 추적을 켜면 쇄골→어깨→상완→전완이 영상의 손목 위치(추정값)를 따라 움직이고, 어깨 가지와 따로 있는 손 가지(`forearm.X.001 > hand.X`)는 같은 손목을 따라가도록 이동·회전 트랙이 기록됩니다. 끄면 손가락만 출력합니다. 설계와 한계는 API.md 하단을 참고하세요.
- `.fbx` 리그는 Blender가 읽어 GLB와 같은 흐름으로 매핑됩니다. FBX 출력은 기본(Y 위) 또는 Unreal Engine 5(Z 위) 축을 고를 수 있습니다. Blender가 없으면 화면에 "Blender 필요"와 설치 안내가 표시됩니다.
- 손상·미지원 파일은 오류 코드와 한국어 안내(무엇·어디·해결)와 대체 경로(기본 손, 수치 모드)로 처리하고 서버 오류 내용은 화면에 내지 않습니다. 코드 표는 API.md입니다.
- 누락 프레임은 기본으로 직전 자세 유지로 채워 출력하고 처리 내용을 알려 줍니다. 막고 싶으면 엄격 모드를 켜세요.
- Blender 왕복 검증: `blender_probe.py`로 재가져온 결과를 JSON으로 덤프하고 `roundtrip_report.py`로 비교합니다.
## 추적 품질
기본 추적은 MediaPipe 영상(VIDEO) 모드에 실패 프레임 재검출을 더한 `auto`입니다. 선택 설치 모델 `rtmdet_hand.onnx`(Apache-2.0, 4MB)는 `start.cmd`가 한 번 내려받아 SHA-256을 확인하며, 받지 못해도 MediaPipe만으로 동작합니다. 실행 중에는 외부 연결이 없습니다. 이전 방식과 비교한 수치, 후보 평가, 한계는 [TRACKING_EVAL.md](TRACKING_EVAL.md), 새 API 필드는 [API.md](API.md)를 보세요. 추적 방식이나 설치 모델이 바뀌면 캐시 키가 달라져 영상을 한 번 다시 분석합니다.
