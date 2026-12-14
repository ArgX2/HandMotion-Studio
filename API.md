# P0 localhost contract
http://127.0.0.1:8000/api (Vite port 5173 allowed). JSON except uploads. Frames zero-based inclusive, seconds. HTTP errors use detail.
- POST /videos multipart file -> {id,url,width,height,fps,vfr,duration,times:number[],codec}. url includes /api. GET /videos/{id} same metadata.
- POST /track {video:string,start,end} -> {id,status,done,total,cached}. Poll GET /jobs/{id} until status complete, cancelled or error (error string). DELETE /jobs/{id} cancels.
- GET /raw/{video}?start=0&end=59 -> {frames:[{frame,time,duration,hands:[{side:"Right"|"Left",score,image:number[][],world:number[][]}]}]}. 21 xyz triples. Empty hands on miss.
- POST /rigs multipart file GLB or GET /rigs/{id} (id standard for built-in) -> {id,url,nodes:[{id:number,name,parent:number|null,path}],mapping:Record<string,number>}. Roles wrist, thumb1..3,index1..3,middle1..3,ring1..3,pinky1..3. Right hand default. POST /map {rig, mapping, locked:string[],side:"Right"} -> {mapping,errors:Record<string,string>}.
- POST /axes JSON Clip -> {duration,fps,count,frames:[{time,rotations:Record<string,number[]>|null}],warnings:string[],interpolated:number}. XYZW local absolute keyed by role. POST /glb same body -> binary GLB with selected animation appended last. Clip = {video,start,end,side?:"Right"|"Left",fps?:24|30|60,rig?:string,mapping?:Record<string,number>,selected?:string[],reference?:number,smoothing?:number,gap?:"hold"|"rest"|null}. Defaults Right,60,standard,auto,index1..3,first valid,0.2,null. Smoothing 0..1. Unresolved gaps block GLB.
- PUT /projects/{id} arbitrary JSON object -> same, GET /projects/{id} restores, GET /projects -> string[]. IDs ASCII letters digits _ - up to 64. Save Clip plus locked and UI settings.

- POST /poses accepts Clip and returns {mapping,frames,warnings} at native frame times, before smoothing. Optional Clip.swaps is an array of inclusive [start,end] pairs switching source labels only. The standard target is right-handed. /axes includes per-sample axes, missing, interpolated and the resolved mapping. For valid axis data without a user rig, use standard and omit mapping.
- GET /health -> {ok:boolean}. Installation downloads only dependencies and model. API uses local uploads and content-addressed files.

## T10 · optional composition
- GET /rigs/{id} and POST /rigs also return animations: [{index,name,duration}] in seconds. Select by zero-based index.
- Pass Clip.composite = {"animation":0,"insert":1,"weight":1,"fadeIn":0.1,"fadeOut":0.1} to /axes and /glb. Only animation is required. Defaults insert 0 seconds, weight 1 (0..1), fades 0.1 seconds each. Omit composite for standalone P0. Save it with Clip.
- /axes keeps source sample times and count, returns blended local rotations and axes at these times, plus composite = {animation,insert,end,duration,tracks:[{node,role,times,rotations}]}. Track times are absolute on the base animation. Preview the base at insert + frame.time, then override only listed local quaternions with these LINEAR (shortest SLERP) tracks. /poses stays raw. /glb appends the full combined animation last and retains the original animations.
- The whole insertion must fit. Selected rotation channels must be LINEAR or absent. Unsupported encodings and unresolved gaps return HTTP 422. Other channels stay untouched.
