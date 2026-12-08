# ObliqForge

ObliqForge turns overlapping photographs into textured 3D meshes that you can inspect, simplify, bake, and export. Studio, the command-line client, and the optional MCP bridge use the same local worker. COLMAP estimates the cameras with classical SIFT and structure from motion. OpenMVS builds the dense mesh, and Blender handles mesh preparation and independent import checks.

[![ObliqForge Studio showing the textured Buddha scan at LOD0](docs/screenshots/studio-lod0-textured.png)](docs/screenshots/studio-lod0-textured.png)

[Download for Windows or Linux](https://github.com/ImMesya/ObliqForge/releases/latest) · [Portable setup](docs/releases.md)

## Tested Blender versions

These Blender builds were tested on Windows x64.

| Blender | Distribution and build | Verified |
| --- | --- | --- |
| 5.2.3 LTS | blender.org, `e13b728c6880` | Studio selection, reference-view API and image dependencies, static FBX export and import |
| 5.3.1 | Steam, `6dba84d904e6` | Studio selection, reference-view API and image dependencies, static FBX export, import and portable ZIP for Buddha LOD0–LOD3 |

You can select other installed versions in **Settings → Tools → Browse**. Compatibility outside the table is unverified. [Blender setup in Studio](docs/desktop-studio.md#blender).

## Use Studio

1. Open Studio, create a project, and add a set of overlapping photos.
2. Under **Build**, choose **Photo set** and select a configured COLMAP/OpenMVS profile.
3. Inspect the result under **Model**. Use **Prepare** for mesh cleanup, quads, UVs, baking, or levels of detail.
4. Use **Export** to save GLB or OBJ, or verify an existing runtime asset or LOD set before exporting static FBX. Editable quad OBJ and packed BLEND are available for quad assets.

See [Studio controls](docs/desktop-studio.md), [Photograph and export a game asset](docs/first-game-asset.md), and [Photo masks](docs/photo-masks.md).

## Build from source

Use PowerShell 7.2+, CMake 3.25+, Ninja, Python 3.12+, and an x64 compiler. On Windows, `Use-Compiler` activates MSVC 14.44 and Windows SDK 10.0.26100.0 for the current shell. The SDK preparation step downloads and verifies the locked Qt 6.8.5 source archives. The release build writes its staging files and archive under a new output directory.

```powershell
if ($IsWindows) {
    . ./scripts/toolchain.ps1
    Use-Compiler
}
$sdk = Join-Path $PWD '.local/release-qt'
./scripts/qt-release.ps1 -SdkDirectory $sdk -Jobs 2
$output = Join-Path $PWD ('.local/release-' + [guid]::NewGuid().ToString('N'))
./scripts/build-release.ps1 -SdkDirectory $sdk -OutputDirectory $output -Jobs 2
```

The archive includes Studio, the worker, and the CLI. Install or configure Blender for mesh processing. Photo-set reconstruction also requires a prepared COLMAP/OpenMVS workspace. For Ubuntu build dependencies, tool setup, and release smoke tests, see [Portable builds](docs/releases.md) and [OpenMVS preparation](dependencies/openmvs/README.md).

## Export and qualification

FBX export reuses a verified asset's fixed runtime triangles and baked maps. Pick `fbx-static-interchange-v1` or `fbx-unreal-static-v1` and set the source axes and units. Supply a measured conversion if physical dimensions matter. Unknown-scale exports record the chosen convention and retain the unknown-scale flag.

The reference export of the four-level Buddha asset (35,812 / 17,999 / 8,999 / 4,500 triangles) passed independent FBX import, archive verification, and a separate Unreal 5.8.3 import. The source and exported set retain `quality_limited` for measured geometry and normal-fidelity limits. The mask-enabled reconstruction profile remains a candidate, and the historical strict desktop reload issue remains unresolved.

[![Wireframe of the 8,999-triangle LOD2 mesh in ObliqForge Studio](docs/screenshots/studio-lod2-wireframe.png)](docs/screenshots/studio-lod2-wireframe.png)

The screenshots show the reconstructed model from the [Buddha Dataset v1.0](https://doi.org/10.5281/zenodo.1203283) by Simone Gasparini, Fabien Castan, and Yann Lanthony, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

See [the worker API](docs/api-v1.md), [MCP setup](docs/mcp.md), [license](LICENSE), and [third-party notices](THIRD_PARTY_NOTICES.md).

## Support the project

If ObliqForge is useful to you, you can [support its development on Patreon](https://www.patreon.com/mesya).
