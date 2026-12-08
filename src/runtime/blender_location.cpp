#include "blender_location.h"
#include "blender_distribution.h"
#include "../qualification/run.h"

namespace {
QString clean(const QString &path) {
    return QDir::cleanPath(QDir::fromNativeSeparators(path));
}
QJsonObject withPath(QJsonObject entry, const QString &path) {
    entry["path"] = path;
    return entry;
}
QJsonObject relocateModules(const QJsonObject &binding, const QString &path) {
    auto modules = binding["fbx_modules"].toObject();
    const QDir original = QFileInfo(binding["blender"].toObject()["path"].toString()).absoluteDir();
    const QDir chosen = QFileInfo(path).absoluteDir();
    for (auto it = modules.begin(); it != modules.end(); ++it) {
        const auto module = it.value().toObject();
        const auto relative = original.relativeFilePath(clean(module["path"].toString()));
        check(!QDir::isAbsolutePath(relative) && !relative.startsWith("../"), "FBX module is outside the configured Blender directory");
        it.value() = withPath(module, chosen.filePath(relative));
    }
    return modules;
}
}

QString blenderPreferencePath(const QString &runtime) {
    return QDir(runtime).filePath("blender-location.json");
}
QString selectedBlender(const QString &runtime) {
    const auto file = blenderPreferencePath(runtime);
    if (!QFileInfo::exists(file)) return {};
    const auto preference = readJson(file);
    check(preference["version"] == 1 && preference["path"].isString(), "Invalid blender-location.json. Select Blender again.");
    const auto path = preference["path"].toString();
    check(path.isEmpty() || QDir::isAbsolutePath(path), "Saved Blender path must be absolute");
    return path;
}
QJsonObject referenceBlender(const QJsonObject &config) {
    const auto blender = config["processing"].toObject()["blender"].toObject();
    if (!blender.isEmpty()) return blender;
    if (!config["reference_blender"].toObject().isEmpty()) return config["reference_blender"].toObject();
    if (!PortableBlender::supported || config["schema_version"] != 1) return {};
    return {{"version",PortableBlender::version},{"sha256",PortableBlender::executableSha256},{"runtime_dirs",QJsonArray{}}};
}
QJsonObject blenderLocationInfo(const QJsonObject &config, const QString &selection) {
    const auto blender = referenceBlender(config);
    const auto path = selection.isEmpty() ? blender["path"].toString() : selection;
    QJsonObject info{{"path",path},{"custom",!selection.isEmpty()},{"expected_version",blender["version"]},
                     {"executable_verified",false},{"fbx_modules_verified",false}};
    try {
        check(!blender.isEmpty(), "This runtime has no pinned Blender processing profile");
        if (path.isEmpty()) return info;
        check(QFileInfo(path).isFile(), "Blender executable is missing: " + path);
        const auto hash = sha256(path);
        check(hash == blender["sha256"], "This Blender build differs from the required " + blender["version"].toString()
              + " executable (SHA-256 " + hash + "). Select a matching portable or installed copy.");
        info["executable_verified"] = true;
        const auto fbx = config["export_processing"].toObject();
        if (fbx.isEmpty()) return info;
        check(!fbx.isEmpty() && fbx["blender"].toObject()["sha256"] == hash, "This runtime has no matching FBX profile");
        const auto modules = relocateModules(fbx,path);
        check(!modules.isEmpty(), "No pinned FBX modules");
        for (auto it=modules.begin(); it!=modules.end(); ++it) {
            const auto module=it.value().toObject();
            check(sha256(module["path"].toString()) == module["sha256"], "FBX module differs: " + it.key());
        }
        info["fbx_modules_verified"] = true;
    } catch (const std::exception &e) { info["message"] = QString::fromUtf8(e.what()); }
    return info;
}
void saveBlenderSelection(const QJsonObject &config, const QString &runtime, const QString &selection) {
    QString path;
    if (!selection.isEmpty()) {
        const QFileInfo file(selection);
#ifdef Q_OS_WIN
        const bool executable = file.fileName().compare("blender.exe",Qt::CaseInsensitive)==0;
        check(file.isAbsolute() && file.isFile() && executable, "Select an existing blender.exe");
#else
        const bool executable = file.fileName() == "blender" && file.isExecutable();
        check(file.isAbsolute() && file.isFile() && executable, "Select an existing Blender executable");
#endif
        path = file.canonicalFilePath();
        const auto info = blenderLocationInfo(config,path);
        check(info["executable_verified"].toBool(), info["message"].toString());
    }
    writeJson(blenderPreferencePath(runtime), {{"version",1},{"path",path}});
}
QJsonObject configWithBlenderLocation(const QJsonObject &base, const QString &runtime, const QString &selection) {
    if (selection.isEmpty()) return base;
    QJsonObject result = base;
    if (base["processing"].toObject()["blender"].toObject().isEmpty())
        result["reference_blender"] = withPath(referenceBlender(base),selection);
    for (const QString key : {"processing","export_processing"}) {
        auto binding = result.value(key).toObject();
        if (binding.isEmpty()) continue;
        if (binding.contains("fbx_modules")) binding["fbx_modules"] = relocateModules(binding,selection);
        binding["blender"] = withPath(binding["blender"].toObject(),selection);
        result[key] = binding;
    }
    auto profiles = base["profiles"].toObject();
    const QString directory = QDir(runtime).filePath("blender-profiles");
    for (auto it=profiles.begin(); it!=profiles.end(); ++it) {
        auto spec=it.value().toObject();
        const auto source=spec["path"].toString();
        check(sha256(source)==spec["sha256"], "Original reconstruction profile changed: " + it.key());
        auto profile=readJson(source);
        auto tools=profile["tools"].toObject();
        const auto blender=tools["blender"].toObject();
        check(!blender["sha256"].toString().isEmpty(), "Profile has no pinned Blender executable");
        if (QFileInfo(clean(blender["path"].toString())) == QFileInfo(clean(selection))) continue;
        tools["blender"]=withPath(blender,selection);
        profile["tools"]=tools;
        const QString digest=QString::fromLatin1(QCryptographicHash::hash(QJsonDocument(profile).toJson(),QCryptographicHash::Sha256).toHex());
        const auto copy=QDir(directory).filePath(digest+".json");
        check(QDir().mkpath(directory), "Cannot create local Blender profile directory");
        if (!QFileInfo::exists(copy)) writeJson(copy,profile);
        check(sha256(copy)==digest,"Saved reconstruction profile copy changed");
        spec["source_profile_sha256"]=spec["sha256"];
        spec["sha256"]=digest;
        spec["path"]=copy;
        it.value()=spec;
    }
    result["profiles"]=profiles;
    return result;
}
