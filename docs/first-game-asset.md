# Bring an optimized prop into Unreal

Use this checklist after [optimizing a static FBX or GLB](optimize-game-model.md). Start with a verified result in Studio and an empty Unreal test project.

1. Select **Export selected result…**. Choose **FBX**, then the Unreal static profile (`fbx-unreal-static-v1`). Set the source axes and units. If the real size is unknown, choose **Unknown source units** and acknowledge the convention. Use **Uniform scale = 1** to preserve the current numeric scale.
2. Select **Verify source** and inspect the export plan. Select **Export** and open the result folder after verification. Extract all of `bundle.zip`. Keep the FBX, its texture directory, and `materials.json` together.
3. Import the FBX as a **Static Mesh**. The legacy importer used for the Buddha reference test used **Import Normals and Tangents**, **Import Uniform Scale = 1**, **Convert Scene** off, **Convert Scene Unit** on, and **Force Front XAxis** off. Check the equivalent settings in your importer. [Unreal FBX import options](https://dev.epicgames.com/documentation/unreal-engine/fbx-import-options-reference-in-unreal-engine)
4. Inspect the imported material. Connect the color texture to **Base Color** with sRGB enabled. Use the **Normal Map** texture setting for the provided normal map and leave **Flip Green Channel** off with the Unreal export profile. Connect the separate AO texture to **Ambient Occlusion** with sRGB disabled. Use the roughness and metallic values in `materials.json`.
5. Put the mesh in a level. Verify its size against a measured dimension if available, its forward direction, and the silhouette under side lighting. Add and test collision if the prop must block the player.

The workbench FBX passed independent Blender re-import with a tangent-basis limitation. The historical Unreal 5.8.3 import used the Buddha LOD bundle. Unreal import of the optimizer examples remains unverified.
