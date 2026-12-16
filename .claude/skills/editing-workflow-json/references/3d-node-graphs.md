# 3D node graphs: which socket takes which model

The 3D family was rewritten around **objects, not paths**: nodes pass `FILE_3D_*` handles and `MESH` objects,
and a path string only survives on the deprecated preview node. Reading the socket types off `/object_info`
is the only reliable way to answer "what can this output connect to".

## Socket types you will meet

| type | produced by | consumed by |
|---|---|---|
| `FILE_3D_GLB` / `_FBX` / `_GLTF` / `_OBJ` / `_STL` / `_USDZ`, `FILE_3D` (any) | partner 3D generators (Meshy, Tripo, Tencent), `Load3D`, `Save3DAdvanced` | `Preview3DAdvanced`, `Save3DAdvanced`, `SaveGLB`, `Get3DComponents`, `TripoImportModelNode`, Tencent 3D nodes |
| `MESH` | `Load3D`, `Get3DComponents`, every mesh op (`DecimateMesh`, `RemeshMesh`, `MergeMeshes`, `VoxelToMesh`, …) | mesh-only nodes (below), `SaveGLB`, `Save3DAdvanced` via `MeshToFile3D` |
| `MESHY_TASK_ID` / `MESHY_RIGGED_TASK_ID` | Meshy generate nodes | Meshy follow-ups (`Refine`, `RigModel`, `Texture`, `TextureN1`, `TextureMultiView`) / `AnimateModel` |
| `LOAD_3D`, `LOAD3D_CAMERA`, `LOAD3D_MODEL_INFO` | frontend 3D viewport widgets (`Load3D`, `CreateCameraInfo`) | `Preview3DAdvanced`, `Save3DAdvanced` |

## The nodes, and what each one actually takes

- **`Load3D`** (`Load 3D & Animation`): `model_file` is a **COMBO of files in `input/`** (a path cannot be typed in — drop the file into `ComfyUI/input/` and it appears). Outputs `model_3d` (`FILE_3D`), `model_3d_info`, `camera_info`, plus rendered `image`/`normal`/`mask`/`mesh_path`.
- **`Load3DAdvanced`**: same combo + a `viewport_state` input, outputs the same three 3D handles plus width/height.
- **`Preview3D`** (`Preview 3D & Animation (DEPRECATED)`): the only node whose `model_file` accepts a **STRING** as well as `FILE_3D_*`. Deprecated — it keeps working for old graphs, do not use it in new templates.
- **`Preview3DAdvanced`** (`Preview 3D (Advanced)`): `model_3d` (`FILE_3D_*`, required) + optional `model_3d_info` / `camera_info` + `viewport_state` (`LOAD_3D` widget) + width/height. **It has no path field on purpose** — "no model path" is not a bug to report.
- **`Save3DAdvanced`**: `model_3d` + `filename_prefix` + `viewport_state` + width/height.
- **`SaveGLB`**: its `mesh` input is a union of `MESH` **and** every `FILE_3D_*`, so it doubles as the FBX→GLB converter.
- **`Get3DComponents`**: `FILE_3D_*` → `MESH`. This is the bridge; it is also how you split a multi-part model.
- **Mesh-only nodes** (feed them `Get3DComponents` or `Load3D`, never a `FILE_3D_GLB`): `DecimateMesh`, `RemeshMesh`, `UnwrapMesh`, `PaintMesh`, `MergeMeshes`, `FillHoles`, `WeldVertices`, `MeshSmoothNormals`, `RotateMesh`, `GetMeshInfo`, `ApplyTextureToMesh`, `BakeTextureFromViews`, `BakeAmbientOcclusion`, `MeshTextureToImage`, `RenderMesh`, `RenderUVAtlas`, `VoxelToMesh`.

## Partner families

- **Meshy generate nodes** (`MeshyTextToModelNode`, `MeshyImageToModelNode`, `MeshyMultiImageToModelNode`, …) output four things: `model_file` (**STRING**, the path of the file they wrote), `meshy_task_id`, `GLB`, `FBX`. `model_file` only reaches the deprecated `Preview3D` and text nodes — **wire `GLB`**, never the string.
- **Meshy follow-ups take the task id, not the file** — that is what makes refine / re-texture / rig / animate cheap: they reuse the existing job instead of rebuilding geometry.
- **Tripo**: `TripoImportModelNode` turns a `FILE_3D_*` into a `MODEL_TASK_ID`, and the UV / retopo / texture / mesh-complete nodes take that id.
- **Tencent**: `Tencent3DPartNode`, `Tencent3DTextureEditNode`, `TencentModelTo3DUVNode`, `TencentSmartTopologyNode` take `FILE_3D_*` directly.

## Answering "what can this output connect to"

Do not answer from memory or from a screenshot; enumerate it from the running backend:

```python
import json, urllib.request
oi = json.load(urllib.request.urlopen("http://127.0.0.1:<port>/object_info", timeout=60))
out = oi["<Node>"]["output"]          # e.g. ['STRING','MESHY_TASK_ID','FILE_3D_GLB','FILE_3D_FBX']
type_, names = out[slot], oi["<Node>"]["output_name"][slot]
for name, d in oi.items():
    for sec in ("required", "optional"):
        for iname, spec in (d.get("input", {}).get(sec) or {}).items():
            t = spec[0]
            if isinstance(t, str) and t_ in t.split(","):   # multi-type inputs are comma separated
                print(name, iname, sec)
```

- A STRING output matches hundreds of text inputs — say so instead of listing 400 rows, then give the real 3D consumers.
- Deprecation is in the schema: `oi[type]["deprecated"]` is `true` for `Preview3D`. Flag it in the note when a shipped template still wires it, and offer the `Preview3DAdvanced` replacement (it needs a `viewport_state` widget value, so it has to be re-authored in the UI, not patched headlessly).
- Two savers for one model (e.g. `Save3DAdvanced` + `SaveGLB` on the same output) is redundancy worth calling out: name each one after the format it writes, or drop one.
