**English** | [한국어](README.ko.md)

# HandMotion Studio

**A local web app that turns a video of your hand into first-person (FPS) arm and hand animation.**

It analyses hand footage shot with a phone or any camera, converts it into finger, wrist and arm motion on a 3D rig, lets you correct it on screen, and exports files you can keep working on in Blender or Unreal Engine. Videos and models are processed on your own PC. The exceptions are two optional features: [AI fix](#5-ai-fix-optional) (images are sent only after you review them and press the button) and [AI agent control](#6-let-an-ai-agent-drive-the-app-mcp) (works only if you register it).

> The app's interface is in Korean. This page gives the Korean label next to each button.

## Filming guideline for source footage

Most of the quality is decided by the footage. Fingers that are hidden or blurred are filled in by estimation, so filming well is faster than fixing later. Most important first.

| # | Topic | Do this | Why |
| --- | --- | --- | --- |
| 1 | Angle | Keep fingers from hiding each other. If you can, film from the height and direction of the first-person view you want | Hidden fingers and fingers pointing at the camera are wrong most often |
| 2 | Frame rate | 60 fps | The strike of a finger snap lasts 2 to 3 frames and is easily missed at 30 fps |
| 3 | Shutter and light | 1/250 s or shorter, with light to match | Joints cannot be found on a smeared finger |
| 4 | Camera | Fixed, on a tripod or similar | Camera movement is read as hand movement |
| 5 | Framing | Whole hand and wrist in the picture all the time | Tracking breaks where they leave it |
| 6 | Background, sleeves | Plain background in a colour unlike your skin, sleeves above the wrist | Makes the outline of the hand and the wrist clear |
| 7 | Head and tail | Hold an open hand still for about a second before and after the move | Steadier start and end poses, easier trimming |
| 8 | Takes | Repeat the same move several times | You can pick the take that tracked best |

## What it does

![Correction view](docs/images/main.png)

- **Video to motion**: tracks the right hand, the left hand or both in any part of an MP4/MOV. Interpolated and low-confidence parts are coloured on the timeline.
- **Applied to a rig**: bones are mapped automatically on the built-in UE5 mannequin, a basic hand rig, or your own GLB/FBX model.
- **Correction**: wrist rotation and position (drag a 3D handle), elbow direction (overall or per section), finger bend.
- **Key poses** (new): reduces the tracked motion to the few poses that matter and joins them the way a hand moves. [How to use](#7-refine-with-key-poses)
- **Export**: `.blend`, UE5 FBX, FBX, GLB, JSON.
- **AI agent control**: agents such as Claude Code and Codex can analyse, edit and export for you over [MCP](#6-let-an-ai-agent-drive-the-app-mcp).

The footage comes from a single camera, so positions in depth are **estimates**. Expect to correct the result.

## What's new

### 2026-12-29

**Key poses** ([how to use](#7-refine-with-key-poses))
- **Extraction**: keeps only the poses where the hand stops or turns instead of every frame. Fingers, wrist and arm have their own keys.
- **Acceleration and elasticity**: poses are joined by Bezier curves fitted to the filmed speed, and inertia carries the hand slightly past a pose and back.
- **Wrist snap**: finds the moments the wrist was flicked and keeps their speed and timing.
- **Human flow**: the hand no longer freezes on arrival. The small movements of the filmed hand are laid back on top, without the shaking.
- **Muscle tension**: bracing before a move, squeezing and letting go, fingers dragging their neighbours, wrist and fingers pulling on each other.
- **Refining with AI**: writes a pose list, comparison pictures and a guide (`AI_GUIDE.md`) that AI agents can read, plus three new MCP tools.
- **Finger snap tool**: `python -m tools.snap` finds finger snaps in a video and rebuilds them.

**Installer and English README**
- [HandMotionSetup.exe](#installation-windows) installs the app together with the programs it needs.
- The README is now in English by default, with a separate Korean version.

**Interface and fixes**
- Tidier layout. The source video window can be moved and resized, and analysis warnings are in Korean.
- Fixed: loading a saved left-hand project could overwrite its bone mapping with the right-hand one.

## Installation (Windows)

### With the installer (recommended)

1. **[Download HandMotionSetup.exe](https://github.com/ArgX2/HandMotion-Studio/raw/main/HandMotionSetup.exe)** and run it. It works on 64-bit Windows 10 / 11.
2. Choose the folder and whether to install Blender, then press **Install**.
3. When it is done, press **Start the app** or open the desktop shortcut.

What the installer does:
- Installs **only what is missing** of Python 3.13, Node.js, the Visual C++ runtime and Blender, from their official sites. Each file is checked against its SHA-256. If administrator permission is needed, you are asked once.
- Downloads the app and prepares the Python packages, the hand tracking models and the screen. With Blender it downloads about 1 GB and needs 5 GB of free space.
- Updates the app to the latest version when you run it again. Your work in the `.data` folder is not touched, but changes you made to the app's own code files are overwritten. Close the app before updating.

The program is not code-signed, so Windows may show "Windows protected your PC". Choose **More info → Run anyway**. The source is in [installer/Setup.cs](installer/Setup.cs), and you can build it yourself with `installer\build.cmd`.

### By hand

| Program | Version | Notes |
| --- | --- | --- |
| Windows | 10 / 11 | |
| [Python](https://www.python.org/downloads/windows/) | **3.13** | Include the Python Launcher (`py`) |
| [Node.js](https://nodejs.org/) | 24 (with npm) | Builds the screen |
| [Visual C++ runtime](https://aka.ms/vs/17/release/vc_redist.x64.exe) | latest | Most PCs already have it |
| [Git](https://git-scm.com/) | any | A ZIP download works too |
| [Blender](https://www.blender.org/download/) | 3.6 or later (checked with 5.3) | Optional. Only for `.blend` and FBX |

```powershell
git clone https://github.com/ArgX2/HandMotion-Studio.git
cd HandMotion-Studio
.\start.cmd
```

You can also double-click `start.cmd`. **The first run needs an internet connection** and prepares the following:

1. The `.venv` environment and the Python packages
2. Google's Hand Landmarker model (`hand.task`), checked with SHA-256
3. A fallback hand detector (`rtmdet_hand.onnx`); the app works without it
4. The screen, then the server at `http://127.0.0.1:8000`, and opens the browser

### Stopping and updating

Stop the app with `Ctrl+C` in the console window. To update, run the installer again, or with a git checkout run `git pull` and start `start.cmd` again.

If Blender is not in its default location, set the path before starting:

```powershell
$env:HANDMOTION_BLENDER = 'D:\Blender\blender.exe'
```

## How to use

### 1. Load a video

![Start screen](docs/images/start.png)

Choose an MP4/MOV under **1 · 영상** (Video) on the left. **최근 작업 계속** (Continue recent work) reopens earlier work.

Read the [filming guideline](#filming-guideline-for-source-footage) before you film.

### 2. Choose the section and hand, then analyse

- Under **2 · 구간 · 손** (Section · Hand), set the first and last frame (keys `I` / `O`) and pick `오른손` (right), `왼손` (left) or `양손` (both).
- Pick the **카메라 구도** (camera view): `1인칭` (first person) if the camera sees the hand as your own eyes would, `3인칭` (third person) if it was filmed from the front.
- Under **3 · 대상 선택** (Target), choose the rig to export (default: UE mannequin).
- Press `선택 구간 분석` (Analyse section) above the timeline. The result is stored, so correcting does not require another analysis.

### 3. Correct

![Hand correction](docs/images/correction.png)

In the **손 보정** (Hand correction) tab on the right, switch on `회전` (rotate) or `이동` (move) and drag the handle in the 3D view, or type numbers. The arm follows when you move the wrist.

<img src="docs/images/elbow-fingers.png" alt="Elbow direction and finger bend" width="338">

- **팔꿈치 방향** (elbow direction): minus is towards the body, plus is away from it. Sections can have their own values.
- **손가락 구부림** (finger bend): bends or straightens one finger or all of them. `제한됨` (limited) means a joint limit was reached.
- **관절 함께** (joints together, per finger): off (default), each joint follows the tracking; on, the joints of that finger bend together. Finger joints never bend backwards.
- **옆·뒤·비틀림 잠금** (lock sideways, backwards and twist; off by default): the tip and middle joints only bend and straighten, the knuckle moves up to 20° sideways (never past the next finger) and 20° backwards. Bending limits are 90°, 110° and 90° from the knuckle on; the base of the thumb is excluded. For moves such as crossed fingers, exempt a section and its fingers.
- **구간별 손가락 수정** (finger fix per section): fills one finger over chosen frames from the poses around it, or bends and straightens it there.
- `Ctrl+Z` undo, `Shift+Ctrl+Z` redo.

`Space` play, `←` `→` step through frames, `L` loop the section.

### 4. Export

![Export settings](docs/images/output.png)

Press **내보내기** (Export) at the top right, choose the format and frame rate, and save. The section, file name and more are under **출력 상세** (Output details) in the same window.

| Purpose | Format |
| --- | --- |
| Keep working in Blender | `Blender 편집용 (.blend)` |
| Unreal Engine 5 | `UE5 FBX` (import inside UE is not verified yet) |
| Other tools, web | `FBX (Y 위)` (Y up) · `GLB` · `축·회전 JSON` (axes and rotations) |

### 5. AI fix (optional)

Pick a part of the video and **an AI redoes the finger motion there.** You need the CLI and an account of the AI you choose at the top of the **AI 수정** (AI fix) window: [Codex](https://github.com/openai/codex) (OpenAI), [Claude Code](https://claude.com/claude-code) (Anthropic) or [Antigravity CLI](https://antigravity.google) (Google Gemini, install it yourself). It works with a single hand, left or right.

1. Press **AI 수정** above the right panel and choose the AI. If its CLI is missing or signed out, an install or sign-in window opens.
2. Watch the video, choose the part with the yellow handles and press **보낼 장면 확인** (Review images to send).
3. Check the hand images (12 at most, fewer for short parts) and press **(AI company)에 N장 보내기** (Send N images).
4. Check the result and press **결과 적용** (Apply). `Ctrl+Z` or **이 구간 AI 수정 제거** (Remove AI fix here) in the same window takes it back. Exports include it.

**The cropped hand images are sent to the company of the AI you chose**, and usage counts on that account. Antigravity CLI keeps its conversation in its own folder on this PC. The AI can be wrong. It does not change the wrist or arm.

### 6. Let an AI agent drive the app (MCP)

Agents that support MCP, such as Claude Code and Codex, can operate the app directly. Example: *"Analyse frames 120 to 300 of this video, fix where the index finger jumps, and export a UE5 FBX."* Finish the installation first.

- **Claude Code**: started in the app's folder, it asks whether to use the `handmotion` server from `.mcp.json`.
- **Another folder or agent**: register it with both paths changed to where the app is.

```powershell
claude mcp add handmotion -- D:\HandMotion-Studio\.venv\Scripts\python.exe D:\HandMotion-Studio\src\agent\mcp_server.py
codex mcp add handmotion -- D:\HandMotion-Studio\.venv\Scripts\python.exe D:\HandMotion-Studio\src\agent\mcp_server.py
```

Restart the agent after registering and just tell it what to do. If the app server is off, it is started automatically.

```text
Open D:\videos\hand.mp4, look at the hand motion and tell me what looks wrong.
Continue my latest work, fix where the fingers jump and save it as agent-fix.
Turn the left elbow 10 degrees outwards and export a GLB.
```

Agents usually work in this order: **open → read the report → `look` at pictures → fix → look again → save or export**. Frame numbers are those of the source video, from 0. Exports go to `.data/exports` unless a path is given.

| Tool | What it does |
| --- | --- |
| `open_video` | Open a video and track the hand in a section |
| `list_projects`, `open_project` | Continue saved work, autosaves included |
| `get_report` | Settings, missing or uncertain parts, jumping joints, warnings |
| `look` | Pictures of the detected hand, the result from the video's viewpoint, and the arm from the side |
| `adjust`, `undo` | Change the section, hand, wrist, elbow or fingers, and take it back |
| `keyposes_make`, `keyposes_show`, `keyposes_edit` | Reduce to [key poses](#7-refine-with-key-poses), check them as a table and pictures, fix poses and timing |
| `save`, `export` | Save a project the screen can load; export `.blend`, FBX, GLB, JSON |

- An agent's work does not appear on an open screen by itself. Type the name it used for `save` into the project field and press **불러오기** (Load).
- What an agent reads (numbers, warnings, `look` pictures) is **sent to that agent's AI company**. By default `look` pictures contain no video pixels, only joints and bones. To show it the cropped hand footage too, add `--send-video` to the end of the registration command.

### 7. Refine with key poses

Tracking gives a value for every frame, which is hard to edit and carries some shaking. Key poses keep only `1`, `5` and `3` of a movement like `1 2 3 4 5 4 3` and rebuild what lies between. This works with **one hand only** and not together with compositing onto an existing animation.

1. Analyse the video and finish any **손 보정** (Hand correction). If you change the section or corrections later, extract again.
2. In the **핵심 자세** (Key poses) tab on the right, choose the **추출 정도** (level of detail) and press **핵심 자세 추출** (Extract key poses). The 3D view shows the result at once; switch off **3D 화면에 적용** (Apply to 3D view) to compare with the tracking.
3. Set the overall feel. Each goes from 0 to 200%, and 100% is the natural default.

| Setting | Effect |
| --- | --- |
| 손가락 탄성 (finger elasticity) | How late fingers start and how far they run past a pose before returning |
| 손목 스냅 (wrist snap) | The counter-move before a flick of the wrist and the settling after it |
| 사람 흐름 (human flow) | The small movements of the real hand that remain while it holds still |
| 근육 텐션 (muscle tension) | Bracing and squeezing, fingers dragging neighbours, wrist and fingers pulling on each other |

4. Pick a pose in the list to edit it: how far each finger is closed, the speed to the next pose, its time; or delete and add poses. **되돌리기** (Undo) takes a change back.
5. Press **Blender·UE5 파일 만들기** (Make Blender and UE5 files; needs Blender). Note that **내보내기** (Export) at the top right saves the motion without key poses.

The files are written to `.data/keyposes/<name>`.

| File | Contents |
| --- | --- |
| `motion.blend` | Blender file with a key per pose. Elasticity, snap, flow and tension are on a separate NLA strip named `Elasticity` |
| `motion_ue5.fbx`, `motion.glb` | The finished motion |
| `keyposes.json` | The poses and timing. Commands edit this and rebuild the other files from it |
| `keyposes_video.png` | Video and result side by side for every key pose |
| `AI_GUIDE.md` | A guide to give to an AI that refines the motion |

**Leave it to an AI**: agents with MCP registered can simply be told. Ask any other AI to read `AI_GUIDE.md` in that folder first. `keyposes_video.png` contains video images; showing it to an online AI sends them to that company.

```text
Reduce my latest work to key poses, fix the fingers that differ from the video and save it as snap-v1.
```

**On the command line**

```powershell
.venv\Scripts\python.exe -m tools.keyposes make snap-v1 --video D:\videos\hand.mp4 --side Left
.venv\Scripts\python.exe -m tools.keyposes show snap-v1
.venv\Scripts\python.exe -m tools.keyposes edit snap-v1 changes.json --as snap-v2
```

An example `changes.json` that straightens the index finger of the third pose and raises muscle tension to 150%. Commands count poses from 0, one less than the number on screen.

```json
[{"op": "bend", "key": 2, "finger": "index", "percent": 5}, {"op": "feel", "tension": 1.5}]
```

**Limits**: the result can hardly be better than the tracking. A wrongly tracked pose is quicker to fix by hand or film again. Fingers may overlap a little in a fist, and playback inside Unreal Engine has not been checked yet.

## Where things are stored

Copies of uploaded videos, the analysis cache, projects and key poses are kept in the `.data` folder inside the app's folder. Your original videos are never changed. If you need the space, stop the server and delete it; your projects go with it.

## Development

```text
src/          server code
  api/        HTTP API (server.py, ai.py, keys.py)
  ai/         connection to the AI CLIs, choice of images to send
  agent/      MCP server for AI agents
  capture/    hand tracking in video
  core/       rig, interpolation and filters, compositing, output, checks, errors
  arm/        arm IK, wrist and finger correction, reach, camera coordinates
  refine/     key poses, elasticity, snap, flow and tension, finger snaps
  export/     FBX and .blend conversion (with Blender scripts)
tests/        backend tests
tools/        build, batch conversion and checks (python -m tools.convert --help)
frontend/     screen (React · three.js)
installer/    source and build script of HandMotionSetup.exe
```

```powershell
.\start.cmd server                 # server only, no browser
.\start.cmd test                   # backend tests
npm.cmd --prefix frontend test     # screen tests
```

To use another port, set `$env:UVICORN_PORT = '8010'` and run `.\start.cmd server`.

## Documentation

- [Detailed guide](docs/GUIDE.md) (Korean): behaviour of each feature, limits, troubleshooting
- [API](API.md)
- [Development status](docs/HANDOFF.md) (Korean)

## Credits

- Hand tracking: [MediaPipe Hand Landmarker](https://ai.google.dev/edge/mediapipe/solutions/vision/hand_landmarker) (Google, Apache-2.0)
- Fallback hand detection: [RTMDet-hand](https://github.com/open-mmlab/mmpose/tree/main/projects/rtmpose) (OpenMMLab, Apache-2.0)
- 3D view: [three.js](https://threejs.org/) (MIT) · [React](https://react.dev/) (MIT)
- Server and maths: [FastAPI](https://fastapi.tiangolo.com/) (MIT) · [NumPy](https://numpy.org/) · [SciPy](https://scipy.org/) · [OpenCV](https://opencv.org/) · [PyAV](https://github.com/PyAV-Org/PyAV)
- Smoothing: [1€ Filter](https://gery.casiez.net/1euro/) (Casiez, Roussel, Vogel, CHI 2012)
- File conversion: [Blender](https://www.blender.org/) (installed separately)

The full list with licences is in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Licence note

The built-in mannequin `assets/manny.glb` (UE5 `SKM_Manny_Simple`) is © Epic Games and subject to the Unreal Engine EULA. If you have made your own `.data/mannequin.glb`, it is used instead.
