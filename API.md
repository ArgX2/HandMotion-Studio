# P0 localhost contract
http://127.0.0.1:8000/api (Vite port 5173 allowed). JSON except uploads. Frames zero-based inclusive, seconds. HTTP errors use detail.
- POST /videos multipart file -> {id,url,width,height,fps,vfr,duration,times:number[],codec}. url includes /api. GET /videos/{id} same metadata.
- POST /track {video:string,start,end} -> {id,status,done,total,cached}. Poll GET /jobs/{id} until status complete, cancelled or error (error string). DELETE /jobs/{id} cancels.
- GET /raw/{video}?start=0&end=59 -> {frames:[{frame,time,duration,hands:[{side:"Right"|"Left",score,image:number[][],world:number[][]}]}]}. 21 xyz triples. Empty hands on miss. Also returns sides:{Left:number,Right:number} (detected label counts in range) and suggested_side:"Right"|"Left"|null (most frequent label).
- POST /rigs multipart file GLB or GET /rigs/{id} (id standard for built-in) -> {id,url,nodes:[{id:number,name,parent:number|null,path}],mapping:Record<string,number>}. Roles wrist, thumb1..3,index1..3,middle1..3,ring1..3,pinky1..3. Right hand default. POST /map {rig, mapping, locked:string[],side:"Right"} -> {mapping,errors:Record<string,string>}.
- POST /axes JSON Clip -> {duration,fps,count,frames:[{time,rotations:Record<string,number[]>|null}],warnings:string[],interpolated:number}. XYZW local absolute keyed by role. POST /glb same body -> binary GLB with selected animation appended last. Clip = {video,start,end,side?:"Right"|"Left",fps?:24|30|60,rig?:string,mapping?:Record<string,number>,selected?:string[],reference?:number,smoothing?:number,gap?:"hold"|"rest"|null,swaps?:[number,number][],any_hand?:boolean}. Defaults Right,60,standard,auto,index1..3,first valid,0.2,null. any_hand defaults true: a frame with no label match takes the detected hand whose wrist is continuous (normalized distance <= 0.2) with the neighbouring tracked hand, so one-hand footage survives label flips; frames with a label match and frames inside swaps keep the plain side filter. If side has no detections in the range but the other label does, that label is used and a warning "No X hand detected; using the detected Y hand" is returned instead of a 422. Smoothing 0..1. Unresolved gaps no longer block GLB (see below).
- PUT /projects/{id} arbitrary JSON object -> same, GET /projects/{id} restores, GET /projects -> string[]. IDs ASCII letters digits _ - up to 64. Save Clip plus locked and UI settings.

- POST /poses accepts Clip and returns {mapping,frames,warnings} at native frame times, before smoothing. Optional Clip.swaps is an array of inclusive [start,end] pairs switching source labels only. The standard target is right-handed. /axes includes per-sample axes, missing, interpolated and the resolved mapping. For valid axis data without a user rig, use standard and omit mapping.
- GET /health -> {ok:boolean}. Installation downloads only dependencies and model. API uses local uploads and content-addressed files.

## T10 · optional composition
- GET /rigs/{id} and POST /rigs also return animations: [{index,name,duration}] in seconds. Select by zero-based index.
- Pass Clip.composite = {"animation":0,"insert":1,"weight":1,"fadeIn":0.1,"fadeOut":0.1} to /axes and /glb. Only animation is required. Defaults insert 0 seconds, weight 1 (0..1), fades 0.1 seconds each. Omit composite for standalone P0. Save it with Clip.
- /axes keeps source sample times and count, returns blended local rotations and axes at these times, plus composite = {animation,insert,end,duration,tracks:[{node,role,times,rotations}]}. Track times are absolute on the base animation. Preview the base at insert + frame.time, then override only listed local quaternions with these LINEAR (shortest SLERP) tracks. /poses stays raw. /glb appends the full combined animation last and retains the original animations.
- The whole insertion must fit. Selected rotation channels must be LINEAR or absent. Unsupported encodings and unresolved gaps return HTTP 422. Other channels stay untouched.

