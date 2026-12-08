#include "run.h"
#include "profiles.h"

void check(bool ok, const QString &reason) {
    if (!ok) throw std::runtime_error(reason.toStdString());
}

static QString backendError(const QString &stage,const QString &log) {
    if(stage=="mapper") {
        QFile file(log);
        if(file.open(QIODevice::ReadOnly)) {
            file.seek(qMax<qint64>(0,file.size()-65536));
            if(file.readAll().contains("No good initial image pair found"))
                return "COLMAP found no starting image pair with enough shared detail. Use named reference views "
                       "for directional images, or add overlapping photographs. Log: "+log;
        }
    }
    return "Backend failure in "+stage+"; log: "+log;
}
QString nowUtc() { return QDateTime::currentDateTimeUtc().toString(Qt::ISODateWithMs); }

QString sha256(const QString &path) {
    QFile file(path);
    check(file.open(QIODevice::ReadOnly), "Cannot read " + path);
    QCryptographicHash hash(QCryptographicHash::Sha256);
    check(hash.addData(&file), "Hash failed: " + path);
    return QString::fromLatin1(hash.result().toHex());
}
QJsonObject readJson(const QString &path) {
    QFile file(path);
    check(file.open(QIODevice::ReadOnly), "Cannot open JSON: " + path);
    QJsonParseError error;
    const auto doc = QJsonDocument::fromJson(file.readAll(), &error);
    check(doc.isObject(), "Invalid JSON: " + path + " " + error.errorString());
    return doc.object();
}
void writeJson(const QString &path, const QJsonObject &obj) {
    QSaveFile file(path);
    file.setDirectWriteFallback(false);
    const auto bytes = QJsonDocument(obj).toJson();
    check(file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size() && file.commit(),
          "Cannot publish JSON: " + path);
}

