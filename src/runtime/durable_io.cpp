#include "durable_io.h"
#include <windows.h>

namespace {
QString extendedNativePath(const QString &path) {
    // Extended Win32 paths require absolute coordinates and native separators;
    // unlike ordinary paths, the API does not normalize slash/dot components.
    const auto native = QDir::toNativeSeparators(QDir::cleanPath(QFileInfo(path).absoluteFilePath()));
    if (native.startsWith("\\\\?\\")) return native;
    if (native.startsWith("\\\\")) return "\\\\?\\UNC\\" + native.mid(2);
    return "\\\\?\\" + native;
}
QString windowsError(const QString &operation, DWORD code) {
    return operation + " (Windows error " + QString::number(code) + ")";
}
struct OwnedHandle {
    HANDLE value = INVALID_HANDLE_VALUE;
    ~OwnedHandle() { if (value != INVALID_HANDLE_VALUE) CloseHandle(value); }
    void closeChecked() {
        const auto handle = value;
        value = INVALID_HANDLE_VALUE;
        if (!CloseHandle(handle)) {
            const DWORD error = GetLastError();
            check(false, windowsError("Close durable file", error));
        }
    }
};
QString volumeName(const QString &existingPath) {
    wchar_t mount[32768]{}, volume[32768]{};
    const auto native = extendedNativePath(existingPath);
    if (!GetVolumePathNameW(reinterpret_cast<LPCWSTR>(native.utf16()), mount, 32768)) {
        const DWORD error = GetLastError(); check(false, windowsError("Read publication volume", error));
    }
    if (!GetVolumeNameForVolumeMountPointW(mount, volume, 32768)) {
        const DWORD error = GetLastError(); check(false, windowsError("Read publication volume identity", error));
    }
    return QString::fromWCharArray(volume);
}
}

QJsonObject flushFileDurable(const QString &path) {
    rejectReparsePath(path);
    QElapsedTimer timer; timer.start();
    // GENERIC_WRITE is required by FlushFileBuffers. Sharing permits readers but
    // denies concurrent writers/deletion while this boundary is being completed.
    const auto native = extendedNativePath(path);
    OwnedHandle handle{CreateFileW(reinterpret_cast<LPCWSTR>(native.utf16()), GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, nullptr)};
    if (handle.value == INVALID_HANDLE_VALUE) {
        const DWORD error = GetLastError(); check(false, windowsError("Open durable file: " + path, error));
    }
    BY_HANDLE_FILE_INFORMATION info{};
    if (!GetFileInformationByHandle(handle.value, &info)) {
        const DWORD error = GetLastError(); check(false, windowsError("Inspect durable file", error));
    }
    check(!(info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)),
          "Durable boundary requires a regular non-reparse file");
    const BOOL flushed = FlushFileBuffers(handle.value);
    const DWORD error = flushed ? ERROR_SUCCESS : GetLastError();
    check(flushed, windowsError("Flush durable file: " + path, error));
    handle.closeChecked();
    return {{"policy", "windows-checked-file-flush-v1"}, {"flush_ms", timer.elapsed()},
        {"bytes", qint64((quint64(info.nFileSizeHigh) << 32) | info.nFileSizeLow)},
        {"access", "GENERIC_READ|GENERIC_WRITE"}, {"flush_checked", true}, {"close_checked", true},
        {"physical_power_loss", "unverified"}};
}

QJsonObject durableWriteJson(const QString &path, const QJsonObject &object) {
    rejectReparsePath(path);
    QSaveFile file(path);
    file.setDirectWriteFallback(false);
    const auto bytes = QJsonDocument(object).toJson();
    QElapsedTimer timer; timer.start();
    check(file.open(QIODevice::WriteOnly), "Cannot create durable JSON: " + path + ": " + file.errorString());
    check(!file.directWriteFallback(), "Direct-write fallback must remain disabled");
    check(file.write(bytes) == bytes.size(), "Cannot write complete durable JSON: " + path);
    check(file.commit(), "Cannot commit durable JSON: " + path + ": " + file.errorString());
    const auto writeMs = timer.elapsed();
    // Qt 6.8.5 commit deliberately ignores syncToDisk's return. Check an explicit
    // write-capable handle after atomic replacement, while still in private staging.
    auto receipt = flushFileDurable(path);
    receipt["write_commit_ms"] = writeMs;
    receipt["atomic_file_replacement"] = true;
    receipt["direct_write_fallback"] = false;
    return receipt;
}

QJsonObject renameDirectorySameVolume(const QString &source, const QString &destination) {
    rejectReparsePath(source); rejectReparsePath(destination);
    check(QFileInfo(source).isDir() && !QFileInfo::exists(destination), "Publication rename requires existing source and new destination");
    const auto parent = QFileInfo(destination).absolutePath();
    check(QFileInfo(parent).isDir(), "Publication destination parent is missing");
    const auto sourceVolume = volumeName(QFileInfo(source).absoluteFilePath());
    check(sourceVolume.compare(volumeName(parent), Qt::CaseInsensitive) == 0, "Cross-volume publication rename is forbidden");
    QElapsedTimer timer; timer.start();
    const auto nativeSource = extendedNativePath(source), nativeDestination = extendedNativePath(destination);
    // Windows can briefly deny a directory move while another process scans a newly written file.
    const QList<unsigned long> delays{50,100,200,400,800,1600};
    DWORD error = ERROR_SUCCESS;
    qsizetype attempt = 0;
    for (;;) {
        const BOOL moved = MoveFileExW(reinterpret_cast<LPCWSTR>(nativeSource.utf16()),
            reinterpret_cast<LPCWSTR>(nativeDestination.utf16()), MOVEFILE_WRITE_THROUGH);
        error = moved ? ERROR_SUCCESS : GetLastError();
        if ((error != ERROR_ACCESS_DENIED && error != ERROR_SHARING_VIOLATION) || attempt == delays.size()) break;
        QThread::msleep(delays[attempt++]);
        rejectReparsePath(source); rejectReparsePath(destination);
        if (!QFileInfo(source).isDir() || QFileInfo::exists(destination)) break;
    }
    check(error == ERROR_SUCCESS, windowsError("Publish same-volume directory", error));
    return {{"policy", "windows-same-volume-no-replace-v1"}, {"rename_ms", timer.elapsed()},
        {"rename_attempts", attempt+1},
        {"volume", sourceVolume}, {"copy_fallback", false}, {"replace_existing", false},
        {"scope", "Same-volume namespace move; directory and SQLite are not one atomic storage object; physical power loss unverified"}};
}
