#include "blender_location.h"
#include "blender_distribution.h"
#include "blender_builds.h"
#include "../qualification/run.h"
#ifdef Q_OS_WIN
#include <qt_windows.h>
#endif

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
QJsonObject qualifiedBuild(const QString &hash) {
    if (!PortableBlender::supported) return {};
    static const auto builds = QJsonDocument::fromJson(blenderBuildsJson).object();
    return builds[hash].toObject();
}
QString installedVersion(const QString &path) {
    QProcess process;
#ifdef Q_OS_WIN
    process.setCreateProcessArgumentsModifier([](QProcess::CreateProcessArguments *options) {
        options->flags |= CREATE_NO_WINDOW;
    });
#endif
    process.start(path,{"--version"});
    check(process.waitForStarted(3000), "Cannot start Blender: " + process.errorString());
    if (!process.waitForFinished(5000)) {
        process.kill();
        process.waitForFinished(2000);
        check(false,"Blender did not report its version.");
    }
    static const QRegularExpression version(R"((?:^|[\r\n])Blender\s+(\d+\.\d+(?:\.\d+)?))");
    const auto match = version.match(QString::fromUtf8(process.readAllStandardOutput()));
    check(process.exitStatus() == QProcess::NormalExit && process.exitCode() == 0 && match.hasMatch(),
          "The selected file did not report a Blender version.");
    return match.captured(1);
}
QJsonObject selectedReference(const QJsonObject &config, const QString &path, const QString &hash,
                              const QJsonObject &selection = {}) {
    const auto previous = referenceBlender(config);
    if (previous["sha256"] == hash) return withPath(previous,path);
    auto version = qualifiedBuild(hash)["version"].toString();
    if (version.isEmpty() && selection["sha256"] == hash)
        version = selection["blender_version"].toString();
    // Only an explicit selection may start a previously unknown executable.
    // Refreshing settings or connecting the worker must stay passive.
    if (version.isEmpty()) {
        check(selection.isEmpty(), "Blender at the saved location changed. Select it again in Tools to verify the new build.");
        version = installedVersion(path);
    }
    return {{"path",path},{"version",version},{"sha256",hash},{"runtime_dirs",QJsonArray{}}};
}
QJsonObject installedFbxModules(const QJsonObject &blender) {
    const auto layout = qualifiedBuild(PortableBlender::executableSha256)["fbx_modules"].toObject();
    const auto version = QVersionNumber::fromString(blender["version"].toString());
    const auto series = QString::number(version.majorVersion())+"."+QString::number(version.minorVersion());
    const auto root = QFileInfo(blender["path"].toString()).absoluteDir();
    QJsonObject modules;
    for (auto it = layout.begin(); it != layout.end(); ++it) {
        auto relative = it.value().toObject()["path"].toString();
        relative.replace(0,relative.indexOf('/'),series);
        auto path = root.filePath(relative);
        if (!QFileInfo::exists(path) && relative.contains("/addons_core/"))
            path = root.filePath(relative.replace("/addons_core/","/addons/"));
        if (!QFileInfo(path).isFile()) return {};
        modules[it.key()] = QJsonObject{{"path",path},{"sha256",sha256(path)}};
    }
    return modules;
}
QJsonObject selectedExport(QJsonObject binding, const QJsonObject &blender, const QJsonObject &selection = {}) {
    if (binding.isEmpty()) {
        if (qualifiedBuild(blender["sha256"].toString()).isEmpty()) return {};
        binding = bundledMeshProcessing(blender);
        if (binding.isEmpty()) return {};
        const auto modules = installedFbxModules(blender);
        if (modules.isEmpty()) return {};
        binding["operation_family"] = "fbx-export/1";
        binding["fbx_modules"] = modules;
        return binding;
    }
    const auto package = selection["export_package"].toObject();
    const auto previous = binding["blender"].toObject();
    const auto path = blender["path"].toString();
    if (!package.isEmpty()) {
        const auto modules = installedFbxModules(blender);
        if (modules.isEmpty()) return {};
        binding["blender"] = blender;
        binding["fbx_modules"] = modules;
        binding["scripts_root"] = package["scripts_root"];
        binding["script_sha256"] = package["script_sha256"];
        binding.remove("capability_receipt");
        return binding;
    }
    if (previous["sha256"] == blender["sha256"]) {
        binding["fbx_modules"] = relocateModules(binding,path);
        binding["blender"] = withPath(previous,path);
        return binding;
    }
    const auto hash = blender["sha256"].toString();
    const auto build = qualifiedBuild(hash);
    const auto registryHash = binding["script_sha256"].toObject()["blender-builds.json"].toString();
    if (build.isEmpty() || registryHash.isEmpty()) return {};
    const auto registry = QDir(binding["scripts_root"].toString()).filePath("blender-builds.json");
    check(sha256(registry) == registryHash, "FBX Blender build registry has changed");
    if (readJson(registry)[hash] != build) return {};
    auto modules = build["fbx_modules"].toObject();
    const auto root = QFileInfo(path).absoluteDir();
    for (auto it = modules.begin(); it != modules.end(); ++it) {
        const auto module = it.value().toObject();
        it.value() = withPath(module,root.filePath(module["path"].toString()));
    }
    binding["blender"] = blender;
    binding["fbx_modules"] = modules;
    binding.remove("capability_receipt");
    return binding;
}
QJsonObject snapshotExportPackage(const QString &runtime) {
    const auto package = QDir(runtime).filePath("blender-export-packages/"+QUuid::createUuid().toString(QUuid::WithoutBraces));
    const QDir installed(QCoreApplication::applicationDirPath()+"/processing");
    check(QFileInfo(installed.filePath("fbx_engine.py")).isFile(), "The Studio FBX export package is missing.");
    check(QDir().mkpath(package), "Cannot create a Blender export package");
    QJsonObject files;
    for (const auto &file : installed.entryInfoList({"*.py","*.json"},QDir::Files)) {
        const auto name = file.fileName();
        const auto target = package+"/"+name;
        check(QFile::copy(file.absoluteFilePath(),target), "Cannot copy Blender export code: "+name);
        files[name] = sha256(target);
    }
    return {{"scripts_root",package},{"script_sha256",files}};
}
}

