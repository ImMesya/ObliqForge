# Optimize a static game model

ObliqForge takes a detailed model you already have and produces a lighter asset for use as a static game prop. The pipeline keeps its input snapshot, makes a triangle variant, builds new UVs, and bakes color, tangent-space normals, and ambient occlusion. Each export carries its own processing and quality report.

## Import, optimize and compare

1. Launch Studio and connect the local worker. The first-run guide and **Settings → Tools** look for installed copies of Blender. Review the path, then select **Use this Blender**, or choose a trusted executable with **Browse**. Supported Windows builds can download a verified portable copy into the workspace. The optional Photos workspace uses its own reconstruction tools.
2. Create a project and choose **Optimize → Import 3D model…**. Select a static FBX or GLB. Embed image textures in the file before importing. The input limit is 512 MiB and two million triangles.
3. Pick a preset and check the estimated triangle count and map size. Under **Optimization settings**, set a ceiling, resolution or bake device if needed. **Optimize and bake** runs the entire mesh-to-export job. **Tasks** shows progress and logs.
4. Select **Open optimized result**. Orbit and zoom into the parts you care about, then use **Compare to source** and **Back to optimized**. Studio keeps the camera, zoom, and display mode across the comparison. Open **Texture / UV** to check the atlas and available maps. Use **Solid** to inspect shape and **Wireframe** to see the triangle layout.
5. Open **Export selected result…**. GLB embeds the maps. OBJ uses companion material and image files. FBX uses an explicit profile, source axes, and unit convention. Keep FBX textures with the mesh when moving the bundle. Use the [Unreal import checklist](first-game-asset.md) to check orientation, scale, and materials.

| Preset | Starting mesh target | Default map size |
| --- | --- | ---: |
| Quality | Full source triangle count | 4096 × 4096 |
| Balanced | About 45% of the source, up to 100,000 triangles | 2048 × 2048 |
| Game ready | About 15% of the source, up to 25,000 triangles | 1024 × 1024 |

## Choose settings and inspect the result

**Triangle limit** accepts 500 to 1,000,000. The estimate assumes the imported triangle count. The worker calculates the target again after preparation. A limit of 12,000 on a model with a Game ready estimate of 7,510 still starts at 7,510. For a target close to 12,000 on that model, choose Quality, enter 12,000 and select a map size. The ceiling remains binding.

**Bake device** defaults to Auto. Blender Cycles checks NVIDIA CUDA, then AMD HIP, then CPU. **GPU required** allows either GPU backend. Choose **AMD · HIP** or **NVIDIA · CUDA** to require one backend. These three choices stop if a compatible device is unavailable. **CPU only** keeps the GPU free for other work. The result shows the actual backend. Availability depends on the card, driver and Blender build. HIP is for texture baking. The optional photo tools have independent hardware requirements.

**UV coverage** is the fraction of atlas pixels covered by the mesh before dilation, sampled on a grid up to 1024 × 1024. In **Details**, check the percentage of surface area on triangles smaller than a texel. A high percentage can lead to lost detail. Compare at gameplay distance, then try larger maps if needed.

**Material** shows the model under lighting, including the available normal and AO maps. Switch to **Base color** to isolate the color texture. **Solid** helps you spot silhouette changes. A normal error P95 warning means the 95th percentile of angular differences between the sampled source normals and the nearest normal-map texels exceeds the limit. Try a larger **Map size** with the same triangle limit before increasing the mesh budget.

For a single material with a directly connected tangent-space normal map, the optimizer can measure the source relief from that map. It samples the original UVs and shading frame independently at the ray hits. The report also keeps the comparison with geometry alone in `geometric_reference_p95_degrees`. This applies to an unmodified, non-color image with linear filtering and repeat wrapping on the active UV channel, using a unit-strength Normal Map node connected to Principled BSDF. Other source graphs use the geometric reference. Complex materials can still fail transfer checks.

Very thin UV triangles can miss the pixel grid. For eligible imports the worker samples these triangles again in Cycles at a larger UV scale. It writes only to previously uncovered color and AO pixels. The original hit mask and normal checks still determine coverage and normal quality. This extra pass can leave gaps where the source is occluded or no rays connect. The processing report records how many missed triangle centers received a sample.

