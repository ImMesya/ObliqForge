# Bring an optimized prop into Unreal

Use this checklist after [optimizing a static FBX or GLB](optimize-game-model.md). Start with a verified result in Studio and an empty Unreal test project.

1. Select **Export selected result…**. Choose **FBX**, then the Unreal static profile (`fbx-unreal-static-v1`). Set the source axes and units. If the real size is unknown, choose **Unknown source units** and acknowledge the convention. Use **Uniform scale = 1** to preserve the current numeric scale.
2. Select **Verify source** and inspect the export plan. Select **Export** and open the result folder after verification. Extract all of `bundle.zip`. Keep the FBX, its texture directory, and `materials.json` together.
3. Import the FBX as a **Static Mesh**. Choose **Import Normals and Tangents** to preserve the shading used for baking. Disable **Build Nanite** and **Remove Degenerates** for a direct comparison of the exported triangles. Check the unit and axis settings against your profile. [Unreal FBX import options](https://dev.epicgames.com/documentation/unreal-engine/fbx-import-options-reference-in-unreal-engine)
4. Inspect the imported material. Connect the color texture to **Base Color** with sRGB enabled. Use the **Normal Map** texture setting for the provided normal map and leave **Flip Green Channel** off with the Unreal export profile.
5. When the bundle contains `textures/material_000_orm.png`, import it separately. Select **Masks** compression and disable **sRGB**. In the material editor, connect **R → Ambient Occlusion**, **G → Roughness** and **B → Metallic**. Apply and save. The FBX importer may bind only color and normal. For older bundles without ORM, use the separate linear AO texture and the roughness and metallic values from `materials.json`.
6. Put the mesh in a level. Verify its size against a measured dimension if available, its forward direction, and the silhouette under side lighting. Add and test collision if the prop must block the player.

## Optional Unreal Python import

For a trusted single-mesh ObliqForge bundle with ORM, extract the whole ZIP. In an Unreal Editor project with Python and Editor Scripting Utilities available, open the Python console. Adjust these paths to your extracted ObliqForge application folder or checkout and the extracted asset folder. Use a new content folder for each import.

```python
import runpy
tool = runpy.run_path(r"D:\Tools\ObliqForge-0.5.0-windows-x64\scripts\unreal_game_asset.py")
mesh, receipt = tool["import_game_asset"](r"D:\Exports\Workbench", "/Game/Review/Workbench")
```

This creates the assets and assigns a material to the new static mesh. It checks the bundle hashes, Unreal profile and LOD 0 source and render triangle counts. The helper requests **Import Normals and Tangents** and disables Nanite for this fixed mesh. Check the model after saving and reopening the project. If Unreal fails partway through, the new folder may contain partial assets. Choose a fresh folder for another attempt.

## What the engine check covers

In an isolated Unreal 5.9 project the helper imported 13 optimized static props with packed ORM. D3D12 captures compared the source, earlier export and new result from matched cameras at two distances. Reopening the saved comparison level in a fresh process confirmed the 39 mesh actors, triangle counts and material assignments. Both optimized versions used the same triangle counts, 2K maps and import settings. The saved meshes had normal and tangent recomputation disabled. Five source files contained image textures. The other eight used plain materials.

These checks do not establish pixel equality, per-corner tangent fidelity, collision, cooked game performance or Nanite behavior. Independent Blender round trips retained tangent-basis limitations. An earlier NullRHI test with Interchange checked only import and reopening, with manual AO and scalar setup for the older bundles. The historical Unreal 5.8.3 test used the separate Buddha LOD bundle.
