# Checking the static game optimizer

Use a fresh local project for each check. Run Blender and asset jobs sequentially. Keep generated inputs and outputs outside the source tree. The examples use PowerShell 7 with a compatible Blender executable in `$blender` and a new scratch path in `$scratch`.

## Geometry and materials

Run `python tests/processing/cycles_devices_test.py` for the device-policy and API tests. They simulate device inventories. Check real hardware with the worker below. Use `--device hip_required` on AMD or `--device cuda_required` on NVIDIA. For fresh GPU maps, compare the native Cycles device trace and the completion record for each map with its SHA-256 in the manifest. Device discovery alone cannot qualify a GPU.

```powershell
python -B tests/processing/game_detail_policy.py
& $blender --background --factory-startup --disable-autoexec --offline-mode --threads 2 --python-exit-code 1 --python tests/processing/game_adaptive_test.py
& $blender --background --factory-startup --disable-autoexec --offline-mode --threads 4 --python-exit-code 1 --python tests/processing/game_geometry.py
& $blender --background --factory-startup --disable-autoexec --offline-mode --threads 4 --python-exit-code 1 --python tests/processing/game_materials.py -- --output "$scratch/materials"
```

The geometry test compares edge and overlap counts with reference implementations. To compare full measurements with a previous implementation, append `-- $previousGeometryPy $preparedFolder $uvFolder` to the first command. The material check creates a three-face GLB with an untextured part, a normal-only material and a tinted unlit texture. It checks the saved preview, the bake shader, a midtone color patch, missing UV rejection and sample bounds.

## Running worker

Start an isolated local worker with Blender configured and the matching processing package. Put the test input inside a configured read root. Set `$cli`, `$runtime`, `$inputFile` and `$newProject` to the CLI executable, runtime directory, input model and a new directory under a write root. Do not use an existing project.

```powershell
python tests/e2e/game_optimizer.py --cli "$cli" --runtime "$runtime" --source "$inputFile" --project "$newProject" --profile quality --size 1024 --device cpu_only
```

For a detailed static model, use a fresh directory with `--profile game --limit 25000 --size 2048 --device gpu_required`. Use `--expect-guard` only for a model with a known unstable tangent frame after collapse. Use `--expect-sparse` when the model has thin faces with known coverage gaps. The test checks input integrity, invalid settings, import idempotency, source discovery, device selection, round-trip textures, file hashes and repeat-job reuse. It leaves the worker running and retains the project.

## Review at a fixed camera

In Studio, open the optimized result and compare it with the source. Check the silhouette in **Solid**, inspect holes and seams in **Base color**, then examine surface detail in **Material**. Use **Wireframe** for the triangle distribution. Change one setting at a time and confirm the open export is identified as an earlier result. Return to the original settings and verify the current result matches.

Use `--expect-redistribution` on a known eligible Game ready fixture to require a selected adaptive target. The test checks the paired split and collapse counts, error on held-out points and both surface directions. To compare versions, keep the source hash, profile, texture resolution and actual triangle count identical. Capture both meshes at the same camera transform with their baked materials and with the same plain material. Inspect local outliers even when P95 improves.

For bake comparisons, match source hashes, optimized geometry, UVs, map size and device. Compare the original hit masks, normal maps and only the previously covered pixels of color and AO. Read `processing.bake.maps.color.supplement` in the manifest. `filled_centers` counts previously missed triangle centers that now have a supplemental sample. The primary mask, angular tests and geometry measurements remain separate. A valid black texture can be intentional. Use the hit mask to distinguish missing samples from black paint.
