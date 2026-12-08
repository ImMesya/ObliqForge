# Photo masks (Stage3C)

The existing worker owns photo import, immutable mask publication and reconstruction. The Qt editor and CLI/MCP call the same typed operations. Capability metadata describes implementation; execution and qualification are recorded separately in the Stage3C reports.

1. Open a project and import its JPEG/PNG photographs. The Photo masks panel lists stable image IDs, thumbnails, upright dimensions and mask state.
2. Preview a mask directory mapping, or select a photograph and use Exclude/Restore brush and filled polygon. Brush radius is in image pixels. Fit, zoom, pan and overlay do not alter the mask or processing keys. Undo/redo applies to the active frame. Save/discard prompts protect unsaved changes when switching frames.
3. Save frame drafts, then publish the set. Every photograph must have a mask or an explicit unmasked choice. Publication creates an immutable version; edits create another version.
4. Select a `cuda-masks-v1` or `cpu-masks-v1` profile and a published set. Review the plan and submit reconstruction. A new mask content version requires new features/SfM and downstream work. Running jobs and retries retain the original set and photo bindings.
5. Open the produced textured master in the normal model viewer. Photo masks do not promise a watertight object or perfect removal of all background geometry. Mesh cleanup remains a separate explicit operation.

## Import and coordinate contract

Canonical files are grayscale binary PNG:255keep,0ignore. Color, palette and alpha masks are rejected. Gray masks require an explicit threshold policy; the original import is preserved separately. PNG dimensions must match the EXIF-upright photo frame. Identical masks can bind to different image IDs; filenames alone never establish identity.

Transfer JSON example (all project images must be represented):

```json
{
  "schema_version": 1,
  "coordinate_frame": "exif-upright-v1",
  "name": "Object masks",
  "images": [
    {"image_id":"<original-photo-sha256>","state":"masked",
     "mask_path":"masks/frame.png","mask_sha256":"<png-sha256>","binary_policy":"strict"},
    {"image_id":"<another-photo-sha256>","state":"unmasked"}
  ]
}
```

Only configured local read/transfer roots are accepted. Use an absolute transfer-manifest path and its SHA in `import_mask_set`. No base64 or executable payloads are accepted. `plan_mask_import` prioritizes `<image_id>.png`, then the original full relative filename plus `.png`; ambiguous matches are reported. Export writes a new portable directory with canonical masks, bindings and a reusable import manifest.

Original RGB and EXIF bytes remain unchanged. Qt displays EXIF-upright pixels; COLMAP3.12.6 and OpenMVS consume raw encoded pixel geometry. The adapter inversely applies the pinned Qt orientation to the mask before feature extraction. After SfM, each final undistorted camera ray is mapped through the original camera model and sampled with nearest neighbor. The result is ANDed with camera geometric validity, with no RGB-black heuristic or default erosion. Supported original models are SIMPLE_PINHOLE,PINHOLE,SIMPLE_RADIAL,RADIAL; unsupported models fail before MVS.

COLMAP filters saved keypoint centers; this does not prove descriptor footprints stay within masks. CPU OpenMVS masks reference estimation coordinates. CUDA applies the mask to calculated depth/normal/confidence before saving/fusion; it does not skip all excluded GPU computations. Texturing uses explicit persisted mask bindings and the patched local ignore-label parameter. True black RGB remains a valid color. ROI remains disabled and depth gap interpolation is explicitly0.

## Commands

Use request JSON files with the existing CLI:

```powershell
pwsh -NoProfile -File scripts/build-3C.ps1 -Jobs 2
.local/mcp/venv/Scripts/python.exe -B scripts/start-worker-3C.py
out/build-3C/obliqforge-cli.exe --runtime .local/runtime-3C list_photos --params-file photos-request.json --json
out/build-3C/obliqforge-cli.exe --runtime .local/runtime-3C import_mask_set --params-file import-request.json --json --wait
out/build-3C/obliqforge-cli.exe --runtime .local/runtime-3C plan_pipeline --params-file plan-request.json --json
out/build-3C/obliqforge-cli.exe --runtime .local/runtime-3C reconstruct --params-file reconstruct-request.json --json
out/build-3C/obliqforge.exe --runtime .local/runtime-3C --project "<project-directory>"
```

Plan parameters:

```json
{"project_id":"<project-uuid>","profile":"cuda-masks-v1","fixture":"custom",
 "mask_set":{"artifact_id":"<mask-set-uuid>","manifest_sha256":"<manifest-sha256>"}}
```

Reconstruct adds an `idempotency_key`. For the explicit unmasked control, omit `mask_set` and use `mask_mode:"unmasked"`; camera validity is still applied. Historical profiles reject mask parameters instead of ignoring them. `mask_set_info`, `list_photos`, `list_mask_sets` and mapping previews use pages of at most100. MCP returns metadata only; local editor viewing is not permission to transmit photographs or previews.
