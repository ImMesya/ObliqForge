# Your first game asset from your own photos

This walkthrough uses ObliqForge Studio on Windows to make a static prop for Unreal Engine. The example is a stone with a 10,000-triangle model and 2048 × 2048 textures.

## If you have named views of the object

Include `front`, `back`, `left_front`, and `right_front`. Optional `left`, `right`, `top`, `bottom`, and `high_angle` views constrain the shape and add captured color. With a partial set the app infers depth and extrapolates color on hidden surfaces. PNG and JPEG are supported, including names such as `01_front.png`. Keep the entire object in frame on a plain or transparent background. Save the files upright so no metadata rotation is required. In side views, the top of the object points up. In the top view, its front points toward the bottom of the image.

Use **Add photo folder…** to import the folder for one object. Overview sheets `00_sheet.png` and `00_sheet_original.png` can remain beside the views. If `05_left_large.png` and `06_right_large.png` are present, the app prefers them to standard side views. Confirm that the main panel uses **Reference views**.

Under **Mesh profile**, select **Game ready** for a prop, **Balanced** for a first preview, or **Quality** to retain the most detailed source mesh. You can start with the selected preset. If your project has a target budget, enable **Customize limits**, set **Maximum triangles**, and use **Color texture size** if needed. An empty budget and **Automatic** let the algorithm select values.

| Profile | Mesh | Default color map |
|---|---|---|
| Balanced | Simplifies the mesh with a stricter shape tolerance than Game ready. | 2048 × 2048 |
| Game ready | Merges flat regions and simplifies connected parts separately. | 1024 × 1024 |
| Quality | Retains the reconstruction triangles with the automatic budget. | 4096 × 4096 |

You can set the map size and triangle budget independently. If the requested limit cannot be reached within the preset's tolerances, **Jobs** shows the reason. For sharper lettering on a prop, keep **Game ready** and select a 2048 color map.

Select **Build**, wait for the job to finish in **Jobs**, then select **Open finished model**. **Show model files** opens the result folder. It contains a standalone GLB and a ZIP with FBX, OBJ, and the color texture. Extract the entire archive for FBX. Use **Build** again to build a new version after updating the app. Retrying an old job uses its saved algorithm version.

This mode matches silhouettes and visible through-holes. For a narrow vertical insert in a wide base, it also looks for the socket edge in the side views. Inspect the model from behind and above. Hidden recess depths, fine details, and physical size are approximate. Color includes the lighting in the source images. Use photogrammetry for a set of overlapping real photos.

## 1. Photograph the object

Choose a matte stone with visible markings or a small worn figurine. Keep it stationary in diffuse light and walk around it with the camera. For a first attempt, take three rings of 20–30 frames at object height, from above at an angle, and from the lowest useful angle. Aim for 70–80% surface overlap between neighboring frames. A few angled shots between rings help connect the top and sides.

Use one lens and zoom setting. Lock exposure, white balance, and, if the distance to the subject is fairly constant, focus. Inspect several frames at full size for sharpness. Record a physical measurement in centimeters, such as the object's height, to use in Unreal. A simple first subject is a prop whose base rests on a surface in the game. The camera cannot see the covered underside. [Epic camera movement guide](https://dev.epicgames.com/documentation/en-us/realityscan-mobile/Photogrammetry-Camera-Movement)

## 2. Open ObliqForge and verify Blender