Run::Run(QString directory, const QString &profilePath, const QString &operation) : dir(directory) {
    timer.start();
    report = {{"schema",1},{"operation",operation},{"state","validating"},{"started_utc",nowUtc()},
              {"pid",QCoreApplication::applicationPid()},{"host_executable",QCoreApplication::applicationFilePath()},
              {"units","unknown"},{"effective_device","unknown"}};
    save();
    try {
        profile = readJson(profilePath);
        report["profile_detail"] = profileIdentity(profile);
        report["roi_policy"] = report["profile_detail"].toObject()["roi_policy"];
        report["profile_sha256"] = sha256(profilePath);
        bool ok;
        const auto seconds = qEnvironmentVariable("OBLIQ_TIMEOUT_SECONDS", "14400").toInt(&ok);
        check(ok && seconds >= 1 && seconds <= 86400, "Timeout must be 1..86400 seconds");
        limitMs = qint64(seconds) * 1000;
        report["timeout_seconds"] = seconds;
        report["state"] = "running";
        save();
    } catch (const std::exception &e) {
        finish("failed", QString::fromUtf8(e.what()));
        throw;
    }
}
void Run::save() const {
    auto copy = report;
    copy["stages"] = stages;
    writeJson(dir.filePath("report.json"), copy);
    if (observer) observer(copy);
}
void Run::restore(const QJsonObject &snapshot) {
    check(snapshot["profile_sha256"] == report["profile_sha256"], "Checkpoint profile changed");
    cachedStages = snapshot["stages"].toArray();
    const QSet<QString> reserved{"stages","started_utc","finished_utc","duration_ms","state","pid","host_executable","operation","error"};
    for (auto it = snapshot.begin(); it != snapshot.end(); ++it)
        if (!reserved.contains(it.key())) report[it.key()] = it.value();
    report["resumed"] = true;
}
bool Run::reused(const QString &stage) const {
    for (const auto &value : stages) {
        const auto item = value.toObject();
        if (item["stage"] == stage) return item["reused"].toBool();
    }
    return false;
}
bool Run::hasCachedStage(const QString &stage) const {
    for (const auto &value : cachedStages)
        if (value.toObject()["stage"] == stage) return true;
    return false;
}
void Run::checkpoint(const QString &stage) {
    save();
    if (checkpointWriter && !reused(stage)) {
        auto copy = report;
        copy["stages"] = stages;
        checkpointWriter(stage, copy);
    }
}
void Run::finish(const QString &state, const QString &error) {
    report["state"] = state;
    report["finished_utc"] = nowUtc();
    report["duration_ms"] = timer.elapsed();
    if (!error.isEmpty()) report["error"] = error;
    save();
}
QString Run::execute(const QString &stage, const QString &tool, const QStringList &args) {
    QStringList effectiveArgs=args;
    if(roiDisabled(profile) && QStringList{"InterfaceCOLMAP","DensifyPointCloud","ReconstructMesh","TextureMesh"}.contains(tool)) {
        check(dir.entryList({"*.cfg","*.obb"},QDir::Files|QDir::Hidden).isEmpty(),
              "UNTRUSTED_DENSE_STATE: unexpected backend configuration or ROI sidecar");
        check(!args.contains("--config-file") && !args.contains("-c"),"Backend configuration must be controlled by the profile adapter");
        const auto configPath=dir.filePath("obliqforge-empty.conf");
        if(!QFileInfo::exists(configPath)) {
            QSaveFile file(configPath);
            check(file.open(QIODevice::WriteOnly)&&file.commit(),"Cannot create controlled empty backend configuration");
        }
        check(QFileInfo(configPath).isFile()&&QFileInfo(configPath).size()==0,"Controlled backend configuration changed");
        report["backend_config"]=QJsonObject{{"path","obliqforge-empty.conf"},{"sha256",sha256(configPath)},{"policy","explicit empty config; implicit .cfg and .obb rejected"}};
        effectiveArgs << "--config-file" << configPath;
    }
    const auto entry = profile["tools"].toObject().value(tool).toObject();
    const auto exe = entry["path"].toString();
    const auto logName = QString("%1-%2.log").arg(stages.size()+1, 2, 10, QChar('0')).arg(stage);
    const auto log = dir.filePath(logName);
    QStringList normalized;
    const auto root = QDir::fromNativeSeparators(cacheRoot.isEmpty() ? dir.absolutePath() : cacheRoot);
    for (auto arg : effectiveArgs) normalized << QDir::fromNativeSeparators(arg).replace(root, "$WORK");
    QJsonObject identity{{"tool",tool},{"sha256",entry["sha256"]},{"args",QJsonArray::fromStringList(normalized)}};
    if (roiDisabled(profile)) identity["profile_contract"] = profileIdentity(profile);
    const auto signature = QString::fromLatin1(QCryptographicHash::hash(
        QJsonDocument(identity).toJson(QJsonDocument::Compact), QCryptographicHash::Sha256).toHex());
    if (stages.size() < cachedStages.size()) {
        auto cached = cachedStages.at(stages.size()).toObject();
        check(cached["state"] == "completed" && cached["stage"] == stage && cached["signature"] == signature,
            "Checkpoint stage arguments changed: " + stage);
        cached["reused"] = true;
        cached["reused_utc"] = nowUtc();
        stages.append(cached);
        save();
        const auto native = cached["native_logs"].toArray();
        return dir.filePath(native.isEmpty() ? cached["log"].toString() : native.first().toString());
    }
    QJsonObject record{{"stage",stage},{"tool",tool},{"executable",exe},{"version",entry["version"]},
        {"sha256",entry["sha256"]},{"args",QJsonArray::fromStringList(effectiveArgs)},{"cwd",dir.absolutePath()},
        {"started_utc",nowUtc()},{"log",logName},{"state","running"},{"exit_code",QJsonValue::Null},{"signature",signature}};
    stages.append(record);
    save();
    QElapsedTimer elapsed;
    elapsed.start();
    auto close = [&](QString state) {
        record["finished_utc"] = nowUtc();
        record["elapsed_ms"] = elapsed.elapsed();
        record["state"] = state;
        stages.replace(stages.size()-1, record);
        save();
    };
    try {
        check(QDir::isAbsolutePath(exe) && sha256(exe) == entry["sha256"].toString(), "Unqualified tool: " + tool);
        auto env = QProcessEnvironment::systemEnvironment();
        QStringList libraryDirs;
        for (const auto &path : entry["runtime_dirs"].toArray()) libraryDirs << path.toString();
        if (!libraryDirs.isEmpty()) env.insert("PATH", libraryDirs.join(QDir::listSeparator()) +
            QDir::listSeparator() + env.value("PATH"));
        env.insert("OPENBLAS_NUM_THREADS", "1");
        if (processExecutor) {
            const auto result = processExecutor(exe, effectiveArgs, dir.absolutePath(), env, log,
                qMax<qint64>(0, limitMs - timer.elapsed()));
            record["exit_code"] = result.exitCode;
            record["process_identity"] = result.identity;
            record["timed_out"] = result.timedOut;
            record["cancelled"] = result.cancelled;
            record["native_logs"] = QJsonArray::fromStringList(dir.entryList({tool + "-*.log"}, QDir::Files, QDir::Time));
            check(!result.cancelled, "Job cancelled");
            check(!result.timedOut, "Stage timeout");
            if(!result.normalExit || result.exitCode!=0)throw std::runtime_error(backendError(stage,log).toStdString());
            close("completed");
            const auto logs = record["native_logs"].toArray();
            return logs.isEmpty() ? log : dir.filePath(logs.first().toString());
        }
        QProcess proc;
        proc.setProcessEnvironment(env);
        proc.setWorkingDirectory(dir.absolutePath());
        proc.setProcessChannelMode(QProcess::MergedChannels);
        proc.setStandardOutputFile(log);
        qInfo().noquote() << stage << log;
        proc.start(exe, effectiveArgs);
        check(proc.waitForStarted(), "Start failed: " + proc.errorString());
        const int remaining = int(qMax<qint64>(0, limitMs - timer.elapsed()));
        if (!proc.waitForFinished(remaining)) {
            record["timed_out"] = proc.error() == QProcess::Timedout;
            proc.kill();
            if (proc.waitForFinished(5000)) record["exit_code"] = proc.exitCode();
            throw std::runtime_error("Stage timeout or process wait failure");
        }
        record["exit_code"] = proc.exitCode();
        // OpenMVS writes its own log even when Windows console output is redirected.
        const auto nativeLogs = dir.entryList({tool + "-*.log"}, QDir::Files, QDir::Time);
        record["native_logs"] = QJsonArray::fromStringList(nativeLogs);
        if(proc.exitStatus()!=QProcess::NormalExit || proc.exitCode()!=0)
            throw std::runtime_error(backendError(stage,log).toStdString());
        close("completed");
        return nativeLogs.isEmpty() ? log : dir.filePath(nativeLogs.first());
    } catch (const std::exception &e) {
        record["error"] = QString::fromUtf8(e.what());
        close("failed");
        throw;
    }
}
