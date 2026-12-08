#pragma once
#include <QtGlobal>

namespace PortableBlender {
inline constexpr char version[] = "5.2.3";
inline constexpr char folder[] = "blender-5.2.3-windows-x64";
inline constexpr char url[] = "https://download.blender.org/release/Blender5.2/blender-5.2.3-windows-x64.zip";
// Blender Foundation's blender-5.2.3.sha256, and blender.exe from that ZIP.
inline constexpr char archiveSha256[] = "723f08a4401502561eb763cdeacf8745b31e5f3f154d287d3830d97cf75dc2fb";
inline constexpr char executableSha256[] = "e546b2a0d81ae19bd5b306b668733102d91d23db2e2be02d68b7ecbe548af0a1";
inline constexpr qint64 archiveSize = 405839452;
inline constexpr qint64 extractedSize = 945021611;
#if defined(Q_OS_WIN) && defined(Q_PROCESSOR_X86_64)
inline constexpr bool supported = true;
#else
inline constexpr bool supported = false;
#endif
}
