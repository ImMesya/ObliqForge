# OpenMVS 2.4.0 for Windows x64

The two profiles use the same OpenMVS and VCGLib commits. Both use the upstream Boost Graph max-flow implementation. Patch 01 disables the IBFS selection, removes IBFS from the library and its install rules, and initializes the reverse capacities of source and sink edges. Upstream's IBFS license allows research use only. The unmodified upstream source archive includes IBFS. Keep it in the build cache. Exclude that directory from any source bundle prepared for redistribution. [OpenMVS IBFS license](https://github.com/cdcseacave/openMVS/blob/v2.4.0/libs/Math/IBFS/license.txt) · [Mesher](https://github.com/cdcseacave/openMVS/blob/v2.4.0/libs/MVS/SceneReconstruct.cpp)

Patch 02 records which depth estimator completed work on a view. The CPU message follows the processing of that view. The CUDA message follows the real PatchMatch kernels, checked device synchronization and checked copies back to host at the final resolution. It records the active CUDA ordinal and device name. OpenMVS writes these messages to its own per-process log. Require a successful densification and nonempty validated dense cloud as well as these messages before reporting an effective backend. A binary's help establishes its CLI capabilities only.

Patch 03 backports the upstream color sampling and seam-leveling changes for issue 1251. The release sampled an 8-bit image as if its pixels were stored as floating-point values. Its global seam code could also read an absent vertex/patch association. The backport keeps both seam-leveling passes enabled. The CPU build tests the real templated sampler with a three-channel 8-bit gradient at a fractional pixel position. The expected interpolated channels are 40, 80 and 120. On the released code this test failed. On the backport it passed. [Upstream report](https://github.com/cdcseacave/openMVS/issues/1251) · [Upstream fix](https://github.com/cdcseacave/openMVS/commit/eeedab7acceae48a92ddf44eaf4eb6ffe2fef14d)

## Build and run

Run the following from the project root in PowerShell 7. A Windows x64 SDK, Git, and a Visual Studio installation containing the MSVC 14.50 x64 tools are prerequisites. The explicit preparation command obtains the pinned inputs. It leaves the installed CUDA toolkit and NVIDIA driver in place. The build and reconstruction can then run offline.

```powershell
pwsh -NoProfile -File scripts/openmvs-prepare.ps1
pwsh -NoProfile -File scripts/openmvs-build.ps1 -Profile cpu
pwsh -NoProfile -File scripts/openmvs-build.ps1 -Profile cuda
```

For CPU-only preparation add `-CpuOnly` to the first command. The CUDA build uses the Windows redistributable components of CUDA 13.2.0 and targets SM 86. NVIDIA lists MSVC 195x as a supported host compiler. The build uses the ordinary compiler checks. The runtime requires the Windows x64 Visual C++ runtime, and the CUDA profile requires a compatible NVIDIA driver. All reconstruction commands use the staged executables and their DLLs under `.local/openmvs/bin/<profile>`. [NVIDIA compiler matrix](https://docs.nvidia.com/cuda/archive/13.2.0/cuda-installation-guide-microsoft-windows/index.html) · [Redistributable manifest](https://developer.download.nvidia.com/compute/cuda/redist/redistrib_13.2.0.json)

The locked files identify source commits, SHA-256 of canonical `git archive --format=tar` output, patch contents, build settings, and each Win64/noarch package selected for the build. MSVC and upstream resource generation can embed build-time information. The archived executable hashes identify specific runs. Each new build produces its own receipt.

The order in `conda-win64.lock.json` is significant. Micromamba links explicit entries in sequence. The GDK and librsvg packages run post-link tools that need their DLL providers in place. A fresh offline installation from the cached archives reproduced all 132 locked package records and SHA-256 values on the audited Windows 11 host.

Each profile has a separate `receipts/<profile>` directory in `.local/openmvs`. It includes the four actual help outputs, hashes of staged executables and DLLs, the corresponding conda packages, and their upstream notices. The helper probes run in fresh directories because these Windows executables write their own log and exit with code 1 when printing help.

## Licenses and artifacts

* OpenMVS sources are AGPL-3.0-or-later with additional attribution terms in source headers. Preserve the original license, upstream notices, and corresponding source including applied patches. [License](https://github.com/cdcseacave/openMVS/blob/v2.4.0/LICENSE) · [Upstream notices](https://github.com/cdcseacave/openMVS/blob/v2.4.0/COPYRIGHT.md)
* VCGLib has file-specific GPL terms, including GPL-2.0-or-later. CGAL has package-specific GPL/LGPL terms. Boost headers/libraries use BSL-1.0. Eigen and nanoflann are separate header dependencies. The lock and receipt distinguish build dependencies from deployed DLLs. [VCGLib sources](https://github.com/cnr-isti-vclab/vcglib/tree/2025.07) · [CGAL licensing](https://www.cgal.org/license.html)
* The OpenCV DLLs and image codecs have their own notices. The BLAS/LAPACK runtime forwards to OpenBLAS. The staged executables and DLLs contain the classical SfM/MVS workflow. Inference frameworks installed transitively in the isolated build environment are excluded from the staged dependency closure.
* NVIDIA's compiler and runtime components have individual redistribution terms. The CUDA executable embeds CUDA device/runtime code and uses the installed NVIDIA driver. Review the relevant EULA, source availability and Windows runtime redistribution conditions before publishing a portable package. This iteration produces developer-local artifacts. [NVIDIA EULA](https://docs.nvidia.com/cuda/archive/13.2.0/eula/index.html)