## Rig structure (arm and shoulder)
- GET /rigs/{id}, POST /rigs and POST /map also return arm:[{role:"clavicle"|"deltoid"|"upperarm"|"forearm",id:number|null,candidates:number[],ambiguous:boolean}], ambiguous:Record<role,number[]> (finger roles with several equally likely bones, left unmapped) and structure:{hand_under_arm,shared_parent,shared_parent_name,wrist_parent,wrist_path}. They follow the requested side. mapping stays finger roles only.
- Names recognised besides the standard ones: Blender/Sketchfab style `f_index.02.R_013`, `thumb.01.L_048`, `hand.R_010`, `palm_*` (skipped), `*_end` (skipped), `forearm.R.001`. The trailing exporter node number is ignored. Arm bones are animated only when Clip.arm.enabled (see below); otherwise /glb adds rotation tracks for the selected finger roles only and the shoulder, arm and the other hand keep their local pose.

## Arm from the shoulder, FBX and error handling
- Clip.arm = {enabled:false, strength:1 (0..1), shoulder:0.35 (0..1), forearm?:nodeId, skip?:("clavicle"|"deltoid")[]}. With enabled, /axes, /glb and /fbx also move clavicle > deltoid > upper arm > forearm so the wrist follows the wrist position seen in the video. Off (default) keeps the old output: finger tracks only, arm at rest. Requires upper arm, forearm and wrist bones; otherwise a warning is returned and the arm stays still. Not used together with Clip.composite.
- The wrist position is an estimate: image position of the wrist plus a metric scale from the landmark spread (image vs world landmarks, assumed 60 degree field of view), taken relative to the first tracked frames, scaled to the rig by wrist-to-middle-knuckle length, smoothed with Clip.smoothing, gaps up to 80 ms interpolated, then limited to the arm's reach (elbow 25..172 degrees, clavicle 18 degrees, deltoid 25 degrees, upper arm swing 150 degrees). Video axes map to rig world as image right = +X, image up = +Y, closer to the camera = +Z.
- Solver: two-bone IK with a minimum-twist elbow pole taken from the rest pose, plus a small clavicle/deltoid share. If the hand sits below the forearm it simply follows. If the hand is a separate branch (Blender/Sketchfab `forearm.X.001 > hand.X` under `_rootJoint`) the branch root gets a rotation (follows the forearm) and a translation track (glued to the reached wrist), so the arm tip and hand never separate. The bind-pose gap between the forearm tip and the hand root is reported in `alignment`.
- /axes adds `arm`: {nodes:[{node,role}], translation_node, frames:[{q:[[x,y,z,w]..one per node], t:[x,y,z]|null}|null per output frame], limited, estimated:true, alignment:{hand_under_arm,aligned,branch_root_name,tip_to_wrist_gap}}. null frames are gaps when Clip.gap is null.
- ArmRow.suggested (in `arm` of /rigs and /map): for the forearm role with several candidates, the one below the upper arm. Pass the user's choice as Clip.arm.forearm; a candidate that is not below the upper arm gives ARM_FOREARM_NOT_CHILD.
- GET /capabilities -> {blender:{available,version,install}, fbx_import, fbx_export, fbx_presets:["default","ue5"], limits:{rig_mb,video_mb,bones}}.
- FBX in: POST /rigs accepts .fbx. A headless Blender reads it and the bone hierarchy is stored as GLB (response `source:"fbx"`, `conversion`), so mapping and output are identical to GLB. FBX out: POST /fbx Clip (+ Clip.fbx_preset "default" = Y up/-Z forward, "ue5" = Z up/-Y forward; FBX unit scale is written by Blender; frame rate = Clip.fps). Without Blender both give 501 FBX_BLENDER_MISSING with install instructions (HANDMOTION_BLENDER may name blender.exe).
- Rig upload response adds `validation`: {ok, errors, warnings, info}. Each entry is an issue {code,message,where,fix,fallback?,data?}. Blocking problems are refused instead (see codes).
- Gaps no longer block /glb and /fbx. Clip.gap null now means automatic: hold the previous pose (the next one at the very start). Clip.strict=true restores the old refusal (OUT_GAP_STRICT). The response header `X-HandMotion-Report` (ASCII JSON) carries {ok, gaps:{frames,missing,ranges,mode,auto,interpolated}, warnings, checked:{channels,keyframes,duration}, arm:{limited_frames,max_reach_error,estimated}|null, fbx?}. Before sending, the written GLB is read back and checked (node count, duration, NaN/Inf, unit quaternions, increasing keyframe times); a failure is OUT_VERIFY_FAILED.

