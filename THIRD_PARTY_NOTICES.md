# 오픈소스 · 서드파티 고지

HandMotion Studio가 사용하는 외부 모델, 에셋, 라이브러리입니다. 각 저작권은 원저작자에게 있으며, 라이선스 전문은 각 프로젝트와 설치된 패키지에 들어 있습니다. 이 저장소에 직접 포함된 서드파티 파일은 `assets/manny.glb` 하나이고, 나머지는 설치할 때 내려받습니다.

## 모델 · 에셋

| 구성 요소 | 용도 | 제공 | 라이선스 |
| --- | --- | --- | --- |
| [MediaPipe Hand Landmarker](https://ai.google.dev/edge/mediapipe/solutions/vision/hand_landmarker) (`hand.task`) | 손 관절 추적 | Google | Apache-2.0 |
| [RTMDet-nano hand](https://github.com/open-mmlab/mmpose/tree/main/projects/rtmpose) (`rtmdet_hand.onnx`) | 보조 손 검출 | OpenMMLab (MMPose · MMDetection) | Apache-2.0 |
| `SKM_Manny_Simple` (`assets/manny.glb`) | 내장 마네킹 | © Epic Games, Inc. | [Unreal Engine EULA](https://www.unrealengine.com/eula) (오픈소스 아님) |

## 알고리즘

- **1€ 필터** (떨림 완화): Géry Casiez, Nicolas Roussel, Daniel Vogel, "1€ Filter: A Simple Speed-based Low-pass Filter for Noisy Input in Interactive Systems", CHI 2012. https://gery.casiez.net/1euro/

## Python 패키지

| 패키지 | 라이선스 |
| --- | --- |
| [absl-py](https://pypi.org/project/absl-py/) | Apache-2.0 |
| [annotated-doc](https://pypi.org/project/annotated-doc/) | MIT |
| [annotated-types](https://pypi.org/project/annotated-types/) | MIT |
| [anyio](https://pypi.org/project/anyio/) | MIT |
| [av](https://pypi.org/project/av/) | BSD-3-Clause |
| [certifi](https://pypi.org/project/certifi/) | MPL-2.0 |
| [cffi](https://pypi.org/project/cffi/) | MIT-0 |
| [click](https://pypi.org/project/click/) | BSD-3-Clause |
| [colorama](https://pypi.org/project/colorama/) | BSD |
| [contourpy](https://pypi.org/project/contourpy/) | BSD-3-Clause |
| [cycler](https://pypi.org/project/cycler/) | BSD |
| [fastapi](https://pypi.org/project/fastapi/) | MIT |
| [flatbuffers](https://pypi.org/project/flatbuffers/) | Apache-2.0 |
| [fonttools](https://pypi.org/project/fonttools/) | MIT |
| [h11](https://pypi.org/project/h11/) | MIT |
| [httpcore](https://pypi.org/project/httpcore/) | BSD-3-Clause |
| [httpx](https://pypi.org/project/httpx/) | BSD-3-Clause |
| [idna](https://pypi.org/project/idna/) | BSD-3-Clause |
| [iniconfig](https://pypi.org/project/iniconfig/) | MIT |
| [kiwisolver](https://pypi.org/project/kiwisolver/) | BSD |
| [matplotlib](https://pypi.org/project/matplotlib/) | Matplotlib (PSF 계열) |
| [mediapipe](https://pypi.org/project/mediapipe/) | Apache-2.0 |
| [numpy](https://pypi.org/project/numpy/) | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| [onnxruntime](https://pypi.org/project/onnxruntime/) | MIT |
| [opencv-contrib-python](https://pypi.org/project/opencv-contrib-python/) | Apache-2.0 |
| [opentelemetry-api](https://pypi.org/project/opentelemetry-api/) | Apache-2.0 |
| [packaging](https://pypi.org/project/packaging/) | Apache-2.0 OR BSD-2-Clause |
| [pillow](https://pypi.org/project/pillow/) | MIT-CMU |
| [pluggy](https://pypi.org/project/pluggy/) | MIT |
| [protobuf](https://pypi.org/project/protobuf/) | BSD-3-Clause |
| [pycparser](https://pypi.org/project/pycparser/) | BSD-3-Clause |
| [pydantic](https://pypi.org/project/pydantic/) | MIT |
| [pydantic_core](https://pypi.org/project/pydantic_core/) | MIT |
| [Pygments](https://pypi.org/project/Pygments/) | BSD-2-Clause |
| [pyparsing](https://pypi.org/project/pyparsing/) | MIT |
| [pytest](https://pypi.org/project/pytest/) | MIT |
| [python-dateutil](https://pypi.org/project/python-dateutil/) | BSD-3-Clause |
| [python-multipart](https://pypi.org/project/python-multipart/) | Apache-2.0 |
| [scipy](https://pypi.org/project/scipy/) | BSD |
| [sounddevice](https://pypi.org/project/sounddevice/) | MIT |
| [starlette](https://pypi.org/project/starlette/) | BSD-3-Clause |
| [typing-inspection](https://pypi.org/project/typing-inspection/) | MIT |
| [typing_extensions](https://pypi.org/project/typing_extensions/) | PSF-2.0 |
| [tzdata](https://pypi.org/project/tzdata/) | Apache-2.0 |
| [uvicorn](https://pypi.org/project/uvicorn/) | BSD-3-Clause |

`av`(PyAV)와 `opencv-contrib-python`의 배포 wheel에는 [FFmpeg](https://ffmpeg.org/legal.html) 등 별도 라이선스(LGPL/GPL)의 바이너리가 함께 들어 있습니다. 이 저장소는 그 바이너리를 재배포하지 않습니다. 앱을 패키지로 묶어 배포하려면 해당 조건을 따로 확인하세요.

## 화면(JavaScript) 패키지

| 패키지 | 라이선스 |
| --- | --- |
| [react](https://www.npmjs.com/package/react) | MIT |
| [react-dom](https://www.npmjs.com/package/react-dom) | MIT |
| [scheduler](https://www.npmjs.com/package/scheduler) | MIT |
| [three](https://www.npmjs.com/package/three) | MIT |
| [vite](https://www.npmjs.com/package/vite) | MIT |
| [@vitejs/plugin-react](https://www.npmjs.com/package/@vitejs/plugin-react) | MIT |
| [typescript](https://www.npmjs.com/package/typescript) | Apache-2.0 |
| [vitest](https://www.npmjs.com/package/vitest) | MIT |

간접 의존성 전체는 `frontend/package-lock.json`에 있습니다.

## 따로 설치하는 프로그램

[Blender](https://www.blender.org/about/license/)(GPL), [Python](https://docs.python.org/3/license.html)(PSF), [Node.js](https://github.com/nodejs/node/blob/main/LICENSE)(MIT). 이 저장소에는 포함되지 않습니다.
