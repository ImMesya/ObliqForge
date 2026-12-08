# ObliqForge Studio

Studio runs in the existing Qt Quick 6.8.5 app. The local worker supplies project, job, and result states. The viewer uses Qt Quick 3D and the existing artifact loader.

## Features and entry points

| Feature | Where in Studio | Handler and contract |
| --- | --- | --- |
| Create or open a project | Welcome screen, File menu, project menu | `Controller::createNamedProject`, `createProject`, `openProject` |
| Import a folder or individual files | Source photos → Add photos | `Controller::importPhotos`, `PhotoWorkspace` |
| Build from a photo set or eight reference views | Build → Method | `buildScanModel`, `buildReferenceModel`, `selectReferenceViews`. Older workers expose `reconstruct`. |
| Choose or customize Quality, Balanced, and Game ready | Build → Quality preset and Advanced | `mesh_profile`, `triangle_limit`, `texture_size` |
| Build a scan master, select a CPU/CUDA profile, and choose a mask policy | Photo set → Advanced | `planReconstruction`, `reconstruct`, `reconstructMasked`. Studio shows qualification status. |
| Edit, import, or publish photo masks | Source photos → Add photos → Photo masks, or Edit → Photo masks | `PhotoMaskPanel`, `PhotoWorkspace`, `requestPhotoMasks` |
| View the model and source photos | Model → Textured, Wireframe, Fit, or projection controls. Photo → Fit or 100% | `Viewer`, `LodView`, and files from `PhotoWorkspace`. The grid and axes follow the camera. The 100% view uses the selected photo's pixel dimensions. |
| Clean up or simplify a mesh, create editable quads, lay out UVs, or bake maps | Prepare → Select an operation | `ProcessingPanel`, `Controller::processArtifact` |
| Build, open, or view LODs | Prepare → Levels of detail. File → Open portable LOD. LOD menu in Model | `LodPanel`, `lod_generate`, `LodView` |
| Inspect geometry and compare variants | Prepare → Inspect geometry | `ProcessingPanel`, `Viewer`, and metadata from the selected artifact |
| Export GLB, OBJ, or both from a baked mesh | Export… → GLB or OBJ | `export_asset` passes options to the existing exporter. The worker publishes a new result. |
| Export FBX from a verified runtime asset or LOD set | Export… → FBX → Verify source → Export | `list_export_profiles`, `plan_export`, `submitPlannedExport`. The plan is bound to the selected source hash. |
| Select a result, open its files, or verify its integrity | Results, or Prepare → Open result folder | `openArtifact`, `showModelFiles`, `verifyArtifact` |
| Follow a job, read its logs, or cancel it | Tasks / Logs, or the active Build view | `list_jobs`, `job_logs`, `cancel_job`. Progress and stages come from worker records. |
| Configure Blender and inspect COLMAP and OpenMVS paths | Settings → Tools | `inspectBlenderLocation`, `chooseBlender`, and the local recommended profile configuration |
| Check the worker and reconnect | Settings → Processing / Diagnostics | `get_capabilities`, `retryConnection`, and the current job log |

For FBX, Studio uses the existing workflow to verify the source and select its profile, units, and axes. The worker determines where to publish exports. For a published export, the dialog opens the selected result folder. The unknown-scale flag, historical quality warnings, and Unreal status come from the source and profile.

## Blender

Use **Settings → Tools → Browse** to select an installed Blender. On Windows x64 the setup guide also offers the Blender 5.2.3 LTS ZIP. The table records the Windows x64 builds tested with ObliqForge.

| Blender | Distribution and build | Verified |
| --- | --- | --- |
| 5.2.3 LTS | blender.org, `e13b728c6880` | Studio selection, reference-view API and image dependencies, static FBX export and import |
| 5.3.1 | Steam, `6dba84d904e6` | Studio selection, reference-view API and image dependencies, static FBX export, import and portable ZIP for Buddha LOD0–LOD3 |

You can select other versions. Compatibility outside the table is unverified. After an in-place Steam update, new jobs use the current Blender at the saved path. Queued jobs, retries, and scan-processing profiles retain their original tool bindings.

## Interface language

Studio offers English, Russian, Ukrainian, German, and French under **Settings → General → Interface language**. English is the default. Language changes take effect immediately and are saved to `studio-language.json` in the local runtime directory. The portable LOD viewer uses that preference when launched from the same installation.

Studio's catalogs are in `src/desktop/i18n` and are embedded in the executable. Catalog keys match the English `qsTr()` strings and the marked controller messages. Windows provides the native dialogs. Logs, filenames, and structured worker data retain their original values.

## Build

Use the [portable build instructions](releases.md#build-locally) for a fresh checkout. If you already prepared the Windows Qt SDK under `.local/qt-1b/install` with `scripts/qt-1b.ps1`, you can use the development preset:

```powershell
./scripts/build-3D.ps1 -Preset win-studio -Jobs 2
./scripts/start-desktop.ps1
```

The `win-studio` preset uses the separate `out/build-studio` directory. The launch script opens that build. Test results and screenshots are stored outside the source tree.
