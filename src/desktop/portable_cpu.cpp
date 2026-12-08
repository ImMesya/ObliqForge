#include "portable_cpu.h"
#include "../qualification/profiles.h"
#include "../runtime/blender_distribution.h"

namespace {
QString packageFile(const QString &root, const QString &relative)
{
    const auto path = QFileInfo(QDir(root).filePath(relative)).canonicalFilePath();
    const auto base = QFileInfo(root).canonicalFilePath();
    check(!base.isEmpty() && !relative.isEmpty() && QDir::isRelativePath(relative)
          && path.startsWith(base + "/") && QFileInfo(path).isFile(), "Invalid file in the CPU package: " + relative);
    return path;
}
}

void configurePortableCpu(QJsonObject &config, const QString &runtime, const QString &app)
{
    const auto root = app + "/native-cpu";
    if (!QFileInfo::exists(root)) return;
    auto profiles = config["profiles"].toObject();
    const QString key = "cpu-roi-off-v1";
    const auto prior = profiles.value(key).toObject();
    if ((!profiles.isEmpty() && prior["distribution"] != "bundled-cpu-v1") ||
        (config.contains("processing") && prior.isEmpty())) return;
    // The native backends require an ASCII staging directory. The reference workflow
    // and the local project service remain available on other paths.
    const auto staging = config["staging_root"].toString();
    if (staging.toLatin1() != staging.toUtf8()) return;
    const auto manifest = readJson(packageFile(root, "manifest.json"));
    check(manifest["schema_version"] == 1 && manifest["source_profile_sha256"] ==
          "ed09d07a9d3675d1c8236629ceabf294a51665a806a70a4482255bdcce684449", "Unsupported CPU package");
    const auto files = manifest["files"].toObject();
    for (auto it = files.begin(); it != files.end(); ++it)
        check(sha256(packageFile(root, it.key())) == it.value(), "CPU package file changed: " + it.key());
    auto profile = manifest["profile"].toObject();
    check(profileIdentity(profile)["profile_id"] == key, "Invalid bundled CPU profile");
    auto tools = profile["tools"].toObject();
    for (const QString name : {"colmap", "InterfaceCOLMAP", "DensifyPointCloud", "ReconstructMesh", "TextureMesh"}) {
        auto entry = tools[name].toObject();
        const auto relative = entry["path"].toString();
        check(files.contains(relative) && files[relative] == entry["sha256"], "Unpinned CPU tool: " + name);
        const auto path = packageFile(root, relative);
        entry["path"] = path;
        entry["runtime_dirs"] = QJsonArray{QFileInfo(path).absolutePath()};
        tools[name] = entry;
    }
    auto blender = tools["blender"].toObject();
    check(blender["sha256"] == PortableBlender::executableSha256, "Incompatible Blender in CPU profile");
    blender["path"] = QDir(runtime).filePath(QString("tools/") + PortableBlender::folder + "/blender.exe");
    tools["blender"] = blender;
    profile["tools"] = tools;
    const auto bytes = QJsonDocument(profile).toJson();
    const auto hash = QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex());
    const auto dir = runtime + "/bundled-profiles";
    const auto path = dir + "/" + hash + ".json";
    check(QDir().mkpath(dir), "Cannot create CPU profile folder");
    if (!QFileInfo::exists(path)) writeJson(path, profile);
    check(sha256(path) == hash, "Local CPU profile changed");
    profiles[key] = QJsonObject{{"path", path}, {"sha256", hash}, {"qualification_status", "candidate"},
                                {"distribution", "bundled-cpu-v1"}};
    const auto receipt = readJson(packageFile(app, "scan-package.json"));
    const auto scripts = receipt["files"].toObject();
    const auto scriptsRoot = app + "/scan-packages/" + receipt["package"].toString();
    check(QRegularExpression("^[0-9a-f]{64}$").match(receipt["package"].toString()).hasMatch() &&
          scripts.contains("engine.py"), "Incomplete portable processing package");
    for (auto it = scripts.begin(); it != scripts.end(); ++it)
        check(sha256(packageFile(scriptsRoot, it.key())) == it.value(), "Processing script changed: " + it.key());
    config["profiles"] = profiles;
    config["processing"] = QJsonObject{{"adapter","blender-assets/1"},{"quad_tangent_policy","serial-native-mikk-v1"},
        {"blender",blender},{"scripts_root",scriptsRoot},{"script_sha256",scripts}};
    config["validator_sha256"] = sha256(packageFile(app, "check_master.py"));
}
