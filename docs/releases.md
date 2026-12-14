# Download and run the game asset optimizer

Download the [current optimizer preview](https://github.com/ImMesya/ObliqForge/releases/tag/v0.4.1) and `SHA256SUMS.txt` from GitHub. Compare the archive's SHA-256 with the matching entry, then extract the whole archive into a new directory.

- **Windows 11 x64.** Extract `ObliqForge-<version>-windows-x64.zip` and start `obliqforge.exe`. Keep the worker, CLI, and Qt runtime in the extracted directory. The app uses the installed Microsoft Visual C++ v14 x64 runtime. Install it from [Microsoft](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) if needed.
- **Ubuntu 24.04 x64.** Extract `ObliqForge-<version>-linux-x64.tar.gz` with `tar -xzf` and run `./obliqforge` from the extracted directory. The desktop needs an X11 or XWayland session with OpenGL, the system OpenSSL 3 and XCB libraries, and a working graphics driver.

Open **obliqforge.exe** on Windows. Studio starts its local worker and displays **Getting started** on first use. When the worker connects, continue to **Modeling tools**. If the worker is offline, choose **Start local worker**. If another copy is already running under your Windows account, **Open running workspace** opens that workspace in Studio. You can revisit the guide under **Help → Getting started**. A missing configuration under a drive-root `.local/runtime-3D` indicates a development executable. Extract a fresh archive produced by `scripts/build-release.ps1` into a new directory.

On Windows x64, the guide can use an installed Blender, including the Steam version, or download or import the Blender 5.2.3 LTS ZIP. Continue to **Import a model**, create a project, and choose **Optimize → Import 3D model…**. Mesh optimization, UVs, baking, and GLB/OBJ use Blender and the bundled processing package. The qualified Windows Blender builds expose the FBX export profiles. [Tested Blender builds](desktop-studio.md#blender) · [Game model walkthrough](optimize-game-model.md)

First launch creates the workspace in the current user's application data directory. Subsequent releases reuse it. An existing `--runtime` remains usable with matching executable tools and profile receipts. The portable LOD viewer can open a verified extracted LOD bundle directly from **File → Open portable LOD**.

The optional [Photos workspace](photo-reconstruction.md) requires COLMAP and OpenMVS for overlapping photo scans. The optional Windows CPU profile remains a candidate on a new computer.

The MCP bridge runs in a separate Python environment with dependencies prepared for the current platform. Studio and the CLI can connect to the worker without Python.

Preview builds are available as manual downloads. Studio checks the public GitHub Releases endpoint after the window loads. **Settings → General** provides **Check for updates** and **Check for updates at startup**. If a newer stable release contains an archive for the current platform, Studio offers **Download update**. The button opens the archive in your browser. Extract the new archive into a new directory and launch it when ready. Workspaces, projects, and preferences are stored independently of the archive. Offline startup is supported. Development builds can omit the release repository, and `OBLIQFORGE_NO_UPDATE_CHECK=1` disables requests for a specific invocation.

## Build locally

Use PowerShell 7.2 or later, CMake 3.25 or later, Ninja, Python 3.12 or later, and an x64 compiler. On Linux, install the Ubuntu build dependencies listed in `.github/workflows/release.yml` in the source checkout. On Windows, load the pinned MSVC and SDK environment in the current shell. The Qt setup command downloads and verifies the locked source modules. The release build uses the prepared SDK and writes to a fresh output directory.

```powershell
if ($IsWindows) {
    . ./scripts/toolchain.ps1
    Use-Compiler
}
$sdk = Join-Path $PWD '.local/release-qt'
./scripts/qt-release.ps1 -SdkDirectory $sdk -Jobs 4
$output = Join-Path $PWD ('.local/release-' + [guid]::NewGuid().ToString('N'))
./scripts/build-release.ps1 -SdkDirectory $sdk -OutputDirectory $output -Jobs 4
```

Pass `-Repository 'OWNER/REPOSITORY'` when the build is intended to check a specific public GitHub Releases feed. The release workflow supplies its repository name automatically. If the locked Qt source archives are stored outside the SDK's `downloads` directory, pass their directory with `-QtArchives`. The build checks Studio, its worker, and the CLI from a fresh extraction. For a local Windows build with an existing worker, add `-DesktopOnlySmoke` to check the packaged desktop without starting a second worker.

For a local Windows CPU bundle, add `-LocalCpuProfile <path-to-prepared-cpu-roi-off-v1.json>`. This option expects the originally pinned preparation output. The packager checks its receipt and stages verified native executables and DLLs, then checks them with a system-only search path. See `dependencies/openmvs/README.md` in the source checkout and `THIRD_PARTY_NOTICES.md`.

## GitHub Releases

A manual run of **Portable release** builds and checks both x64 archives and uploads them with the locked Qt source archives as Actions artifacts for review. The Windows and Linux jobs use the full startup smoke test. Reconstruction, Blender processing, and GPU qualification have separate checks.

Each standard archive includes `FILE-INVENTORY.json`, the Qt module license texts, upstream attribution records, and the notices referenced by those records. The source lock at `licenses/qt-1b.lock.json` identifies the six Qt source archives. The corresponding-source asset on the same release includes those archives, the tagged application source, and build instructions. See `THIRD_PARTY_NOTICES.md` for component terms.

Create the GitHub Release at `vMAJOR.MINOR.PATCH`, matching `CMakeLists.txt`, after checking both binary archives and their notices. Attach the two archives, the corresponding-source asset, and `SHA256SUMS.txt` together. Studio uses the version and platform in the asset names to identify updates.
