#pragma once
#include "native_process.h"

#ifdef Q_OS_WIN
inline constexpr char publicationPolicy[] = "checked-win32-publication/1";
#else
inline constexpr char publicationPolicy[] = "checked-linux-publication/1";
#endif

// Bounded publication/checkpoint boundaries only, never each log line.
QJsonObject flushFileDurable(const QString &path);
QJsonObject durableWriteJson(const QString &path, const QJsonObject &object);
QJsonObject renameDirectorySameVolume(const QString &source, const QString &destination);
