#include "studio_setup.h"
#include "../qualification/run.h"
#include "../runtime/blender_distribution.h"
#include "../runtime/blender_location.h"
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QtConcurrent>
#ifdef Q_OS_WIN
#define NOMINMAX
#include <windows.h>
#endif

namespace {
using Progress = std::function<void(const QString &, double)>;
using namespace PortableBlender;

void cancelled(const std::atomic_bool &cancel) {
    check(!cancel.load(), "Setup was cancelled.");
}

void fetchArchive(QFile &output, const std::atomic_bool &cancel, const Progress &progress) {
    QNetworkAccessManager network;
    QNetworkRequest request{QUrl(url)};
    request.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::ManualRedirectPolicy);
    request.setTransferTimeout(60000);
    auto *reply = network.get(request);
    reply->setReadBufferSize(2 * 1024 * 1024);
    QString failure;
    int lastPercent = -1;
    auto drain = [&] {
        while (reply->bytesAvailable() && failure.isEmpty()) {
            const auto chunk = reply->read(1024 * 1024);
            if (chunk.isEmpty() || output.size() + chunk.size() > archiveSize ||
                output.write(chunk) != chunk.size()) {
                failure = "Cannot save the Blender ZIP within its published size. Check free space and retry.";
                return;
            }
            const int percent = int(output.pos() * 100 / archiveSize);
            if (percent != lastPercent) {
                progress("downloading", double(output.pos()) / archiveSize);
                lastPercent = percent;
            }
        }
    };
    QEventLoop loop;
    QTimer poll;
    QObject::connect(reply, &QNetworkReply::readyRead, &loop, [&] {
        drain();
        if (!failure.isEmpty()) reply->abort();
    });
    QObject::connect(&poll, &QTimer::timeout, &loop, [&] { if (cancel.load()) reply->abort(); });
    QObject::connect(reply, &QNetworkReply::finished, &loop, &QEventLoop::quit);
    poll.start(150);
    if (!reply->isFinished()) loop.exec();
    cancelled(cancel);
    drain();
    check(failure.isEmpty(), failure);
    check(reply->error() == QNetworkReply::NoError &&
        reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt() == 200,
        "Could not download the official Blender ZIP: " + reply->errorString() +
        ". Retry or choose the matching ZIP from disk.");
}

void extractVerifiedArchive(const QString &archive, const QString &directory, const std::atomic_bool &cancel) {
#ifdef Q_OS_WIN
    wchar_t systemDir[MAX_PATH];
    const auto length = GetSystemDirectoryW(systemDir, MAX_PATH);
    check(length > 0 && length < MAX_PATH, "Cannot locate Windows system tools.");
    const auto tar = QDir(QString::fromWCharArray(systemDir, int(length))).filePath("tar.exe");
    QProcess process;
    process.setCreateProcessArgumentsModifier([](QProcess::CreateProcessArguments *args) { args->flags |= CREATE_NO_WINDOW; });
    process.start(tar, {"-xf", archive, "-C", directory});
    check(process.waitForStarted(), "Windows tar.exe could not open the verified ZIP. You can also select an extracted Blender executable.");
    while (!process.waitForFinished(150)) {
        if (cancel.load()) {
            process.kill();
            process.waitForFinished();
            cancelled(cancel);
        }
        check(process.state() != QProcess::NotRunning, "Windows archive extraction stopped unexpectedly.");
    }
    check(process.exitStatus() == QProcess::NormalExit && process.exitCode() == 0,
        "Could not extract Blender: " + QString::fromLocal8Bit(process.readAllStandardError()).right(512));
#else
    Q_UNUSED(archive); Q_UNUSED(directory); Q_UNUSED(cancel);
    check(false, "There is no verified automatic Blender archive for this platform.");
#endif
}