Surface checks use sampled distances and inspect topology. If isolated smooth triangles produce invalid native tangents, the optimizer tries flat shading on those faces of the reduced mesh before baking. It checks that positions, triangles, UVs and material assignments are unchanged. The UV report records the affected faces and the number of changed corner normals, including adjacent faces. A separate Blender process checks the saved mesh. Native tangent calculations for these jobs run with one Blender task thread to keep the exact bake and export signatures reproducible. Cycles uses the selected baking device.

Simplification can fold a thin tip into two coincident triangles with opposite winding. Before UV generation the worker checks for a collapsed flap attached to a four-face edge. Removing this pair can reduce the final count by two. An isolated double-sided triangle stays intact. The source file is unchanged.

An unresolved tangent error can trigger another attempt from the prepared mesh with protected vertices. A failed attempt stays in Tasks even when a later attempt succeeds. Check the overall **Optimize game asset** task for the outcome.

Changing a setting keeps the open model in view. **Export selected result** always exports the open model. If the settings differ, open a matching result or run **Optimize and bake** again. Earlier models remain available in Results.

An input can mix plain parts without UVs and textured parts with UVs. If you see `SOURCE_UV_MISSING`, check that each textured primitive has the UV channel its material references. Embed the images when exporting from your modeling tool. The Studio source preview uses the primary UV layout and supports constant color factors. Check complex materials, vertex colors and secondary UVs separately.

Check outlines, openings, and small modeled relief at the intended game camera distance. Fewer triangles and smaller images give a measurable asset budget. Frame time and collision behavior depend on the engine, scene, and platform. For FBX, check the result's `unreal_import` field for the separate engine verification status.

## Detail and UV decisions

The optimizer samples high-curvature areas, identifies positions lost during simplification and tries protecting a spatially distributed subset at the same budget. It checks a second sample of feature positions and the whole surface before accepting the candidate. `quality.geometry.detail_preservation` records the choice and its reason when the test runs. Sampled distances cannot guarantee that every small part survives.

**Game ready** also tries redistributing triangles for single-material targets with UVs when the budget is 500–25,000 triangles and the source has at least five times that many. Each split on an undersampled crease or curved rim costs two triangles. A matching collapse in a low-error region pays for the split. Radial probes check the original wall before treating an opening as round. The target is then fitted to the original surface. The new target uses continuous normals for fully smooth sources and a 55° crease threshold for other sources. UVs and maps are regenerated for the selected target.

The candidate must preserve triangle and vertex counts, component count and edge topology statistics. It must pass the existing quality checks, avoid increasing the 95th percentile of surface distance in either direction, and improve the RMS error on a separate sample of detail points without increasing its 95th percentile. Local maxima can still increase. Check `quality.geometry.redistribution` for the decision, paired split and collapse counts, rim splits, and measured errors. A failed UV check can trigger a fresh attempt without redistribution. The job report keeps the rejected artifact ID. The source, Balanced and Quality profiles stay unchanged.

For eligible triangle meshes up to 50,000 faces, the automatic game workflow compares the original atlas with repacked islands and local projections. A candidate must increase coverage and improve a score that accounts for stretch and uneven texel density. The search keeps the original padding and checks the saved geometry, normals, UV overlap and tangents. Inspect `processing.uv.atlas_search` for the measured alternatives.

## Material transfer

Game optimization bakes one opaque material. The linear ORM map stores ambient occlusion in red, roughness in green and metallic in blue. For a directly connected Principled shader the bake follows its scalar values or connected inputs. The report lists the source slots under `processing.bake.maps.ao.orm.material_inputs`. Untextured models retain a plain surface. Shader graphs outside the supported inputs can use fallback values. The bake uses geometric occlusion unless it finds a linked glTF occlusion input.

GLB binds the packed map to metallic and roughness and retains a separate AO binding. For the [Unreal FBX workflow](first-game-asset.md), import ORM from the textures folder. The scalar material settings in that bundle are fallbacks. A successful FBX round-trip alone does not verify engine shading.