QString blenderPreferencePath(const QString &runtime) {
    return QDir(runtime).filePath("blender-location.json");
}
QJsonObject blenderSelection(const QString &runtime) {
    const auto file = blenderPreferencePath(runtime);
    if (!QFileInfo::exists(file)) return {};
    const auto preference = readJson(file);
    check(preference["version"] == 1 && preference["path"].isString(), "Invalid blender-location.json. Select Blender again.");
    const auto path = preference["path"].toString();
    check(path.isEmpty() || QDir::isAbsolutePath(path), "Saved Blender path must be absolute");
    return preference;
}
QString selectedBlender(const QString &runtime) {
    return blenderSelection(runtime)["path"].toString();
}
QJsonObject referenceBlender(const QJsonObject &config) {
    if (!config["reference_blender"].toObject().isEmpty()) return config["reference_blender"].toObject();
    const auto blender = config["processing"].toObject()["blender"].toObject();
    if (!blender.isEmpty()) return blender;
    if (!PortableBlender::supported || config["schema_version"] != 1) return {};
    return {{"version",PortableBlender::version},{"sha256",PortableBlender::executableSha256},{"runtime_dirs",QJsonArray{}}};
}
QJsonObject bundledMeshProcessing(const QJsonObject &blender) {
    const auto app = QCoreApplication::applicationDirPath();
    const auto receiptPath = app + "/scan-package.json";
    if (!QFileInfo::exists(receiptPath)) return {};
    const auto receipt = readJson(receiptPath);
    const auto package = receipt["package"].toString();
    const auto files = receipt["files"].toObject();
    static const QRegularExpression digest("^[0-9a-f]{64}$");
    check(digest.match(package).hasMatch() && files.contains("engine.py"), "Invalid bundled mesh processing receipt");
    const QFileInfo scripts(app + "/scan-packages/" + package);
    check(scripts.isDir() && scripts.canonicalFilePath() == scripts.absoluteFilePath(), "Invalid bundled mesh processing directory");
    QJsonObject binding{{"adapter", "blender-assets/1"}, {"blender", blender},
        {"quad_tangent_policy", "serial-native-mikk-v1"}, {"scripts_root", scripts.canonicalFilePath()},
        {"script_sha256", files}, {"scan_uv_fallback", "scan-smart32-v1"}};
    if (receipt["uv_overlap_repair"] == "scan-split-overlap-v1")
        binding["scan_uv_overlap_repair"] = receipt["uv_overlap_repair"];
    return binding;
}
QJsonObject blenderLocationInfo(const QJsonObject &config, const QString &selection, const QJsonObject &preference) {
    auto blender = referenceBlender(config);
    const auto path = selection.isEmpty() ? blender["path"].toString() : selection;
    const auto previous = config["export_processing"].toObject();
    QJsonObject info{{"path",path},{"custom",!selection.isEmpty()},{"expected_version",blender["version"]},
                     {"executable_verified",false},{"fbx_configured",!previous.isEmpty()},{"fbx_modules_verified",false}};
    try {
        check(!blender.isEmpty() || !selection.isEmpty() || PortableBlender::supported, "This runtime has no pinned Blender processing profile");
        if (path.isEmpty()) return info;
        check(QFileInfo(path).isFile(), "Blender executable is missing: " + path);
        const auto hash = sha256(path);
        check(!selection.isEmpty() || blender["sha256"] == hash,
              "The default Blender executable changed. Choose its location to verify the installed build.");
        blender = selectedReference(config,path,hash,preference);
        info["expected_version"] = blender["version"];
        info["sha256"] = hash;
        info["executable_verified"] = true;
        const auto fbx = selectedExport(previous,blender,preference);
        if (previous.isEmpty() && fbx.isEmpty()) return info;
        check(!fbx.isEmpty(), preference["export_package"].isObject()
            ? "The installed Blender does not provide the required FBX modules."
            : "Choose Blender again to use the current FBX export package.");
        const auto modules = fbx["fbx_modules"].toObject();
        check(!modules.isEmpty(), "No pinned FBX modules");
        for (auto it=modules.begin(); it!=modules.end(); ++it) {
            const auto module=it.value().toObject();
            check(sha256(module["path"].toString()) == module["sha256"], "FBX module differs: " + it.key());
        }
        info["fbx_modules_verified"] = true;
        info["fbx_configured"] = true;
    } catch (const std::exception &e) { info["message"] = QString::fromUtf8(e.what()); }
    return info;
}
void saveBlenderSelection(const QJsonObject &config, const QString &runtime, const QString &selection) {
    QJsonObject preference{{"version",1},{"path",""},{"sha256",""}};
    if (!selection.isEmpty()) {
        const QFileInfo file(selection);
#ifdef Q_OS_WIN
        const bool executable = file.fileName().compare("blender.exe",Qt::CaseInsensitive)==0;
        check(file.isAbsolute() && file.isFile() && executable, "Select an existing blender.exe");
#else
        const bool executable = file.fileName() == "blender" && file.isExecutable();
        check(file.isAbsolute() && file.isFile() && executable, "Select an existing Blender executable");
#endif
        const auto path = file.canonicalFilePath();
        const auto hash = sha256(path);
        const auto blender = selectedReference(config,path,hash);
        preference["path"] = path;
        preference["sha256"] = hash;
        preference["blender_version"] = blender["version"];
        if (PortableBlender::supported && !config["export_processing"].toObject().isEmpty())
            preference["export_package"] = snapshotExportPackage(runtime);
    }
    writeJson(blenderPreferencePath(runtime),preference);
}
QJsonObject configWithBlenderLocation(const QJsonObject &base, const QString &runtime, const QJsonObject &selection) {
    const auto path = selection["path"].toString();
    if (path.isEmpty()) return base;
    // A new job pins the current file only after its build has been verified.
    const auto hash = sha256(path);
    const auto reference = selectedReference(base,path,hash,selection);
    QJsonObject result = base;
    result["reference_blender"] = reference;
    auto processing = base["processing"].toObject();
    const auto processingBlender = processing["blender"].toObject();
    if (processingBlender["sha256"] == hash) {
        processing["blender"] = withPath(processingBlender,path);
        result["processing"] = processing;
    } else if (processing.isEmpty()) {
        const auto bundled = bundledMeshProcessing(reference);
        if (!bundled.isEmpty()) result["processing"] = bundled;
    }
    const auto exporter = selectedExport(base["export_processing"].toObject(),reference,selection);
    if (!exporter.isEmpty()) result["export_processing"] = exporter;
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
        if (blender["sha256"] != hash || QFileInfo(clean(blender["path"].toString())) == QFileInfo(clean(path))) continue;
        tools["blender"]=withPath(blender,path);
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
