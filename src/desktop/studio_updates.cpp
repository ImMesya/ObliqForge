#include "studio_updates.h"

#include <QDesktopServices>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QNetworkReply>
#include <QRegularExpression>
#include <QSettings>
#include <QTimer>
#include <QVersionNumber>
#include <stdexcept>
#include <utility>

namespace {
constexpr qsizetype maxResponseBytes = 256 * 1024;
constexpr int timeoutMs = 8000;

QVersionNumber stableVersion(const QString &text)
{
    static const QRegularExpression format(QStringLiteral(R"(^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$)"));
    if (!format.match(text).hasMatch())
        return {};
    qsizetype parsed = 0;
    const auto result = QVersionNumber::fromString(text, &parsed);
    return parsed == text.size() ? result : QVersionNumber{};
}
}

StudioUpdates::StudioUpdates(QString repository, QString installedVersion, QString platform,
                             QString settingsPath, bool requestsAllowed, QObject *parent)
    : QObject(parent), repository_(std::move(repository)), installedVersion_(std::move(installedVersion)),
      platform_(std::move(platform)), settingsPath_(std::move(settingsPath)), requestsAllowed_(requestsAllowed)
{
    if (configured()) {
        QSettings settings(settingsPath_, QSettings::IniFormat);
        automatic_ = settings.value(QStringLiteral("checkAtStartup"), true).toBool();
    }
}

void StudioUpdates::setAutomatic(bool enabled)
{
    if (!configured() || enabled == automatic_)
        return;
    QSettings settings(settingsPath_, QSettings::IniFormat);
    settings.setValue(QStringLiteral("checkAtStartup"), enabled);
    settings.sync();
    if (settings.status() == QSettings::NoError)
        automatic_ = enabled;
    emit automaticChanged();
}

StudioUpdates::Release StudioUpdates::newerRelease(const QByteArray &body, const QString &repository,
                                                    const QString &installedVersion, const QString &platform)
{
    const auto document = QJsonDocument::fromJson(body);
    const auto release = document.object();
    const auto tag = release.value(QStringLiteral("tag_name")).toString();
    if (!document.isObject() || !release.value(QStringLiteral("draft")).isBool()
        || !release.value(QStringLiteral("prerelease")).isBool() || !tag.startsWith('v')
        || !release.value(QStringLiteral("assets")).isArray())
        throw std::runtime_error("Invalid release metadata");
    if (release.value(QStringLiteral("draft")).toBool() || release.value(QStringLiteral("prerelease")).toBool())
        return {};

    const auto version = tag.mid(1);
    const auto published = stableVersion(version);
    const auto installed = stableVersion(installedVersion);
    if (published.isNull() || installed.isNull())
        throw std::runtime_error("Invalid release version");
    if (published <= installed)
        return {};

    const bool windows = platform == QStringLiteral("windows-x64");
    if (!windows && platform != QStringLiteral("linux-x64"))
        throw std::runtime_error("Unsupported release platform");
    const auto suffix = windows ? QStringLiteral(".zip") : QStringLiteral(".tar.gz");
    const auto filename = QStringLiteral("ObliqForge-%1-%2%3").arg(version, platform, suffix);
    const QUrl expected(QStringLiteral("https://github.com/%1/releases/download/%2/%3").arg(repository, tag, filename));
    for (const auto &entry : release.value(QStringLiteral("assets")).toArray()) {
        const auto asset = entry.toObject();
        if (asset.value(QStringLiteral("name")).toString() != filename
            || asset.value(QStringLiteral("state")).toString() != QStringLiteral("uploaded")
            || asset.value(QStringLiteral("size")).toInteger() <= 0)
            continue;
        if (QUrl(asset.value(QStringLiteral("browser_download_url")).toString(), QUrl::StrictMode) == expected)
            return {version, expected};
    }
    throw std::runtime_error("No release archive for this platform");
}

void StudioUpdates::check()
{
    if (!configured() || pending_)
        return;

    QNetworkRequest request(QUrl(QStringLiteral("https://api.github.com/repos/%1/releases/latest").arg(repository_)));
    request.setRawHeader("Accept", "application/vnd.github+json");
    request.setRawHeader("User-Agent", "ObliqForge-Studio");
    request.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::SameOriginRedirectPolicy);
    auto *reply = network_.get(request);
    pending_ = reply;
    state_ = QStringLiteral("checking");
    emit changed();

    reply->setReadBufferSize(maxResponseBytes + 1);
    connect(reply, &QNetworkReply::readyRead, this, [reply] {
        if (reply->bytesAvailable() > maxResponseBytes)
            reply->abort();
    });
    QTimer::singleShot(timeoutMs, reply, [reply] {
        if (reply->isRunning())
            reply->abort();
    });
    connect(reply, &QNetworkReply::finished, this, [this, reply] {
        pending_.clear();
        reply->deleteLater();
        release_ = {};
        state_ = QStringLiteral("failed");
        if (reply->error() == QNetworkReply::NoError && reply->bytesAvailable() <= maxResponseBytes
            && reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt() == 200) {
            try {
                release_ = newerRelease(reply->readAll(), repository_, installedVersion_, platform_);
                state_ = release_.download.isEmpty() ? QStringLiteral("current") : QStringLiteral("available");
            } catch (const std::runtime_error &) {
                // The UI shows a neutral failure for missing or malformed release metadata.
            }
        }
        emit changed();
        if (!release_.download.isEmpty())
            emit updateAvailable();
    });
}

bool StudioUpdates::openDownload() const
{
    return state_ == QStringLiteral("available") && QDesktopServices::openUrl(release_.download);
}