void prepareBlender(const QString &runtime, const QString &configPath, const QString &localArchive,
                    const std::atomic_bool &cancel, const Progress &progress) {
    const auto tools = QDir(runtime).filePath("tools");
    check(QDir().mkpath(tools), "Cannot create the workspace tools folder.");
    QLockFile lock(QDir(tools).filePath("blender-setup.lock"));
    lock.setStaleLockTime(0);
    check(lock.tryLock(), "Another Studio window is preparing Blender. Wait for it to finish.");
    const QString destination = QDir(tools).filePath(folder);
    const QString executable = QDir(destination).filePath("blender.exe");
    const auto config = readJson(configPath);
    check(supported && referenceBlender(config)["sha256"] == executableSha256,
          "This workspace requires a different Blender build. Choose the matching executable.");
    const bool installed = QFileInfo::exists(destination);
    if (!localArchive.isEmpty()) {
        const QFileInfo file(localArchive);
        check(file.isFile() && file.size() == archiveSize,
              "The ZIP does not have the published Blender 5.2.3 Windows x64 size.");
        if (installed) {
            progress("verifying", -1);
            check(sha256(localArchive) == archiveSha256, "The ZIP failed Blender's published SHA-256 check. Download a fresh copy.");
        }
    }
    if (!installed) {
        QTemporaryDir staging(QDir(tools).filePath(".blender-XXXXXX"));
        check(staging.isValid(), "Cannot create the temporary Blender folder.");
        QStorageInfo volume(staging.path());
        check(!volume.isValid() || volume.bytesAvailable() < 0 ||
            volume.bytesAvailable() >= archiveSize + extractedSize + 32LL*1024*1024,
            "Free at least 1.3 GiB in the workspace before preparing Blender.");
        const auto archive = staging.filePath("blender.zip");
        QFile output(archive);
        check(output.open(QIODevice::WriteOnly | QIODevice::NewOnly), "Cannot create the temporary ZIP.");
        if (localArchive.isEmpty()) {
            progress("downloading", 0);
            fetchArchive(output, cancel, progress);
        } else {
            QFile input(localArchive);
            check(input.open(QIODevice::ReadOnly), "Cannot open the selected ZIP.");
            while (output.pos() < archiveSize) {
                cancelled(cancel);
                const auto chunk = input.read(1024 * 1024);
                check(!chunk.isEmpty() && output.write(chunk) == chunk.size(), "Could not copy the selected ZIP.");
            }
            check(input.atEnd(), "The selected ZIP changed while reading.");
        }
        check(output.pos() == archiveSize && output.flush(), "The Blender ZIP was incomplete. Retry or select the complete ZIP.");
        output.close();
        progress("verifying", -1);
        check(sha256(archive) == archiveSha256, "The ZIP failed Blender's published SHA-256 check. Download a fresh copy.");
        cancelled(cancel);
        progress("extracting", -1);
        extractVerifiedArchive(archive, staging.path(), cancel);
        const auto extracted = staging.filePath(folder);
        check(sha256(QDir(extracted).filePath("blender.exe")) == executableSha256,
              "The extracted Blender executable failed verification.");
        cancelled(cancel);
        check(QDir().rename(extracted, destination), "Could not move verified Blender into the workspace tools folder.");
    }
    cancelled(cancel);
    // The same selection validation is used for imported, downloaded and user-installed Blender.
    saveBlenderSelection(config, runtime, executable);
}
}

