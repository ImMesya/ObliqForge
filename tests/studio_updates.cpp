#include "studio_updates.h"

#include <QCoreApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSslSocket>
#include <QTemporaryDir>
#include <stdexcept>

int main(int argc, char **argv)
{
    QCoreApplication app(argc, argv);
    const QString repo = "example/ObliqForge";
    auto release = QJsonObject{{"tag_name", "v0.10.0"}, {"draft", false}, {"prerelease", false},
        {"assets", QJsonArray{QJsonObject{{"name", "ObliqForge-0.10.0-windows-x64.zip"}, {"size", 512},
            {"state", "uploaded"}, {"browser_download_url", "https://github.com/example/ObliqForge/releases/download/v0.10.0/ObliqForge-0.10.0-windows-x64.zip"}},
                               QJsonObject{{"name", "ObliqForge-0.10.0-linux-x64.tar.gz"}, {"size", 1024},
            {"state", "uploaded"}, {"browser_download_url", "https://github.com/example/ObliqForge/releases/download/v0.10.0/ObliqForge-0.10.0-linux-x64.tar.gz"}}}}};
    auto read = [&](const QString &version, const QString &platform = "windows-x64") {
        return StudioUpdates::newerRelease(QJsonDocument(release).toJson(), repo, version, platform);
    };
    if (read("0.9.9").version != "0.10.0" || !read("0.3.0", "linux-x64").download.path().endsWith(".tar.gz")
        || !read("0.10.0").download.isEmpty() || !read("1.0.0").download.isEmpty()) return 1;
    release["draft"] = true;
    if (!read("0.3.0").download.isEmpty()) return 2;
    release["draft"] = false;
    release["prerelease"] = true;
    if (!read("0.3.0").download.isEmpty()) return 3;
    release["prerelease"] = false;
    auto assets = release["assets"].toArray();
    auto first = assets[0].toObject();
    first["browser_download_url"] = "https://other.example/ObliqForge-0.10.0-windows-x64.zip";
    assets[0] = first;
    release["assets"] = assets;
    try { read("0.3.0"); return 4; } catch (const std::runtime_error &) {}
    release["tag_name"] = "v0.10.0-extra";
    try { read("0.3.0"); return 5; } catch (const std::runtime_error &) {}
    QTemporaryDir settings;
    if (!settings.isValid()) return 6;
    const auto path = settings.filePath("updates.ini");
    StudioUpdates updates(repo, "0.3.0", "windows-x64", path, true);
    if (!updates.configured() || !updates.automatic()) return 7;
    updates.setAutomatic(false);
    StudioUpdates restarted(repo, "0.3.0", "windows-x64", path, true);
    if (restarted.automatic()) return 8;
    if (!QSslSocket::supportsSsl()) { qCritical("Qt TLS backend is unavailable"); return 9; }
    return 0;
}
