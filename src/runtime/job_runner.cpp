#include "job_runner.h"
#include "reference_job.h"
#include "mesh_import_job.h"
#include "artifact_integrity.h"
#include "asset_job.h"
#include "export_job.h"
#include "lod_job.h"
#include "scan_model_job.h"
#include "photo_mask_job.h"
#include "../qualification/profiles.h"
#include <QImageReader>
#include <QStorageInfo>

namespace {
QStringList strings(const QJsonValue &value) {
    QStringList result;
    for (const auto &item : value.toArray()) result << item.toString();
    return result;
}
void spaceCheck(const QString &path, const QJsonObject &config) {
    QStorageInfo disk(path);
    check(disk.isValid() && disk.isReady(), "Storage is unavailable");
    const auto reserve = qint64(config["minimum_free_bytes"].toDouble(2.0 * 1024 * 1024 * 1024));
    check(disk.bytesAvailable() >= reserve, "Insufficient free space for the configured reserve");
}
void mirrorLogs(const QString &work, const QString &jobDirectory) {
    if (!QFileInfo::exists(work)) return;
    const auto destination = jobDirectory + "/logs";
    QDir().mkpath(destination);
    QDirIterator files(work,{"*.log"},QDir::Files,QDirIterator::Subdirectories);
    while (files.hasNext()) {
        const auto path = files.next();
        rejectReparsePath(path);
        const auto relative = QDir(work).relativeFilePath(path);
        const auto target = QDir(destination).filePath(relative);
        QDir().mkpath(QFileInfo(target).absolutePath());
        if (!QFileInfo::exists(target)) QFile::copy(path,target);
    }
}
void importImages(Database &database, const QString &project, const QJsonObject &job,
    const QJsonObject &config, const std::shared_ptr<ProcessTree> &tree, JobOutcome &outcome) {
    const auto inputs = job["params"].toObject()["paths"].toArray();
    const auto roots = strings(config["read_roots"]);
    QStringList files;QMap<QString,QString> relativeNames;
    for (const auto &input : inputs) {
        const auto path = canonicalAllowed(input.toString(),roots);
        if (QFileInfo(path).isDir()) {
            QDirIterator iterator(path,QDir::Files|QDir::NoSymLinks,QDirIterator::Subdirectories);
            while(iterator.hasNext()){const auto file=iterator.next();if(QStringList{"jpg","jpeg","png"}.contains(QFileInfo(file).suffix().toLower())) {
                const auto canonical=canonicalAllowed(file,roots);files<<canonical;relativeNames[canonical]=QDir(path).relativeFilePath(file);
            }}
        } else {files << path;relativeNames[path]=QFileInfo(path).fileName();}
    }
    check(!files.isEmpty() && files.size() <= 10000,"Import requires 1..10000 JPEG/PNG files");
    QImageReader::setAllocationLimit(256);
    int copied = 0, duplicates = 0;
    for (const auto &source : files) {
        check(!tree->cancelled(),"Job cancelled");
        spaceCheck(project,config);
        const auto extension = QFileInfo(source).suffix().toLower();
        check(QStringList{"jpg","jpeg","png"}.contains(extension),"Only JPEG/PNG import is supported");
        check(QFileInfo(source).size() <= 512 * 1024 * 1024,"Image file exceeds 512 MiB");
        const auto pending = project + "/jobs/" + job["job_id"].toString() + "/import-" + uuid() + "." + extension;
        check(QFile::copy(canonicalAllowed(source,roots),pending),"Cannot stage photo");
        const auto hash = sha256(pending);
        QSize size;
        {
            QImageReader reader(pending);
            check(reader.canRead(),"Photo decoding failed: " + QFileInfo(source).fileName());
            const auto decoded=reader.read();
            check(!decoded.isNull(),"Photo decoding failed: " + QFileInfo(source).fileName());
            size=decoded.size();
        }
        const auto managed = "photos/" + hash + "." + extension;
        const auto destination = project + "/" + managed;
        auto existing = query(database.db,"SELECT data FROM photos WHERE hash=?",{hash});
        QJsonObject photo;
        if (existing.next()) {
            photo = objectText(existing.value(0).toString());
            check(sha256(canonicalAllowed(project + "/" + photo["file"].toString(),{project})) == hash,
                "Existing managed photo was changed");
            ++duplicates;
        } else {
            if (QFileInfo::exists(destination)) check(sha256(destination) == hash,"Managed photo collision");
            else check(QFile::rename(pending,destination),"Cannot publish imported photo");
            photo = {{"hash",hash},{"file",managed},{"width",size.width()},{"height",size.height()},
                {"bytes",QFileInfo(destination).size()},{"sources",QJsonArray{}}};
            QImageReader thumbnail(destination);thumbnail.setAutoTransform(true);thumbnail.setScaledSize(thumbnail.size().scaled(192,192,Qt::KeepAspectRatio));
            const auto preview=thumbnail.read();check(!preview.isNull(),"Photo thumbnail decoding failed");
            check(QDir().mkpath(project+"/photos/thumbnails"),"Photo thumbnail directory failed");
            const auto thumb=project+"/photos/thumbnails/"+hash+".png";
            check(preview.save(thumb,"PNG"),"Photo thumbnail write failed");photo["thumbnail_path"]=thumb;
            ++copied;
        }
        auto sources = photo["sources"].toArray();
        const QJsonObject origin{{"path",source},{"name",QFileInfo(source).fileName()},{"relative_name",relativeNames[source]}};
        if (!sources.contains(origin)) sources.append(origin);
        photo["sources"] = sources;
        query(database.db,"INSERT INTO photos(hash,data) VALUES(?,?) ON CONFLICT(hash) DO UPDATE SET data=excluded.data",
            {hash,jsonText(photo)});
        event(database.db,"import.progress",job["job_id"].toString(),{{"processed",copied+duplicates},
            {"total",files.size()},{"copied",copied},{"duplicates",duplicates}});
    }
    outcome.result = {{"imported",copied},{"duplicates",duplicates},{"processed",files.size()}};
}
QJsonObject findCheckpoint(const QString &project, const QJsonObject &job, const QString &phase,
    const QString &key, QString &directory, QSqlDatabase db) {
    auto parent = job["resume_from"].toString();
    if (parent.isEmpty()) return {};
    QSet<QString> visited;
    while (!parent.isEmpty() && !visited.contains(parent) && visited.size() < 100) {
    visited.insert(parent);
    const auto root = project + "/jobs/" + parent + "/checkpoints";
    const auto entries = QDir(root).entryInfoList({phase+"-*"},QDir::Dirs|QDir::NoDotAndDotDot,QDir::Name|QDir::Reversed);
    for (const auto &entry : entries) {
        try {
            const auto candidate = canonicalAllowed(entry.absoluteFilePath(),{project});
            const auto snapshot = readJson(candidate + "/snapshot.json");
            check(snapshot["schema_version"].toInt() == 1 && snapshot["key"] == key,"Checkpoint inputs/profile changed");
            verifyTree(candidate + "/data",snapshot["files"].toObject());
            directory = candidate;
            return snapshot;
        } catch (const std::exception &e) {
            event(db,"checkpoint.rejected",job["job_id"].toString(),
                {{"checkpoint",entry.fileName()},{"reason",QString::fromUtf8(e.what())}});
        }
    }
    parent = getJob(db,parent)["resume_from"].toString();
    }
    return {};
}
void configureRun(Run &run, const QString &phase, const QString &work, const QString &jobDir,
    const QString &key, const QJsonObject &job, Database &database,
    const std::shared_ptr<ProcessTree> &tree) {
    run.cacheRoot = work;
    run.processExecutor = [tree](const QString &exe,const QStringList &args,const QString &cwd,
        const QProcessEnvironment &env,const QString &log,qint64 timeout) {
        return tree->execute(exe,args,cwd,env,log,timeout);
    };
    auto last = std::make_shared<QString>();
    run.observer = [&,last,phase,jobDir,tree,job](const QJsonObject &report) {
        writeJson(jobDir + "/" + phase + "-report.json",report);
        const auto stages = report["stages"].toArray();
        if (stages.isEmpty()) return;
        const auto stage = stages.last().toObject();
        const auto identity = phase + "/" + stage["stage"].toString() + "/" + stage["state"].toString();
        if (*last != identity) {
            event(database.db,"stage." + stage["state"].toString(),job["job_id"].toString(),
                {{"phase",phase},{"stage",stage["stage"]},{"record",stage}});
            *last = identity;
        }
    };
    run.checkpointWriter = [&,phase,jobDir,key,job,tree](const QString &stage,const QJsonObject &report) {
        const auto folder=writeRunCheckpoint(run.dir.absolutePath(),jobDir,phase,key,job,stage,report,tree);
        event(database.db,"checkpoint.created",job["job_id"].toString(),
            {{"phase",phase},{"stage",stage},{"path",folder}});
    };
}
}
QString writeRunCheckpoint(const QString &sourceDirectory,const QString &jobDirectory,const QString &phase,
    const QString &key,const QJsonObject &job,const QString &stage,const QJsonObject &report,
    const std::shared_ptr<ProcessTree> &tree) {
    check(!tree->cancelled(),"Job cancelled");
    const auto folder=jobDirectory+"/checkpoints/"+phase+"-"+
        QString("%1").arg(report["stages"].toArray().size(),3,10,QChar('0'))+"-"+uuid();
    // Photo-mask validation needs the saved depth values after resume.
    // Preserve the historical exclusion for other profiles and stages.
    const bool retainDepth=phase=="dense"&&job["params"].toObject().contains("photo_mask_inputs");
    auto hashes=treeHashes(sourceDirectory,!retainDepth);hashes.remove("report.json");
    copyTree(sourceDirectory,folder+"/data",hashes);
    check(!tree->cancelled(),"Job cancelled");
    durableWriteJson(folder+"/snapshot.json",{{"schema_version",1},{"phase",phase},{"stage",stage},
        {"key",key},{"source_job_id",job["job_id"]},{"created_utc",nowUtc()},
        {"files",hashes},{"report",report},{"photo_mask_depth_files_retained",retainDepth}});
    return folder;
}
QJsonObject restoreMaskDepthEvidence(const QString &project,const QJsonObject &cached,const QString &folder,
    const QString &shared,const QJsonObject &config,const std::shared_ptr<ProcessTree> &tree) {
    if(cached["report"].toObject()["mask_depth"].toObject()["status"]!="passed")return {};
    const auto files=cached["files"].toObject();const auto auditPath=folder+"/mask-depth-report.json";
    check(files.contains("mask-depth-report.json")&&sha256(auditPath)==files["mask-depth-report.json"],"MASK_DEPTH_CHECKPOINT_AUDIT_MISSING");
    const auto audit=readJson(auditPath);
    check(audit["status"]=="passed"&&audit["mask_warp_report_sha256"]==readJson(shared+"/report.json")["mask_warp"].toObject()["mapping_report_sha256"],"MASK_DEPTH_CHECKPOINT_BINDING_MISMATCH");
    const auto sourceId=cached["source_job_id"].toString();check(!QUuid(sourceId).isNull(),"MASK_DEPTH_CHECKPOINT_SOURCE_INVALID");
    QJsonObject restored;QSet<QString> names;
    for(const auto &value:audit["images"].toArray()) {
        const auto row=value.toObject();const auto name=row["file"].toString(),hash=row["sha256"].toString();
        check(!name.isEmpty()&&QFileInfo(name).fileName()==name&&name.endsWith(".dmap")&&!names.contains(name)&&
            QRegularExpression("^[0-9a-f]{64}$").match(hash).hasMatch(),"MASK_DEPTH_CHECKPOINT_FILE_INVALID");names.insert(name);
        const auto target=folder+"/"+name;
        if(!QFileInfo::exists(target)) {
            // Early3C checkpoints omitted .dmap. Recover only bytes anchored by
            // their already verified depth-audit receipt, from the original job.
            const auto workspace=readJson(canonicalAllowed(project+"/jobs/"+sourceId+"/workspace.json",{project}));
            check(workspace["job_id"]==sourceId,"MASK_DEPTH_CHECKPOINT_SOURCE_INVALID");
            const auto source=canonicalAllowed(workspace["path"].toString()+"/dense/"+name,{config["staging_root"].toString()});
            check(sha256(source)==hash,"MASK_DEPTH_CHECKPOINT_SOURCE_CHANGED");
            check(!tree->cancelled(),"Mask checkpoint recovery cancelled");
            check(QFile::copy(source,target),"MASK_DEPTH_CHECKPOINT_COPY_FAILED");flushFileDurable(target);restored[name]=hash;
        }
        check(sha256(canonicalAllowed(target,{folder}))==hash,"MASK_DEPTH_CHECKPOINT_OUTPUT_CHANGED");
    }
    check(!names.isEmpty()&&names.size()==audit["depth_map_files"].toInt(),"MASK_DEPTH_CHECKPOINT_COUNT_MISMATCH");
    return {{"state","passed"},{"source_job_id",sourceId},{"checked_maps",names.size()},{"restored_from_original_workspace",restored.size()},
        {"anchored_audit_sha256",files["mask-depth-report.json"]},{"files",restored},{"original_checkpoints_modified",false}};
}
namespace {
void reconstruction(Database &database, const QString &project, const QJsonObject &job,
    const QJsonObject &config, const QString &work, const std::shared_ptr<ProcessTree> &tree, JobOutcome &outcome) {
    const auto params = job["params"].toObject();
    const auto profileName = params["profile"].toString();
    const auto profileSpec = job.contains("profile_binding") ? job["profile_binding"].toObject() : config["profiles"].toObject()[profileName].toObject();
    check(!profileSpec.isEmpty(),"Unknown qualified profile");
    const auto profilePath = profileSpec["path"].toString();
    check(sha256(profilePath) == profileSpec["sha256"].toString(),"Profile hash changed");
    const auto profile = readJson(profilePath);
    const auto identity = profileIdentity(profile);
    const auto tools = profile["tools"].toObject();
    for (auto it = tools.begin(); it != tools.end(); ++it) {
        const auto tool = it.value().toObject();
        check(sha256(tool["path"].toString()) == tool["sha256"].toString(),"Qualified backend changed or missing");
    }
    const auto validator = QCoreApplication::applicationDirPath() + "/check_master.py";
    check(sha256(validator) == config["validator_sha256"].toString(),"Validator hash changed");
    QJsonObject photos;
    const auto maskInputs=params["photo_mask_inputs"].toObject();
    if(!maskInputs.isEmpty())for(const auto &v:maskInputs["images"].toArray()) {
        const auto photo=v.toObject();const auto path=canonicalAllowed(project+"/"+photo["file"].toString(),{project});
        check(sha256(path)==photo["sha256"],"PINNED_PHOTO_CHANGED");photos[photo["image_id"].toString()]=photo["file"];
    }
    else if(job.contains("scan_photos")) {
        photos=job["scan_photos"].toObject();
        for(auto it=photos.begin();it!=photos.end();++it)
            check(sha256(canonicalAllowed(project+"/"+it.value().toString(),{project+"/photos"}))==it.key(),"PINNED_PHOTO_CHANGED");
    } else {
    auto all = query(database.db,"SELECT data FROM photos ORDER BY hash");
    while (all.next()) {
        const auto photo = objectText(all.value(0).toString());
        auto managed = canonicalAllowed(project + "/" + photo["file"].toString(),{project});
        check(sha256(managed) == photo["hash"].toString(),"Managed source photo changed");
        photos[photo["hash"].toString()] = photo["file"];
    }
    }
    check((identity["adapter"]=="colmap-3.12.6_openmvs-2.4.0-boost/4")==!maskInputs.isEmpty(),"MASK_PROFILE_INPUT_BINDING_REQUIRED");
    check(photos.size() >= 3,"At least three imported photos are required");
    const auto jobDir = project + "/jobs/" + job["job_id"].toString();
    const auto profileSnapshot = jobDir + "/profile.json";
    check(QFile::copy(profilePath,profileSnapshot),"Cannot snapshot qualified profile");
    flushFileDurable(profileSnapshot);
    check(sha256(profileSnapshot)==profileSpec["sha256"].toString(),"Qualified profile snapshot changed");
    writeJson(jobDir + "/inputs.json",photos);
    QJsonObject signature{{"photos",photos},{"profile_sha256",sha256(profilePath)},
        {"params",params},{"validator_sha256",sha256(validator)},{"pipeline_revision","1B-checkpoints-v1"}};
    if (roiDisabled(profile)) {
        signature["pipeline_revision"]="1B1-roi-checkpoints-v1";
        signature["profile_contract"]=identity;
    }
    if(!maskInputs.isEmpty()) {
        auto computational=params;computational.remove("photo_mask_inputs");computational["mask_dependency_sha256"]=maskInputs["dependency_sha256"];
        signature["params"]=computational;signature["pipeline_revision"]="3C-photo-masks-v1";
        durableWriteJson(jobDir+"/photo-mask-inputs.json",maskInputs);
    }
    const auto key = jsonHash(signature);
    writeJson(jobDir + "/provenance.json",signature);
    QJsonObject fixtureNames;
    if (params["fixture"] == "buddha") {
        for (const auto &entry : readJson(QCoreApplication::applicationDirPath()+"/fixture-buddha.json")["images"].toArray()) {
            const auto photo = entry.toObject();
            fixtureNames[photo["sha256"].toString()] = photo["name"];
        }
        check(photos.size() == 67,"Buddha fixture requires exactly its 67 source photographs");
    }
    const auto input = work + "/input";
    QDir().mkpath(input);
    for (auto it = photos.begin(); it != photos.end(); ++it) {
        const auto source = project + "/" + it.value().toString();
        auto name = QFileInfo(source).fileName();
        if (!fixtureNames.isEmpty()) {
            check(fixtureNames.contains(it.key()),"Buddha fixture photo identity mismatch");
            name = fixtureNames[it.key()].toString();
        }
        check(QFile::copy(source,input + "/" + name),"Cannot stage input photo");
        check(sha256(input+"/"+name)==it.key(),"PINNED_PHOTO_CHANGED_DURING_STAGE");
    }
    QJsonObject phaseReports;
    const auto maskContext=maskInputs.isEmpty()?QJsonObject{}:stagePhotoMaskInputs(project,maskInputs,work+"/input-masks");
    for (const QString phase : {"prepare","dense"}) {
        check(!tree->cancelled(),"Job cancelled");
        spaceCheck(project,config);
        spaceCheck(work,config);
        const auto folder = work + "/" + phase;
        QString cachedDirectory;
        const auto phaseKey = phase == "dense" ? jsonHash(QJsonObject{{"base",key},
            {"shared_fingerprint",readJson(work + "/prepare/report.json")["input_fingerprint"]}}) : key;
        const auto cached = findCheckpoint(project,job,phase,phaseKey,cachedDirectory,database.db);
        if (!cached.isEmpty()) {
            copyTree(cachedDirectory + "/data",folder,cached["files"].toObject());
            event(database.db,"checkpoint.restored",job["job_id"].toString(),
                {{"phase",phase},{"stage",cached["stage"]},{"source_job_id",cached["source_job_id"]}});
        } else check(QDir().mkpath(folder),"Cannot create phase directory");
        Run run(folder,profileSnapshot,phase);
        configureRun(run,phase,work,jobDir,phaseKey,job,database,tree);
        if (!cached.isEmpty()) run.restore(cached["report"].toObject());
        try {
            if(!maskInputs.isEmpty()&&phase=="dense"&&!cached.isEmpty()) {
                const auto recovery=restoreMaskDepthEvidence(project,cached,folder,work+"/prepare",config,tree);
                if(!recovery.isEmpty()){durableWriteJson(jobDir+"/mask-depth-recovery.json",recovery);auto summary=recovery;summary.remove("files");
                    run.report["mask_depth_checkpoint_recovery"]=summary;event(database.db,"checkpoint.mask_depth_verified",job["job_id"].toString(),summary);}
            }
            if (phase == "prepare") prepare(run,QDir(input),params["fixture"] == "buddha",maskContext);
            else reconstruct(run,QDir(work + "/prepare"),identity["device"].toString());
            run.finish("completed");
            phaseReports[phase] = readJson(folder + "/report.json");
        } catch (const std::exception &e) {
            run.finish(tree->cancelled() ? "cancelled" : "failed",QString::fromUtf8(e.what()));
            throw;
        }
    }
    check(!tree->cancelled() && tree->empty(),"Publication requires stopped processes and no cancellation");
    const auto dense = phaseReports["dense"].toObject();
    auto publicParameters=params;
    if(!maskInputs.isEmpty()){auto summary=maskInputs;summary.remove("images");summary["pinned_inputs_sha256"]=sha256(jobDir+"/photo-mask-inputs.json");publicParameters["photo_mask_inputs"]=summary;}
    QJsonObject manifest{{"schema_version",1},{"kind","master"},
        {"job_id",job["job_id"]},{"created_utc",nowUtc()},{"units","unknown"},
        {"coordinate_system","COLMAP world"},{"files",dense["artifact_sha256"]},
        {"validation",dense["validation"]},{"reports",phaseReports},
        {"profile_sha256",sha256(profileSnapshot)},{"input_sha256",jsonHash(photos)},
        {"profile",profile},{"parameters",publicParameters},{"roi_policy",identity["roi_policy"]},
        {"profile_detail",job.contains("profile_detail") ? job["profile_detail"] : QJsonValue(identity)},
        {"effective_roi_parameters",effectiveRoiParameters(profile)}};
    if(job.contains("scan_master_key"))manifest["scan_master_key"]=job["scan_master_key"];
    publishMaster(database,project,job,work+"/dense/master",manifest,{{"effective_device",dense["effective_device"]}},tree,outcome);
}
}
void publishMaster(Database &database, const QString &project, const QJsonObject &job, const QString &source,
    QJsonObject manifest, QJsonObject result, const std::shared_ptr<ProcessTree> &tree, JobOutcome &outcome) {
    check(!tree->cancelled() && tree->empty(),"Publication requires stopped processes and no cancellation");
    const auto artifactId = uuid();
    const auto pending = project + "/artifacts/.pending-" + artifactId;
    const auto final = project + "/artifacts/" + artifactId;
    const auto copyReceipt=copyTree(source,pending,manifest["files"].toObject());
    manifest["artifact_id"]=artifactId;
    result["artifact_id"]=artifactId;
    durableWriteJson(pending + "/manifest.json",manifest);
    verifyTree(pending,manifest["files"].toObject());
    const auto manifestHash = sha256(pending + "/manifest.json");
    QJsonObject publication{{"artifact_id",artifactId},{"job_id",job["job_id"]},
        {"pending",pending},{"directory",final},{"manifest_sha256",manifestHash},
        {"inventory",QJsonObject{{"files",manifest["files"]},{"file_sizes",copyReceipt["file_sizes"]}}}};
    if(manifest.contains("method")) {
        publication["method"]=manifest["method"];
        publication["quality_status"]=result["quality_status"];
        publication["actual_triangles"]=result["actual_triangles"];
        if(result.contains("mesh_profile"))publication["mesh_profile"]=result["mesh_profile"];
    }
    if(manifest.contains("scan_master_key"))publication["scan_master_key"]=manifest["scan_master_key"];
    if(manifest["method"]=="external_mesh")publication["source_name"]=manifest["imported_mesh"].toObject()["name"];
    publication["kind"]="master";
    query(database.db,"INSERT INTO artifacts VALUES(?,?,?)",{artifactId,"publishing",jsonText(publication)});
    check(!tree->cancelled(),"Job cancelled");
    renameDirectorySameVolume(pending,final);
    query(database.db,"BEGIN IMMEDIATE");
    try {
        auto updated = getJob(database.db,job["job_id"].toString());
        check(!tree->cancelled() && updated["state"] != "cancel_requested","Job cancelled");
        query(database.db,"UPDATE artifacts SET state='ready' WHERE id=?",{artifactId});
        updated["state"] = "succeeded";
        updated["artifact_id"] = artifactId;
        updated["updated_utc"] = nowUtc();
        updated["result"] = result;
        storeJob(database.db,updated);
        event(database.db,"artifact.created",job["job_id"].toString(),{{"artifact_id",artifactId}});
        event(database.db,"job.succeeded",job["job_id"].toString(),updated["result"].toObject());
        check(database.db.commit(),"Cannot commit artifact publication");
    } catch (...) {
        database.db.rollback();
        if(tree->cancelled()) query(database.db,"UPDATE artifacts SET state='abandoned' WHERE id=?",{artifactId});
        throw;
    }
    outcome.result = result;
}
JobOutcome performJob(const QString &project, const QJsonObject &job, const QJsonObject &config,
    const std::shared_ptr<ProcessTree> &tree) {
    JobOutcome outcome{"failed",{},{}};
    const auto id = job["job_id"].toString();
    const auto jobDir = project + "/jobs/" + id;
    const auto work = config["staging_root"].toString() + "/" + id;
    try {
        Database database(project + "/obliqforge.sqlite");
        rejectReparsePath(jobDir);
        rejectReparsePath(work);
        check(QDir().mkpath(jobDir),"Cannot create job directory");
        writeJson(jobDir + "/job.json",job);
        spaceCheck(project,config);
        if(job["type"]=="verify_artifact") {
            QElapsedTimer progressTimer;progressTimer.start();
            const auto integrity=verifyRegisteredIntegrity(project,job["params"].toObject()["artifact_id"].toString(),"explicit_worker_check",
                [&](qsizetype done,qsizetype total,const QString &file){
                    check(!tree->cancelled(),"Integrity verification cancelled");
                    if(done==total||done==0||progressTimer.elapsed()>=100) {
                        auto current=getJob(database.db,id);
                        current["progress"]=QJsonObject{{"stage","verify_artifact"},{"checked_files",double(done)},
                            {"total_files",double(total)},{"current_file",file},{"percent",total?100.*done/total:0.}};
                        storeJob(database.db,current);progressTimer.restart();
                    }
                });
            durableWriteJson(jobDir+"/integrity-report.json",integrity);
            outcome.result={{"artifact_id",integrity["artifact_id"]},{"integrity",integrity}};
        } else if (job["type"] == "import") importImages(database,project,job,config,tree,outcome);
        else {
            check(!QFileInfo::exists(work),"Job work directory already exists");
            check(QDir().mkpath(work),"Cannot create native staging");
            writeJson(jobDir + "/workspace.json",{{"path",work},{"job_id",id},{"project_path",project}});
            if(job["type"]=="build_reference_model")buildReferenceModel(project,job,work,tree,outcome);
            else if(job["type"]=="import_mesh")performMeshImport(project,job,work,tree,outcome);
            else if(job["type"]=="build_scan_model"||job["type"]=="optimize_game_asset")performModelJob(project,job,config,tree,outcome);
            else if(job["type"]=="lod_generate")performLodJob(project,job,config,work,tree,outcome);
            else if(isFbxExport(job["type"].toString(),job["params"].toObject()["parameters"].toObject()))performFbxJob(project,job,config,work,tree,outcome);
            else if(isPhotoMaskOperation(job["type"].toString()))performPhotoMaskJob(project,job,config,work,tree,outcome);
            else if(isAssetOperation(job["type"].toString())||job["type"]=="lod_optimize")performAssetJob(project,job,config,work,tree,outcome);
            else reconstruction(database,project,job,config,work,tree,outcome);
        }
        check(!tree->cancelled(),"Job cancelled");
        outcome.state = "succeeded";
    } catch (const std::exception &e) {
        outcome.error = QString::fromUtf8(e.what());
        if (const auto failure=dynamic_cast<const PipelineFailure *>(&e))
            outcome.result["failure"]=QJsonObject{{"code",failure->code},{"message",outcome.error}};
        bool committed=false;
        try {
            Database state(project+"/obliqforge.sqlite");
            const auto persisted=getJob(state.db,id);
            if(persisted["state"]=="succeeded"&&!persisted["artifact_id"].toString().isEmpty()) {
                const auto reportingError=outcome.error;
                outcome.state="succeeded";outcome.result=persisted["result"].toObject();outcome.error.clear();committed=true;
                event(state.db,"publication.reporting_failed",id,{{"error",reportingError},
                    {"artifact_id",persisted["artifact_id"]},{"historical_success_preserved",true}});
            }
        }catch(...){} // A separate database failure is retained by the original error/recovery path.
        if(!committed)try {
            tree->stopAndWait();
            outcome.state = tree->cancelled() ? "cancelled" : "failed";
        } catch (const std::exception &stopError) {
            outcome.state = "interrupted";
            outcome.error += "; " + QString::fromUtf8(stopError.what());
        }
    }
    try { mirrorLogs(work,jobDir); } catch (...) {}
    return outcome;
}
void recoverProject(const QString &project, QSqlDatabase db, const QJsonObject &config) {
    auto jobs = query(db,"SELECT data FROM jobs WHERE state IN ('running','cancel_requested')");
    QList<QJsonObject> interrupted;
    while (jobs.next()) interrupted << objectText(jobs.value(0).toString());
    for (auto job : interrupted) {
        const auto id = job["job_id"].toString();
        if (job["state"] == "cancel_requested") job["cancel_requested_before_crash"] = true;
        job["state"] = "interrupted";
        job["updated_utc"] = nowUtc();
        job["error"] = "Worker stopped before terminal commit. Owned processes were bound to kill-on-close Job Objects.";
        storeJob(db,job);
        event(db,"job.interrupted",id);
        try { mirrorLogs(config["staging_root"].toString()+"/"+id,project+"/jobs/"+id); } catch (...) {}
    }
    auto publications = query(db,"SELECT id,state,data FROM artifacts");
    QList<QPair<QString,QJsonObject>> pending;
    struct Publication {QString id,state;QJsonObject receipt;};
    QList<Publication> rows;
    while(publications.next())rows.append({publications.value(0).toString(),publications.value(1).toString(),objectText(publications.value(2).toString())});
    publications.finish();
    for(const auto &row:rows) {
        const auto integrity=verifyRegisteredIntegrity(project,row.id,"project_recovery");
        if(integrity["state"]=="passed"&&row.state=="publishing")pending.append({row.id,row.receipt});
        else if(integrity["state"]!="passed"&&row.state=="publishing") {
            query(db,"UPDATE artifacts SET state='invalid' WHERE id=?",{row.id});
            event(db,"publication.incomplete",row.receipt["job_id"].toString(),
                {{"artifact_id",row.id},{"action","preserved; retry from verified dependency"}});
        }
        // Later corruption is a new integrity observation, never a rewrite of
        // the historical successful job/publication or geometric quality.
    }
    for (const auto &pair : pending) {
        auto job = getJob(db,pair.second["job_id"].toString());
        if (job["state"] == "cancelled" || job["state"] == "cancel_requested" || job["cancel_requested_before_crash"].toBool()) {
            query(db,"UPDATE artifacts SET state='abandoned' WHERE id=?",{pair.first});
            continue;
        }
        check(db.transaction(),"Cannot begin publication recovery");
        query(db,"UPDATE artifacts SET state='ready' WHERE id=?",{pair.first});
        job["state"] = "succeeded";
        job["artifact_id"] = pair.first;
        job["updated_utc"] = nowUtc();
        job["result"] = QJsonObject{{"artifact_id",pair.first},{"recovered_publication",true}};
        storeJob(db,job);
        event(db,"publication.recovered",job["job_id"].toString(),{{"artifact_id",pair.first}});
        check(db.commit(),"Cannot commit publication recovery");
        verifyRegisteredIntegrity(project,pair.first,"recovered_ready_publication");
    }
    for (const auto &entry : QDir(project+"/artifacts").entryInfoList({".pending-*"},QDir::Dirs|QDir::Hidden|QDir::NoDotAndDotDot)) {
        event(db,"publication.incomplete",{},{{"directory",entry.absoluteFilePath()},{"action","preserved"}});
    }
}

