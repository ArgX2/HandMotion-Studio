# 3D viewport: camera, FOV and body styling

## Baseline (before this change, observed in real Chrome on bd56200+solver)
- 머리 시점 disabled OrbitControls: left/middle/right drag and wheel did nothing; the camera sat behind and above the body (external view), not at the eyes.
- 자유 카메라 / 추적 손 확대: left = orbit, **middle = dolly, right = pan** (opposite of the requested middle = pan, right = zoom); wheel zoom worked.
- 머리 시점 + 추적 손 확대 was also non-interactive.
- 머리 시점 re-reset the camera on every resize; the mesh was one uniform opacity (slider only).
- `configureView` mutated the cached head position (`head.sub(pelvis)`); fixed here.

## Behaviour now
- Every 3D view (free, head, hand focus): left drag orbit, middle drag pan, right drag and wheel zoom (also touch).
- 머리 시점: camera at the eye (head-mesh top/front from skin weights, else head bone, else shoulders, else behind the hands), looking along body forward, level with the body up axis. Default horizontal FOV 85°, slider 60–110°. The slider is the *horizontal* FOV; the vertical value is derived from the canvas aspect (clamped to 10–120°, so a narrow portrait panel crops less than a true 85° would).
- The first mouse press or wheel on the head view switches the UI to 자유 카메라 immediately without moving the camera (same framing and FOV, the gesture continues). Clicking 머리 시점 again, or 모델에 맞춤 (in the current mode), resets. Hand focus only affects the free camera.
- Preview-only arm emphasis: arm roots are the upper-arm of each mapped/named wrist (fallback: two parents above the wrist, never past clavicle/spine/neck). Vertices with >= 0.5 skin weight on arm bones keep the model's own opacity; the rest (torso, legs, head) is a second preview mesh at 28% of the slider opacity. Rigs without torso or arm weights (hand-only/standard) keep the uniform opacity. The extra mesh and attribute exist only in the Three.js scene; exported GLB/FBX are written by the server and are unchanged.