Start `obliqforge.exe` from the extracted archive or follow the [Studio build instructions](desktop-studio.md#build). Studio starts the worker or connects to the current workspace.

Under **Settings → Tools**, choose your Blender executable. Check that the executable and FBX modules are verified. The worker uses this setting for new Studio, CLI, and MCP jobs. For a photo set, also confirm that your workspace has a prepared COLMAP/OpenMVS profile.

## 3. Create a project and import photos

1. Enter the object's name in **Project name** and select **Create project**. The app creates the project folder. Use **Choose a project…** to continue an existing project.
2. Use **Add photo folder…** for a folder or **Add files…** for individual JPG/PNG files. The folder may be in Downloads or on another local drive. The app copies the selected images. Convert HEIC to JPEG first and preserve orientation.
3. Wait for the photo count and import completion in **Jobs**. Photos outside the project are stored in a local copy so the worker can repeat the job. This configuration reserves 20 GiB of free space.

## 4. Select a profile and build the model

For overlapping photos, choose **Photo set** under **Build** and select a mesh preset.

| Profile | When to use it | Default map size |
|---|---|---|
| Quality | For close-ups. Retains all triangles of the prepared mesh with an automatic budget. | 4096 × 4096 |
| Balanced | For a first result. Starts at 45% of the original triangles, up to 100,000. | 2048 × 2048 |
| Game ready | For game props. Starts at 15% of the original triangles, up to 25,000. | 1024 × 1024 |

Leave **Customize limits** off for automatic settings. If simplification changes the surface too much or causes edge issues, the app retries with a denser mesh. For a strict budget, set **Maximum triangles** from 500 to 1,000,000. The app checks the actual count against that limit before export. **Texture map size** independently sets the color, normal, and AO map resolution.

Select **Build finished model**. The app chooses a recommended photogrammetry profile, reconstructs the master, prepares and simplifies the mesh, lays out UVs, bakes maps, and verifies the export by re-importing it. See the current stage in **Jobs** and details in **Logs**. When the result profile or limits change, the app checks whether it can reuse the project's master. The original photos, reconstruction settings, mask version if applicable, and master verification version must match.

Wait for **Complete**, select **Open finished model → Fit model**, and check the silhouette, fine detail, and color. **Show model files** opens the folder with `asset.glb`, OBJ, and maps. The scale remains arbitrary. See **Results** and the result report for quality status and limitations. For FBX and Unreal import, go to step 6. If **Build scan master** is the only available option, the connected worker supports the earlier workflow. Finish active jobs before restarting the updated worker.

The CLI and MCP use the same `build_scan_model` operation. Set the executable and runtime paths for your workspace. Run the example in PowerShell 7 with the worker running and the photos already imported. Copy your `project_id` from `list_projects` and choose an available profile reported by `get_capabilities`. If the connection drops, use the same `idempotency_key` when retrying the original request.

```powershell
$cli = '.\out\build-studio\obliqforge-cli.exe'
$runtime = '<path-to-your-runtime-directory>'
& $cli --runtime $runtime list_projects --json
$settings = @{
    project_id = '<project_id>'
    profile = 'cuda-roi-off-v1'
    fixture = 'custom'
    mesh_profile = 'game'
    idempotency_key = [guid]::NewGuid().ToString()
}
& $cli --runtime $runtime build_scan_model --params ($settings | ConvertTo-Json -Compress) --wait --json
```

`profile` selects the reconstruction method and `mesh_profile` selects the finished asset preset. In MCP, pass the same fields to `build_scan_model` and poll `job_status` with the returned `job_id`. On success, `result.artifact_id` points to the verified export and `result.master_artifact_id` points to the source master.

## 5. Process the master manually if needed

Use **Photo set → Advanced** to choose a CPU or CUDA profile and mask policy. You can also open an existing `master` from **Results**. Use **Prepare** for cleanup, triangle reduction, UV layout, and baking. Each step creates a separate result. When a job succeeds, open its result and use it as the next source.

1. With `master` open, select **Analyze components**. Open `mesh_analysis`. If the background is a separate component, enter its ID and select **Preview recipe**. Check the silhouette. Leave the lists empty if there is nothing to remove. Select **Apply recipe** and open `prepared_mesh`.
2. For a small prop, try a budget of **10000** and select **Create triangle variant**. Open `optimized_mesh` and inspect the silhouette at gameplay distance. Try **25000** from the same `prepared_mesh` if needed. Both variants can use the same photogrammetry.
3. For this triangle mesh, choose UV profile **smart66-concave-v2**, normal policy **preserve**, and resolution **2048**. Select **Create UV version** and open `uv_mesh`. The `smart66-clearance-v1` profile is for LOD geometry with the corresponding metadata in this interface.
4. Select **Color**, **Normal**, and **AO**. Choose **GPU required** for CUDA or **CPU only** for the CPU. Select **Bake selected maps** and open `baked_mesh`. Inspect seams, color, and surface detail. If the result is `quality_limited`, read the specific limitation in the report and decide whether it is visible at gameplay distance.
5. Select **GLB + OBJ bundle**, enable **Accept arbitrary source scale**, leave scale at **1**, and select **Export and verify**. Open the resulting `asset_export`. It is the source for the FBX export.

## 6. Export a portable FBX

Under **Export → FBX**, choose `fbx-unreal-static-v1`. Set the source axes and declare units if you measured the model's scale. Otherwise, select **Unknown source units** and acknowledge the convention. Use **Uniform scale = 1** unless you want an additional resize.

Choose **Verify source**, review the plan, and select **Export**. When the job completes, open the result folder. Extract all of `bundle.zip` and keep `asset.fbx`, the texture directory, and `materials.json` in their original relative positions.

## 7. Import the prop into Unreal

1. Open an empty test project. Create a prop folder in the **Content Browser**, click **Import**, and select the extracted `asset.fbx`.
2. Select **Static Mesh**. For the legacy FBX importer used to verify the ObliqForge output, use **Import Normals and Tangents**, set **Import Uniform Scale = 1**, turn **Convert Scene** off, turn **Convert Scene Unit** on, and leave **Force Front XAxis** off. Enable texture and material imports. Interchange may use different names or locations for these settings. [Epic's FBX import options](https://dev.epicgames.com/documentation/unreal-engine/fbx-import-options-reference-in-unreal-engine)
3. Open the Static Mesh and its material. Verify **Color → Base Color** and **Normal → Normal**. Use sRGB for color and **Normal Map** for the normal texture. The Unreal export profile already sets the intended green-channel direction, so leave **Flip Green Channel** off. For a separate AO texture, disable sRGB and connect the red channel to **Ambient Occlusion**. Use Roughness and Metallic from `materials.json`. Captured color can include lighting and shadows from the photos.
4. Drag the mesh into the level and compare its size with the recorded dimension. For example, an object measured at **12 cm** and imported at **30 cm** should use a uniform actor scale of **0.4**. Set it on the floor and check its orientation and appearance under side lighting. If it needs to block the player, add simple collision in the Static Mesh editor and verify it in **Play**.

The reference Unreal 5.8.3 qualification covered the Buddha export. Verify your own prop with the importer and engine version you plan to use.
