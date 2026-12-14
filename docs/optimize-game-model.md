# Optimize a static game model

ObliqForge takes a detailed model you already have and produces a lighter asset for use as a static game prop. The pipeline keeps its input snapshot, makes a triangle variant, builds new UVs, and bakes color, tangent-space normals, and ambient occlusion. Each export carries its own processing and quality report.

## Import, optimize and compare

1. Launch Studio, connect the local worker, and choose Blender in **Settings → Tools**. The game optimization route runs locally using Blender. The optional Photos workspace uses its own reconstruction tools.
2. Create a project and choose **Optimize → Import 3D model…**. Select a static FBX or GLB. Embed image textures in the file before importing. The input limit is 512 MiB and two million triangles.
3. Pick a preset. Under **Triangle limit and map size**, set your own ceiling and map resolution when needed. **Optimize and bake** runs the entire mesh-to-export job. **Tasks** shows progress and logs.
4. Select **Open optimized result**. Orbit and zoom into the parts you care about, then use **Compare to source** and **Back to optimized**. Studio keeps the camera, zoom, and display mode across the comparison. Open **Texture / UV** to check the atlas and available maps. Use **Solid** to inspect shape and **Wireframe** to see the triangle layout.
5. Open **Export selected result…**. GLB embeds the maps. OBJ uses companion material and image files. FBX uses an explicit profile, source axes, and unit convention. Keep FBX textures with the mesh when moving the bundle. Use the [Unreal import checklist](first-game-asset.md) to check orientation, scale, and materials.

| Preset | Starting mesh target | Default map size |
| --- | --- | ---: |
| Quality | Full source triangle count | 4096 × 4096 |
| Balanced | About 45% of the source, up to 100,000 triangles | 2048 × 2048 |
| Game ready | About 15% of the source, up to 25,000 triangles | 1024 × 1024 |

The starting target can change when the worker tries another candidate. Surface checks use sampled distances and inspect topology. UV and tangent checks can also reject a candidate before baking. A user-specified ceiling remains binding. A job can stop at the checks if its candidates are unsuitable.

Check outlines, openings, and small modeled relief at the intended game camera distance. Fewer triangles and smaller images give a measurable asset budget. Frame time and collision behavior depend on the engine, scene, and platform. Current exports use one opaque material with uniform roughness and metallic. A bare model uses its source material colors or neutral color. For FBX, check the result's `unreal_import` field for the separate engine verification status.
