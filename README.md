# ObliqForge

**A local optimizer for static game models.** Bring a detailed FBX or GLB, set a triangle budget, and get a lighter mesh with new UVs and baked textures. Compare the same detail on the source and the optimized result before exporting.

[Download ObliqForge 0.4.1 Preview](https://github.com/ImMesya/ObliqForge/releases/tag/v0.4.1) · [Optimize your first model](docs/optimize-game-model.md) · [Build from source](docs/releases.md#build-locally)

![Workbench vise in ObliqForge Studio before and after optimization. The mesh goes from 50,070 to 7,508 triangles.](docs/screenshots/optimizer-workbench.png)

## Start with a model

1. Extract the Windows or Ubuntu archive and start ObliqForge. In **Getting started**, connect the local worker and choose an installed Blender.
2. Create a project. In **Optimize**, select **Import 3D model…** and open a static FBX or GLB with its textures embedded.
3. Choose **Quality**, **Balanced**, or **Game ready**. Use **Triangle limit and map size** to set your own ceiling and texture resolution. Select **Optimize and bake**.
4. Open the result and select **Compare to source**. Inspect the silhouette, small openings and textured details at the intended gameplay distance. Export GLB, OBJ, or an FBX bundle. [Unreal import checklist](docs/first-game-asset.md)

## Measured examples

Game ready starts with a small triangle budget. It may keep more triangles when a smaller mesh fails the geometry, UV or tangent checks. A manual ceiling stays binding.

| Asset | Preset | Source | Optimized | Maps |
| --- | --- | ---: | ---: | ---: |
| Workbench | Game ready | 50,070 | 7,508 | 1K |
| Air compressor | Game ready | 496,092 | 100,000 | 1K |
| Drill press | Balanced | 50,032 | 22,514 | 2K |

The vise has dark seams near the jaws after baking. The compressor keeps visible holes and fins, with more faceting on curves. The drill bit flutes remain visible down to the tip. The release includes English comparison cards for all three assets.

## Formats and limits

- **Input** supports one static FBX or GLB with embedded textures, up to 512 MiB and two million triangles.
- **Output** includes a triangle mesh, UVs, baked source color, tangent-space normals, and ambient occlusion. GLB embeds the maps. OBJ and FBX use companion files.
- **Materials** currently use one opaque material with uniform roughness and metallic. The workbench FBX round-trip in Blender has a tangent-basis limitation. Verify scale, materials and collision in your target engine.
- **Automation** uses the same local worker through the [CLI](docs/api-v1.md#optimize-a-model) and [MCP](docs/mcp.md#optimize-a-model). [Studio controls](docs/desktop-studio.md) · [Portable setup](docs/releases.md)

For projects that start with images, the optional **Photos** workspace still supports [reconstruction](docs/photo-reconstruction.md) and [manual masks](docs/photo-masks.md).

[License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Support development](https://www.patreon.com/mesya)