### Error format and codes
Errors are `{"detail": {code, message, where, fix, fallback?, data?, issues?}}` with Korean message/where/fix. `fallback` names an automatic alternative: `standard` (built-in hand), `numeric` (/axes JSON), `exclude` (exclude data.exclude bones), `fingers_only` (arm off), `convert` (re-export the file), `glb`, `hold`. Older plain-string details (video decoding, ranges) and the per-role mapping dictionary of /axes remain. Unexpected failures return HTTP 500 with code INTERNAL and no message from the cause or stack trace (it is only logged).

| code | HTTP | meaning |
|---|---|---|
| FILE_EXTENSION, FILE_EMPTY, FILE_MAGIC | 422 | wrong extension, empty file, content is not GLB/FBX |
| FILE_TOO_LARGE | 413 | over HANDMOTION_MAX_RIG_MB (128) / HANDMOTION_MAX_VIDEO_MB (4096) |
| GLB_TRUNCATED, GLB_LENGTH_MISMATCH, GLB_CHUNK_LENGTH | 422 | header/chunk lengths do not match the file |
| GLB_JSON_INVALID, GLB_VERSION, GLB_EXTERNAL_URI | 422 | JSON unreadable, not glTF 2.0, external buffers |
| GLB_UNSUPPORTED_EXTENSION | 422 | Draco, meshopt, KTX2/WebP required (warning GLB_UNSUPPORTED_EXTENSION_USED when only listed) |
| RIG_NO_JOINTS, RIG_JOINT_MISSING | 422 | no nodes or empty skin; skin joint index without node |
| RIG_INVALID_HIERARCHY, RIG_CYCLE, RIG_TOO_MANY_BONES, RIG_PARSE_FAILED | 422 | bad children, cycle, more than 2048 nodes, unreadable hierarchy |
| warnings: RIG_NO_SKIN, RIG_MULTI_SKIN, RIG_HAS_ANIMATION, RIG_DUPLICATE_NAMES (fallback exclude), RIG_NONUNIFORM_SCALE, RIG_NEGATIVE_SCALE, RIG_MANY_BONES | | accepted, shown in `validation.warnings` |
| RIG_SCALE_UNSUPPORTED | 422 | selected hand bones have mirrored/non-uniform scale or shear (fallback numeric) |
| ARM_ROLES_MISSING, ARM_FOREARM_NOT_CHILD | 422 / warning | arm tracking needs upper arm, forearm, wrist; chosen forearm not below the upper arm |
| FBX_BLENDER_MISSING | 501 | Blender not found |
| FBX_READ_FAILED, FBX_NO_ARMATURE | 422 | Blender cannot read the FBX / no skeleton in it |
| FBX_CONVERT_FAILED, FBX_TIMEOUT | 502 / 504 | Blender failed or took over 180 s while writing FBX |
| OUT_GAP_STRICT | 422 | strict mode and frames without a hand |
| OUT_VERIFY_FAILED | 500 | the written file failed the read-back check |
| REQUEST_INVALID | 422 | request body values invalid |
| INTERNAL | 500 | anything unexpected |

Verification tools (need Blender): `blender_probe.py` dumps a re-imported GLB/FBX and `roundtrip_report.py` compares it with the written animation. Import with guess_original_bind_pose off: Blender's default import moves bones of rigs whose inverse bind matrices of unweighted joints are placeholders.
