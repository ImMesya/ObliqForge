#include "mesh_import_job.h"
#include "asset_job.h"
#include "blender_location.h"
#include "reference_job.h"
#include <QStorageInfo>

QJsonObject meshImportOptions(const QString &path, const QStringList &readRoots) {
    const QFileInfo file(canonicalAllowed(path, readRoots));
    const auto suffix = file.suffix().toLower();
    check(file.isFile() && (suffix == "fbx" || suffix == "glb"), "Choose a static FBX or GLB file");
    check(file.size() > 0 && file.size() <= 512LL * 1024 * 1024, "Model file must be between 1 byte and 512 MiB");
    return {{"path", file.absoluteFilePath()}, {"name", file.fileName()}, {"format", suffix}, {"sha256", sha256(file.absoluteFilePath())}};
}

QJsonObject snapshotMesh(const QJsonObject &options, const QString &directory, qint64 reserve) {
    const auto path = options["path"].toString();
    const QStorageInfo disk(QFileInfo(directory).absolutePath());
    check(disk.isReady() && disk.bytesAvailable() - QFileInfo(path).size() >= reserve, "Insufficient disk space for model import");
    rejectReparsePath(directory);
    check(QDir().mkpath(directory), "Cannot create model input snapshot directory");
    const auto copy = directory + "/input." + options["format"].toString();
    check(QFile::copy(path, copy) && sha256(copy) == options["sha256"], "Selected model changed during submission");
    flushFileDurable(copy);
    return {{"path", copy}, {"sha256", options["sha256"]}};
}

QJsonObject gameProcessingBinding(const QJsonObject &config) {
    const auto blender = referenceBlender(config);
    check(!blender["path"].toString().isEmpty(), "Choose Blender in Settings → Tools before importing a model");
    const auto binding = bundledMeshProcessing(blender);
    check(binding["script_sha256"].toObject().contains("import_game_mesh.py"),
          "The installed worker is missing its mesh processing package");
    return binding;
}

void performMeshImport(const QString &project, const QJsonObject &job, const QString &work,
    const std::shared_ptr<ProcessTree> &tree, JobOutcome &outcome) {
    Database database(project + "/obliqforge.sqlite");
    const auto id = job["job_id"].toString();
    const auto snapshot = job["mesh_snapshot"].toObject();
    const auto input = canonicalAllowed(snapshot["path"].toString(), {project + "/jobs"});
    check(sha256(input) == snapshot["sha256"], "PINNED_MODEL_CHANGED: original import snapshot is unavailable");
    const auto binding = job["processing_binding"].toObject();
    verifyProcessingBinding(binding);
    const auto scripts = project + "/jobs/" + id + "/processing-scripts";
    copyTree(binding["scripts_root"].toString(), scripts, binding["script_sha256"].toObject());
    const auto script = canonicalAllowed(scripts + "/import_game_mesh.py", {scripts});
    auto current = getJob(database.db, id);
    current["progress"] = QJsonObject{{"stage", "import_mesh"}, {"percent", QJsonValue::Null}};
    storeJob(database.db, current);
    const auto output = work + "/master";
    const auto log = work + "/import_mesh.log";
    auto env = QProcessEnvironment::systemEnvironment();
    env.insert("OPENBLAS_NUM_THREADS", "1");
    env.insert("PYTHONNOUSERSITE", "1");
    const auto process = tree->execute(binding["blender"].toObject()["path"].toString(),
        {"--background", "--factory-startup", "--disable-autoexec", "--offline-mode", "--threads", "4",
         "--python-exit-code", "1", "--python", script, "--", input, output}, work, env, log, 1200000);
    if (!process.normalExit || process.exitCode || process.cancelled || process.timedOut) {
        QFile file(log);
        QString message = "Blender could not import the model. See " + log;
        if (file.open(QIODevice::ReadOnly) && file.seek(qMax(qint64(0), file.size() - 8192)))
            for (const auto &line : file.readAll().split('\n'))
                if (line.startsWith("ValueError: ")) message = QString::fromUtf8(line.mid(12)).trimmed();
        throw PipelineFailure("MODEL_IMPORT_FAILED", message);
    }
    check(sha256(input) == snapshot["sha256"], "PINNED_MODEL_CHANGED");
    const auto report = readJson(output + "/mesh-import.json");
    const auto triangles = report["statistics"].toObject().value("triangles");
    const auto validation = report["validation"].toObject();
    check(triangles.toInt() > 0 && validation["status"] == "passed", "Invalid model import report");
    auto source = job["params"].toObject();
    source.remove("path");
    QJsonObject manifest{{"schema_version", 1}, {"kind", "master"}, {"method", "external_mesh"},
        {"job_id", id}, {"created_utc", nowUtc()}, {"units", "unknown"},
        {"coordinate_system", "Blender import; right-handed, Z up; physical scale unmeasured"},
        {"quality_status", "unverified"}, {"imported_mesh", source}, {"display", report["display"]},
        {"processing", QJsonObject{{"statistics", report["statistics"]}}}, {"validation", validation},
        {"blender_sha256", binding["blender"].toObject()["sha256"]},
        {"script_sha256", binding["script_sha256"]}, {"files", treeHashes(output)}};
    publishMaster(database, project, job, output, manifest,
        {{"method", "external_mesh"}, {"quality_status", "unverified"}, {"actual_triangles", triangles}}, tree, outcome);
}
