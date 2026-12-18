# ObliqForge Studio

Studio opens new projects in **Optimize**. Import a static FBX or GLB, choose a preset and select **Optimize and bake**. The local worker preserves the source. Use **Compare to source** to inspect the same detail with the camera held in place, then export. [First model walkthrough](optimize-game-model.md).

## Features and entry points

| Feature | Where in Studio | Handler and contract |
| --- | --- | --- |
| Create or open a project | Welcome screen, File menu, project menu | `Controller::createNamedProject`, `createProject`, `openProject` |
| Import a static model and build a game asset | Optimize → Import 3D model → Optimize and bake | `import_mesh`, `optimize_game_asset`. Choose a preset. Optimization settings provides triangle limits, map sizes and a choice of bake device. |
| Compare the optimizer input and result | Optimize → Compare to source / Back to optimized | Studio holds the current camera and display mode across the two verified artifacts. |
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

The **Photos** tab opens the source-photo sidebar and the separate [reconstruction workflow](photo-reconstruction.md).

## Blender

**Getting started** and **Settings → Tools** check local installation folders, Steam libraries, the workspace tools folder and directories on the process search path. Discovery does not run programs. Check the path before choosing **Use this Blender** or **Browse**. Selecting an unknown build can start it to read its version.

On Windows x64, use **Download Blender or import ZIP** to download the pinned Blender 5.2.3 LTS archive or select the same ZIP offline. The guide verifies its size and SHA-256 and installs it inside the workspace. On other platforms, open the download page, install Blender, then choose the executable. The table records the Windows x64 builds tested with ObliqForge.

| Blender | Distribution and build | Verified |
| --- | --- | --- |
| 5.2.3 LTS | blender.org, `e13b728c6880` | Game optimization, map baking, Studio comparison, and static FBX round-trip |
| 5.3.1 | Steam, `6dba84d904e6` | Studio selection, reference-view API and image dependencies, static FBX export, import and portable ZIP for Buddha LOD0–LOD3 |

You can select other versions. Compatibility outside the table is unverified. If an in-place update replaces Blender with an unknown build, confirm it again in Tools. Queued jobs, retries and scan-processing profiles retain their original tool bindings.

**Settings → Processing** describes Cycles baking and reports the last completed optimizer bake in the current project. Choose the device under **Optimize → Optimization settings**. Auto tries NVIDIA CUDA, AMD HIP and then CPU. A required GPU cannot silently fall back to CPU. Photo profiles have their own hardware requirements. Finding a COLMAP or OpenMVS executable does not qualify a reconstruction profile. Only Blender is required to optimize an FBX or GLB.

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
