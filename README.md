# ObliqForge

**A local optimizer for static game models.** Bring a detailed FBX or GLB, set a triangle budget, and get a lighter mesh with new UVs and baked textures. Compare the same detail on the source and the optimized result before exporting.

[Download ObliqForge](https://github.com/ImMesya/ObliqForge/releases/latest) · [Optimize your first model](docs/optimize-game-model.md) · [Build from source](docs/releases.md#build-locally)

![Workbench vise in ObliqForge Studio before and after optimization. The mesh goes from 50,070 to 7,508 triangles.](docs/screenshots/optimizer-workbench.png)

## Start with a model

1. Extract the Windows or Ubuntu archive and start ObliqForge. **Getting started** connects the bundled worker and looks for Blender. Confirm a trusted installation or browse to it. On Windows x64 the guide can also download and verify a portable copy.
2. Create a project. In **Optimize**, select **Import 3D model…** and open a static FBX or GLB with its textures embedded.
3. Choose **Quality**, **Balanced**, or **Game ready**. Check the starting estimate. Open **Optimization settings** to set a triangle ceiling, texture resolution or bake device. Select **Optimize and bake**.
4. Open the result and select **Compare to source**. Inspect the silhouette, small openings and textured details at the intended gameplay distance. Export GLB, OBJ, or an FBX bundle. [Unreal import checklist](docs/first-game-asset.md)

## What's new in 0.5.0

**Game ready** can redistribute triangles from flatter areas to small openings, bends and long edges. On eligible meshes the optimizer compares two versions at the same triangle count. It keeps the adaptive version when it passes the topology and surface checks and reduces the error on a separate set of detail samples. See [how the optimizer chooses a mesh](docs/optimize-game-model.md).

The optimizer transfers supported roughness and metallic inputs into a packed ORM map. The [Unreal import helper](docs/first-game-asset.md#optional-unreal-python-import) connects the maps to a new material. For baking, choose Auto, CPU, NVIDIA CUDA or AMD HIP. HIP requires a compatible device and Blender build. The hardware tests for this release used CUDA.

## Measured examples

These Game ready runs used 2K maps. Each comparison used a pre-release build without adaptive redistribution as the baseline and matched the triangle count for that model.

Game ready starts with a small triangle budget. It may keep more triangles when a smaller mesh fails the geometry, UV or tangent checks. A manual ceiling stays binding.

| Asset | Preset | Source | Optimized | Maps |
| --- | --- | ---: | ---: | ---: |
| Workbench | Game ready | 50,070 | 7,508 | 2K |
| Air compressor | Game ready | 496,092 | 25,000 | 2K |
| Drill press | Game ready | 50,032 | 7,504 | 2K |
| Forklift | Game ready | 497,112 | 24,998 | 2K |

Across 13 props, the median reduction in 95th-percentile surface error was 26.2% on an independent sample of 131,072 points in each direction. Peak sampled error increased on four props. Some compressor openings still look angular, and shading along the fork edges remains uneven. [Unreal verification and limitations](docs/first-game-asset.md#what-the-engine-check-covers)

## Formats and limits

- **Input** supports one static FBX or GLB with embedded textures, up to 512 MiB and two million triangles.
- **Output** includes a triangle mesh, UVs, baked source color, tangent-space normals and ambient occlusion. Game optimization also transfers supported roughness and metallic inputs. GLB embeds the maps. OBJ and FBX use companion files.
- **Materials** use one opaque surface. For Unreal FBX, [connect the packed ORM texture](docs/first-game-asset.md) with sRGB disabled. Blender can change the tangent basis during FBX import. Verify scale, shading and collision in your target engine.
- **Automation** uses the same local worker through the [CLI](docs/api-v1.md#optimize-a-model) and [MCP](docs/mcp.md#optimize-a-model). [Studio controls](docs/desktop-studio.md) · [Portable setup](docs/releases.md)
- **Testing** covers [geometry, materials and the complete optimizer workflow](docs/optimizer-checks.md).

For projects that start with images, the optional **Photos** workspace still supports [reconstruction](docs/photo-reconstruction.md) and [manual masks](docs/photo-masks.md).

[License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Support development](https://www.patreon.com/mesya)