StudioSetup::StudioSetup(QString runtime, bool interactive)
    : runtime_(std::move(runtime)), configPath_(QDir(runtime_).filePath("config.json")), firstRun_(interactive) {
    if (firstRun_) {
        const auto marker = QDir(runtime_).filePath("first-run.json");
        if (QFileInfo::exists(marker)) {
            try { firstRun_ = readJson(marker)["guide_version"] != 1; } catch (const std::exception &) {}
        }
    }
    connect(&watcher_, &QFutureWatcher<QString>::finished, this, [this] {
        busy_ = false;
        error_ = watcher_.result();
        phase_ = error_.isEmpty() ? "ready" : "error";
        progress_ = error_.isEmpty() ? 1 : -1;
        emit changed();
        if (error_.isEmpty()) emit installed();
    });
}
StudioSetup::~StudioSetup() {
    cancel_.store(true);
    watcher_.waitForFinished();
}
QString StudioSetup::version() const { return PortableBlender::version; }
int StudioSetup::downloadMiB() const { return (PortableBlender::archiveSize + 1048575) / 1048576; }
bool StudioSetup::downloadAvailable() const {
    try { return PortableBlender::supported && referenceBlender(readJson(configPath_))["sha256"] == PortableBlender::executableSha256; }
    catch (const std::exception &) { return false; }
}
void StudioSetup::setConfigPath(const QString &path) {
    configPath_ = path;
    emit availabilityChanged();
}
void StudioSetup::reportError(const QString &message) {
    error_ = message;
    if (!busy_) phase_ = "error";
    emit changed();
}
void StudioSetup::startWorker() {
    emit workerStartRequested();
    emit availabilityChanged();
}
QString StudioSetup::runningWorkspace() {
#ifdef Q_OS_WIN
    wchar_t systemDir[MAX_PATH];
    const auto length = GetSystemDirectoryW(systemDir, MAX_PATH);
    if (!length || length >= MAX_PATH) return {};
    // Ask Windows only for workers owned by this user. No paths or user input enter the command.
    QProcess process;
    process.setCreateProcessArgumentsModifier([](QProcess::CreateProcessArguments *args) { args->flags |= CREATE_NO_WINDOW; });
    const auto shell = QDir(QString::fromWCharArray(systemDir, int(length))).filePath("WindowsPowerShell/v1.0/powershell.exe");
    process.start(shell, {"-NoProfile", "-NonInteractive", "-Command", QStringLiteral(
        "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
        "$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value;"
        "$workers=@(Get-CimInstance Win32_Process -Filter \"Name='obliqforge-worker.exe'\" | "
        "Where-Object { (Invoke-CimMethod -InputObject $_ -MethodName GetOwnerSid).Sid -eq $sid } | "
        "Select-Object ProcessId,CommandLine);ConvertTo-Json -Compress -InputObject $workers")});
    if (!process.waitForFinished(12000) || process.exitCode() != 0) return {};
    for (const auto &value : QJsonDocument::fromJson(process.readAllStandardOutput()).array()) {
        const auto worker = value.toObject();
        const auto args = QProcess::splitCommand(worker["CommandLine"].toString());
        const auto index = args.indexOf("--config");
        if (index < 0 || index + 1 >= args.size() || !QDir::isAbsolutePath(args[index + 1])) continue;
        try {
            const auto runtime = QFileInfo(readJson(args[index + 1])["runtime_dir"].toString()).canonicalFilePath();
            if (runtime.isEmpty()) continue;
            QLockFile lock(QDir(runtime).filePath("worker.lock"));
            qint64 owner = 0;
            if (lock.getLockInfo(&owner, nullptr, nullptr) && owner == worker["ProcessId"].toInteger() &&
                readJson(QDir(runtime).filePath("discovery.json"))["pid"].toInteger() == owner) return runtime;
        } catch (const std::exception &) {}
    }
#endif
    return {};
}
void StudioSetup::openRunningWorkspace() {
    if (locating_ || busy_) return;
    locating_ = true;
    auto *lookup = new QFutureWatcher<QString>(this);
    connect(lookup, &QFutureWatcher<QString>::finished, this, [this, lookup] {
        locating_ = false;
        const auto path = lookup->result();
        lookup->deleteLater();
        if (path.isEmpty()) reportError("The running workspace could not be located. Try again when its worker is ready.");
        else if (QFileInfo(path) == QFileInfo(runtime_)) startWorker();
        else emit openWorkspaceRequested(path);
    });
    lookup->setFuture(QtConcurrent::run(&StudioSetup::runningWorkspace));
}
void StudioSetup::finishGuide() {
    if (!firstRun_) return;
    try {
        check(QDir().mkpath(runtime_), "Cannot create the workspace settings folder.");
        writeJson(QDir(runtime_).filePath("first-run.json"), {{"guide_version",1}});
        firstRun_ = false;
        emit changed();
    } catch (const std::exception &e) { reportError(QString::fromUtf8(e.what())); }
}
void StudioSetup::installBlender() { start({}); }
void StudioSetup::importArchive(const QUrl &archive) {
    if (busy_) return;
    if (!archive.isLocalFile() || archive.toLocalFile().isEmpty()) { reportError("Choose a local Blender ZIP."); return; }
    start(archive.toLocalFile());
}
void StudioSetup::cancelInstall() { cancel_.store(true); }
void StudioSetup::updateProgress(const QString &phase, double value) {
    phase_ = phase;
    progress_ = value;
    emit changed();
}
void StudioSetup::start(const QString &localArchive) {
    if (busy_) return;
    if (!downloadAvailable()) { reportError("No matching verified download is available for this workspace."); return; }
    cancel_.store(false);
    busy_ = true;
    error_.clear();
    updateProgress(localArchive.isEmpty() ? "downloading" : "verifying", -1);
    watcher_.setFuture(QtConcurrent::run([this, runtime=runtime_, config=configPath_, localArchive] {
        try {
            prepareBlender(runtime, config, localArchive, cancel_, [this](const QString &phase, double value) {
                QMetaObject::invokeMethod(this, [this, phase, value] { updateProgress(phase, value); }, Qt::QueuedConnection);
            });
            return QString();
        } catch (const std::exception &e) { return QString::fromUtf8(e.what()); }
    }));
}
