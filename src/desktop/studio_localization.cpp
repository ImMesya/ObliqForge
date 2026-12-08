#include "studio_localization.h"

#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QSaveFile>
#include <QStringList>
#include <utility>

bool StudioLocalization::Catalog::loadLanguage(const QString &language)
{
    if (language == QStringLiteral("en")) {
        QWriteLocker guard(&lock_);
        entries_ = {};
        return true;
    }
    QFile file(QStringLiteral(":/qt/qml/ObliqForge/i18n/%1.json").arg(language));
    if (!file.open(QIODevice::ReadOnly))
        return false;
    auto entries = QJsonDocument::fromJson(file.readAll()).object();
    if (entries.isEmpty())
        return false;
    QWriteLocker guard(&lock_);
    entries_ = std::move(entries);
    return true;
}

bool StudioLocalization::Catalog::isEmpty() const
{
    QReadLocker guard(&lock_);
    return entries_.isEmpty();
}

QString StudioLocalization::Catalog::translate(const char *context, const char *source, const char *, int) const
{
    // The catalogs contain Studio strings only. Other Qt and system contexts use their own text.
    const QByteArrayView name(context);
    if (name != "Main" && name != "GuidedScan" && name != "ProcessingPanel" && name != "PhotoMaskPanel"
        && name != "ExportProfilePanel" && name != "LodPanel" && name != "LodReuseInput"
        && name != "BlenderSettingsPane" && name != "BlenderSettingsDialog" && !name.startsWith("Studio"))
        return {};
    QReadLocker guard(&lock_);
    return entries_.value(QString::fromUtf8(source)).toString();
}

StudioLocalization::StudioLocalization(const QString &runtimePath, bool useSavedLanguage)
{
    if (useSavedLanguage) {
        path_ = QDir(runtimePath).filePath(QStringLiteral("studio-language.json"));
        QFile file(path_);
        if (file.open(QIODevice::ReadOnly))
            applyLanguage(QJsonDocument::fromJson(file.readAll()).object().value(QStringLiteral("language")).toString());
    }
    // Install the translator once. QQmlEngine explicitly refreshes bindings when the catalog changes.
    QCoreApplication::installTranslator(&catalog_);
}

StudioLocalization::~StudioLocalization()
{
    QCoreApplication::removeTranslator(&catalog_);
}

bool StudioLocalization::applyLanguage(const QString &language)
{
    static const QStringList supported = {QStringLiteral("en"), QStringLiteral("ru"), QStringLiteral("uk"),
                                          QStringLiteral("de"), QStringLiteral("fr")};
    if (!supported.contains(language) || !catalog_.loadLanguage(language))
        return false;
    language_ = language;
    return true;
}

bool StudioLocalization::setLanguage(const QString &language)
{
    if (language == language_)
        return true;

    const auto previous = language_;
    if (!applyLanguage(language))
        return false;

    if (!path_.isEmpty()) {
        const auto bytes = QJsonDocument(QJsonObject{{QStringLiteral("language"), language}}).toJson();
        QSaveFile file(path_);
        if (!QDir().mkpath(QFileInfo(path_).absolutePath()) || !file.open(QIODevice::WriteOnly)
            || file.write(bytes) != bytes.size() || !file.commit()) {
            applyLanguage(previous);
            return false;
        }
    }

    emit languageChanged();
    return true;
}
