#define NOMINMAX
#include "worker.h"
#include "reference_job.h"
#include "mesh_import_job.h"
#include "scan_model_job.h"
#include "asset_job.h"
#include "blender_location.h"
#include "artifact_integrity.h"
#include "lod_job.h"
#include "photo_mask_job.h"
#include "export_job.h"
#include "../qualification/profiles.h"
#include <QWebSocketCorsAuthenticator>
#include <QNetworkRequest>
#include <QImage>
#include <QBuffer>
#include <QStorageInfo>
#ifdef Q_OS_WIN
#include <windows.h>
#else
#include <QLibrary>
#include <QStandardPaths>
#endif
#include <QPointer>
#include <algorithm>
#include <cmath>

namespace {
struct RpcError : std::runtime_error {
    int code;
    RpcError(int value,const QString &message) : std::runtime_error(message.toStdString()),code(value) {}
};
void require(bool ok,const QString &message,int code=-32602) { if (!ok) throw RpcError(code,message); }
QStringList stringList(const QJsonValue &value) {
    QStringList result; for (const auto &item : value.toArray()) result << item.toString(); return result;
}
QString requiredString(const QJsonObject &params,const QString &name,int maximum=4096) {
    require(params[name].isString() && !params[name].toString().isEmpty() && params[name].toString().size() <= maximum,
        "Expected nonempty string: " + name);
    return params[name].toString();
}
void only(const QJsonObject &params,QStringList keys) {
    keys << "api_version";
    for (auto it=params.begin();it!=params.end();++it) require(keys.contains(it.key()),"Unknown parameter: "+it.key());
}
QJsonObject answer(QJsonObject value) { value["api_version"]=1; return value; }
bool secureEqual(const QByteArray &a,const QByteArray &b) {
    if (a.size()!=b.size()) return false;
    unsigned difference=0;
    for(qsizetype i=0;i<a.size();++i) difference|=static_cast<unsigned char>(a[i]^b[i]);
    return difference==0;
}
QJsonObject meshOptions(const QJsonObject &params) {
    const auto profile=params.contains("mesh_profile") ? requiredString(params,"mesh_profile",16) : QStringLiteral("balanced");
    require(profile=="quality" || profile=="balanced" || profile=="game","Choose quality, balanced or game for mesh_profile");
    QJsonObject options{{"mesh_profile",profile}};
    if(params.contains("triangle_limit")) {
        const int limit=params.value("triangle_limit").toInt(-1);
        require(limit>=500 && limit<=1000000,"triangle_limit must be an integer from 500 to 1000000");
        options["triangle_limit"]=limit;
    }
    if(params.contains("texture_size")) {
        const int size=params.value("texture_size").toInt(-1);
        require(size==1024 || size==2048 || size==4096,"texture_size must be 1024, 2048 or 4096");
        options["texture_size"]=size;
    }
    return options;
}
QStringList methods() {
    return QStringList{"get_capabilities","doctor","create_project","open_project","list_projects","import_photos",
        "plan_pipeline","reconstruct","build_scan_model","build_reference_model","import_mesh","optimize_game_asset","list_jobs","job_status","job_events","job_logs","cancel_job",
        "retry_job","list_artifacts","artifact_info","get_preview","verify_artifact","lod_generate","list_export_profiles","plan_export",
        "list_photos","list_mask_sets","mask_set_info","plan_mask_import","import_mask_set","edit_mask_set","export_mask_set"}+assetOperations();
}
QJsonObject publicJob(QJsonObject job) {
    auto p=job["params"].toObject();
    if(isPhotoMaskOperation(job["type"].toString())) {
        if(p.contains("images")){p["image_count"]=p["images"].toArray().size();p.remove("images");}
        if(p.contains("edits")){p["edit_count"]=p["edits"].toArray().size();p.remove("edits");}
    }
    if(p.contains("photo_mask_inputs")){auto pin=p["photo_mask_inputs"].toObject();pin.remove("images");p["photo_mask_inputs"]=pin;}
    if(job.contains("scan_photos")) {
        job["photo_count"]=job["scan_photos"].toObject().size();
        job.remove("scan_photos");
    }
    job["params"]=p;return job;
}
}
Worker::Worker(QString configPath,QObject *parent)
    : QObject(parent),server("ObliqForge",QWebSocketServer::NonSecureMode,this) {
    baseConfigPath=QFileInfo(configPath).absoluteFilePath();
    baseConfig=readJson(baseConfigPath);
    const auto &config=baseConfig;
    check(config["schema_version"].toInt()==1,"Unsupported local configuration");
    runtime=QFileInfo(config["runtime_dir"].toString()).absoluteFilePath();
    check(QDir().mkpath(runtime),"Cannot create runtime directory");
    rejectReparsePath(runtime);
    protectUserFile(runtime,true);
#ifdef Q_OS_WIN
    const auto mutexName="Local\\ObliqForge.Worker."+currentUserSid();
    userMutex=CreateMutexW(nullptr,TRUE,reinterpret_cast<LPCWSTR>(mutexName.utf16()));
    check(userMutex && GetLastError()!=ERROR_ALREADY_EXISTS,"A worker already owns this user's runtime");
#else
    const auto userRunDirectory = QStandardPaths::writableLocation(QStandardPaths::RuntimeLocation);
    check(!userRunDirectory.isEmpty() && QFileInfo(userRunDirectory).isDir(), "Private user runtime directory is unavailable");
    rejectReparsePath(userRunDirectory);
    const auto userLockPath = userRunDirectory + "/obliqforge-worker.lock";
    rejectReparsePath(userLockPath);
    userLock = std::make_unique<QLockFile>(userLockPath);
    userLock->setStaleLockTime(0);
    check(userLock->tryLock(), "A worker already owns this user's runtime");
#endif
    runtimeLock=std::make_unique<QLockFile>(runtime+"/worker.lock");
    runtimeLock->setStaleLockTime(0);
    check(runtimeLock->tryLock(),"Runtime is locked by another worker");
    readRoots=stringList(config["read_roots"]);
    writeRoots=stringList(config["write_roots"]);
    check(!readRoots.isEmpty()&&!writeRoots.isEmpty(),"Read and write roots are required");
    for(const auto &root:readRoots+writeRoots) check(QFileInfo(root).isDir(),"Configured root is missing");
    auto staging=config["staging_root"].toString();
    check(QDir::isAbsolutePath(staging), "Native staging root must be absolute");
    const bool hasNativeProfiles = !config["profiles"].toObject().isEmpty() || !config["processing"].toObject().isEmpty()
        || !config["export_processing"].toObject().isEmpty();
    check(!hasNativeProfiles || staging.toLatin1()==staging.toUtf8(), "Native staging root must have an ASCII path");
    check(QDir().mkpath(staging),"Cannot create native staging root");
    rejectReparsePath(staging);
    Database registry(runtime+"/registry.sqlite");
    query(registry.db,"CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,path TEXT UNIQUE NOT NULL)");
    query(registry.db,"CREATE TABLE IF NOT EXISTS requests(key TEXT PRIMARY KEY,signature TEXT NOT NULL,result TEXT NOT NULL)");
    auto registered=query(registry.db,"SELECT path FROM projects");
    QStringList paths; while(registered.next()) paths<<registered.value(0).toString();
    for(const auto &path:paths) {
        try { openProject(path); }
        catch(const std::exception &e) { qWarning().noquote()<<"Project recovery failed:"<<path<<e.what(); }
    }
    QByteArray random(32,0);
    for(int i=0;i<32;i+=4) {
        auto value=QRandomGenerator::system()->generate();
        memcpy(random.data()+i,&value,4);
    }
    token=QString::fromLatin1(random.toHex());
    QSaveFile file(runtime+"/token");
    const bool tokenSaved=file.open(QIODevice::WriteOnly)&&file.write(token.toUtf8())==64&&file.commit();
    check(tokenSaved,"Cannot persist local token: "+file.errorString());
    protectUserFile(runtime+"/token",false);
    server.setMaxPendingConnections(16);
    server.setHandshakeTimeout(3000);
    connect(&server,&QWebSocketServer::originAuthenticationRequired,this,[](QWebSocketCorsAuthenticator *auth) {
        auth->setAllowed(auth->origin().isEmpty());
    });
    connect(&server,&QWebSocketServer::newConnection,this,&Worker::connection);
    auto timer=new QTimer(this);
    timer->setInterval(250);
    connect(timer,&QTimer::timeout,this,&Worker::tick);
    timer->start();
}
Worker::~Worker() {
    if(activeTree) activeTree->requestCancel();
    if(activeWatcher) activeWatcher->waitForFinished();
#ifdef Q_OS_WIN
    if(userMutex) { ReleaseMutex(userMutex); CloseHandle(userMutex); }
#endif
}
void Worker::listen() {
    check(server.listen(QHostAddress::LocalHost,0),"Cannot listen on loopback");
    writeJson(runtime+"/discovery.json",{{"api_version",1},
        {"url","ws://127.0.0.1:"+QString::number(server.serverPort())+"/rpc"},
        {"token_file",runtime+"/token"},{"pid",QCoreApplication::applicationPid()},
        {"started_utc",nowUtc()}});
    protectUserFile(runtime+"/discovery.json",false);
    qInfo().noquote()<<"ObliqForge worker ready; discovery:"<<runtime+"/discovery.json";
}
void Worker::connection() {
    auto socket=server.nextPendingConnection();
    if(!socket) return;
    if(findChildren<QWebSocket *>(QString(),Qt::FindDirectChildrenOnly).size()>=16 ||
        !secureEqual(socket->request().rawHeader("Authorization"),("Bearer "+token).toUtf8()) ||
        socket->requestUrl().path()!="/rpc" || !socket->requestUrl().query().isEmpty() ||
        !socket->origin().isEmpty()) {
        socket->close(QWebSocketProtocol::CloseCodePolicyViolated,"Unauthorized");
        connect(socket,&QWebSocket::disconnected,socket,&QObject::deleteLater);
        return;
    }
    socket->setParent(this);
    socket->setMaxAllowedIncomingFrameSize(65536);
    socket->setMaxAllowedIncomingMessageSize(65536);
    socket->setReadBufferSize(131072);
    socket->setProperty("rate_start",QDateTime::currentMSecsSinceEpoch());
    socket->setProperty("rate_count",0);
    connect(socket,&QWebSocket::binaryMessageReceived,this,[socket]{
        socket->close(QWebSocketProtocol::CloseCodeDatatypeNotSupported,"JSON text only");
    });
    connect(socket,&QWebSocket::textMessageReceived,this,[this,socket](const QString &message){request(socket,message);});
    connect(socket,&QWebSocket::disconnected,socket,&QObject::deleteLater);
}
void Worker::request(QWebSocket *socket,const QString &text) {
    auto send=[socket](const QJsonObject &response) {
        if(socket->bytesToWrite()>1024*1024) socket->close(QWebSocketProtocol::CloseCodeGoingAway,"Slow client");
        else socket->sendTextMessage(jsonText(response));
    };
    auto error=[&](const QJsonValue &id,int code,const QString &message) {
        send({{"jsonrpc","2.0"},{"id",id},{"error",QJsonObject{{"code",code},{"message",message},
            {"data",QJsonObject{{"recoverable",code==-32029}}}}}});
    };
    const auto now=QDateTime::currentMSecsSinceEpoch();
    if(now-socket->property("rate_start").toLongLong()>10000) {
        socket->setProperty("rate_start",now); socket->setProperty("rate_count",0);
    }
    const auto count=socket->property("rate_count").toInt()+1;
    socket->setProperty("rate_count",count);
    QJsonParseError parse;
    auto document=QJsonDocument::fromJson(text.toUtf8(),&parse);
    if(parse.error!=QJsonParseError::NoError) { error(QJsonValue::Null,-32700,"Invalid JSON");return; }
    if(!document.isObject()) {error(QJsonValue::Null,-32600,"Expected one JSON-RPC request");return;}
    const auto request=document.object();
    const auto id=request.value("id");
    if(!request.contains("id")) return;
    if(isPhotoMaskOperation(request["method"].toString())||request["params"].toObject().contains("mask_set")||request["params"].toObject().contains("mask_mode")) {
        try {validatePhotoMaskRequestJson(text.toUtf8());}
        catch(const std::exception &e){error(id,-32602,QString::fromUtf8(e.what()));return;}
    }
    if(request["jsonrpc"]!="2.0"||!request["method"].isString()||!request["params"].isObject()||
        !(id.isString()||id.isDouble())) {error(id,-32600,"Invalid JSON-RPC envelope");return;}
    if(count>60||inFlight.load()>=16) {error(id,-32029,"Request rate or concurrency limit reached");return;}
    ++inFlight;
    auto watcher=new QFutureWatcher<QJsonObject>(this);
    QPointer<QWebSocket> client(socket);
    connect(watcher,&QFutureWatcher<QJsonObject>::finished,this,[this,watcher,client,id] {
        --inFlight;
        const auto response=watcher->result();
        if(client&&client->state()==QAbstractSocket::ConnectedState) {
            if(client->bytesToWrite()>1024*1024) client->close(QWebSocketProtocol::CloseCodeGoingAway,"Slow client");
            else client->sendTextMessage(jsonText(response));
        }
        watcher->deleteLater();
    });
    watcher->setFuture(QtConcurrent::run([this,request,id] {
        try {
            const auto params=request["params"].toObject();
            require(params["api_version"]==QJsonValue(1),"Unsupported API version",-32001);
            auto result=dispatch(request["method"].toString(),params);
            return QJsonObject{{"jsonrpc","2.0"},{"id",id},{"result",answer(result)}};
        } catch(const RpcError &e) {
            return QJsonObject{{"jsonrpc","2.0"},{"id",id},{"error",QJsonObject{{"code",e.code},
                {"message",QString::fromUtf8(e.what())},{"data",QJsonObject{{"recoverable",false}}}}}};
        } catch(const std::exception &e) {
            return QJsonObject{{"jsonrpc","2.0"},{"id",id},{"error",QJsonObject{{"code",-32020},
                {"message",QString::fromUtf8(e.what())},{"data",QJsonObject{{"recoverable",false}}}}}};
        }
    }));
}
QString Worker::projectPath(const QString &id) {
    QMutexLocker lock(&mutex);
    require(projects.contains(id),"Project is not open",-32004);
    const auto path=canonicalAllowed(projects[id],writeRoots);
    require(readJson(canonicalAllowed(path+"/project.json",{path}))["project_id"]==id,"Project identity changed",-32020);
    return path;
}
QJsonObject Worker::openProject(const QString &requested,bool recover) {
    QMutexLocker guard(&mutex);
    const auto path=canonicalAllowed(requested,writeRoots);
    const auto manifest=readJson(canonicalAllowed(path+"/project.json",{path}));
    require(manifest["schema_version"].toInt()==1,"Unsupported project manifest",-32001);
    const auto id=requiredString(manifest,"project_id",64);
    if(!projects.contains(id)) {
        auto lock=std::make_shared<QLockFile>(path+"/.writer.lock");
        lock->setStaleLockTime(0);
        require(lock->tryLock(),"Project has another writer",-32010);
        Database database(path+"/obliqforge.sqlite");
        initializeProject(database.db,id);
        if(recover) recoverProject(path,database.db,baseConfig);
        Database registry(runtime+"/registry.sqlite");
        query(registry.db,"INSERT INTO projects VALUES(?,?) ON CONFLICT(id) DO UPDATE SET path=excluded.path",{id,path});
        projectLocks.insert(id,lock);
        projects.insert(id,path);
    } else require(QFileInfo(projects[id]) == QFileInfo(path), "Project UUID is already open at a different path", -32010);
    return {{"project_id",id},{"path",path},{"name",manifest["name"]},{"units","unknown"},{"schema_version",1}};
}
QJsonObject Worker::enqueue(const QJsonObject &config,const QString &project,const QString &type,const QJsonObject &params,
    const QString &key,const QString &resumeFrom,const QString &profileSource) {
    require(!key.isEmpty()&&key.size()<=128,"idempotency_key must contain 1..128 characters");
    Database database(project+"/obliqforge.sqlite");
    QJsonObject binding,detail;
    if(type=="reconstruct"||type=="build_scan_model") {
        const auto profileKey=params["profile"].toString();
        if(!profileSource.isEmpty()) {
            const auto source=getJob(database.db,profileSource);
            if(source.contains("profile_binding")) {
                binding=source["profile_binding"].toObject();detail=source["profile_detail"].toObject();
            } else {
                const auto snapshot=project+"/jobs/"+profileSource+"/profile.json";
                if(QFileInfo::exists(snapshot)) {
                    canonicalAllowed(snapshot,{project});
                    const auto expected=readJson(project+"/jobs/"+profileSource+"/provenance.json")["profile_sha256"].toString();
                    require(sha256(snapshot)==expected,"Original task profile snapshot changed",-32020);
                    binding={{"path",snapshot},{"sha256",expected}};
                    detail=profileIdentity(readJson(snapshot));detail["key"]=profileKey;
                    detail["qualification_status"]="legacy_known_failure";
                }
            }
        }
        if(binding.isEmpty()) {
            binding=config["profiles"].toObject()[profileKey].toObject();
            detail=profileDetail(config,profileKey);
        }
        require(!binding.isEmpty() && sha256(binding["path"].toString())==binding["sha256"].toString(),"Pinned task profile is unavailable",-32020);
    }
    QJsonObject requestIdentity{{"type",type},{"params",params},{"resume_from",resumeFrom}};
    // The historical no-options request and today's default share an idempotency key.
    if(type=="build_reference_model" && params.value("mesh_profile")=="balanced") {
        auto identityParams=params;
        identityParams.remove("mesh_profile");
        requestIdentity["params"]=identityParams;
    }
    QJsonObject processingBinding;
    QJsonObject snapshotRecovery;
    const bool gameWorkflow=type=="optimize_game_asset"||type=="import_mesh";
    if(isAssetOperation(type)||type=="lod_generate"||type=="build_scan_model"||gameWorkflow) {
        processingBinding=config[isFbxExport(type,params["parameters"].toObject())?"export_processing":"processing"].toObject();
        if(type=="build_scan_model" && profileSource.isEmpty())
            processingBinding=scanProcessingBinding(processingBinding);
        if(gameWorkflow && profileSource.isEmpty()) processingBinding=gameProcessingBinding(config);
        if(!profileSource.isEmpty()) {
            processingBinding=getJob(database.db,profileSource)["processing_binding"].toObject();
            const auto snapshot=project+"/jobs/"+profileSource+"/processing-scripts";
            if(QFileInfo::exists(snapshot)) {
                auto copiedBinding=processingBinding;copiedBinding["scripts_root"]=snapshot;
                try { verifyProcessingBinding(copiedBinding);processingBinding=copiedBinding; }
                catch(const std::exception &error) {
                    // A crash may damage the per-job copy. Only the originally
                    // pinned package with every original digest may replace it.
                    verifyProcessingBinding(processingBinding);
                    snapshotRecovery={{"source_job_id",profileSource},{"rejected_snapshot",snapshot},
                        {"reason",QString::fromUtf8(error.what())},
                        {"verified_original_package",processingBinding["scripts_root"]},
                        {"original_hashes_preserved",true}};
                }
            }
        }
        verifyProcessingBinding(processingBinding);
        const auto options=params["parameters"].toObject();
        const auto device=type=="optimize_game_asset"?params["bake_device"].toString():
            type=="lod_generate"?options["bake"].toObject()["device_policy"].toString():options["device_policy"].toString();
        if(device=="hip_required"||device=="cuda_required")
            require(processingBinding["script_sha256"].toObject().contains("cycles_devices.py"),
                "This pinned processing package predates the CUDA/HIP selector. Use an updated package for new bakes.",-32020);
        if(isFbxExport(type,params["parameters"].toObject()))verifyExportBinding(processingBinding);
        requestIdentity["processing_binding"]=processingBinding;
    }
    if(!profileSource.isEmpty() && profileSource!=resumeFrom) requestIdentity["profile_source"]=profileSource;
    if(detail["roi_policy"]=="disabled") {
        requestIdentity["profile_sha256"]=binding["sha256"];
        requestIdentity["profile_contract"]=profileIdentity(readJson(binding["path"].toString()));
    }
    const auto signature=jsonHash(requestIdentity);
    query(database.db,"BEGIN IMMEDIATE");
    try {
        auto existing=query(database.db,"SELECT signature,result FROM requests WHERE key=?",{key});
        if(existing.next()) {
            require(existing.value(0).toString()==signature,"Idempotency key reused with different parameters",-32009);
            const auto result=objectText(existing.value(1).toString());
            database.db.rollback();
            return result;
        }
        const auto id=uuid();
        auto queuedCount=query(database.db,"SELECT count(*) FROM jobs WHERE state='queued'");
        queuedCount.next();
        require(queuedCount.value(0).toInt()<100,"Project queue limit reached",-32029);
        const auto projectId=readJson(project+"/project.json")["project_id"].toString();
        QJsonObject job{{"job_id",id},{"project_id",projectId},{"type",type},{"kind",type},
            {"state","queued"},{"created_utc",nowUtc()},{"updated_utc",nowUtc()},
            {"params",params},{"resume_from",resumeFrom},{"progress",QJsonObject{{"stage","queued"},{"percent",QJsonValue::Null}}}};
        if(type=="reconstruct"||type=="build_scan_model") {
            job["profile_binding"]=binding;job["profile_detail"]=detail;job["roi_policy"]=detail["roi_policy"];
            if(!profileSource.isEmpty()) job["profile_source"]=profileSource;
        }
        if(isAssetOperation(type)||type=="lod_generate"||type=="build_scan_model"||gameWorkflow)job["processing_binding"]=processingBinding;
        if(type=="import_mesh") {
            job["mesh_snapshot"]=profileSource.isEmpty()?snapshotMesh(params,project+"/jobs/"+id,
                config["minimum_free_bytes"].toInteger()):getJob(database.db,profileSource)["mesh_snapshot"].toObject();
        }
        if(type=="build_scan_model") {
            QJsonObject photos;
            if(!profileSource.isEmpty()) {
                const auto previous=getJob(database.db,profileSource);
                photos=previous["scan_photos"].toObject();
                require(previous["scan_validator_sha256"]==config["validator_sha256"],"Pinned scan validator changed",-32020);
            } else if(params.contains("photo_mask_inputs")) {
                for(const auto &image:params["photo_mask_inputs"].toObject()["images"].toArray()) {
                    const auto entry=image.toObject();
                    photos[entry["sha256"].toString()]=entry["file"];
                }
            } else {
                auto rows=query(database.db,"SELECT hash,data FROM photos ORDER BY hash");
                while(rows.next())photos[rows.value(0).toString()]=objectText(rows.value(1).toString())["file"];
            }
            require(photos.size()>=3,"Import at least three overlapping photos before building a model");
            job["scan_photos"]=photos;
            job["scan_validator_sha256"]=config["validator_sha256"];
        }
        if(type=="build_reference_model") {
            const auto previous=profileSource.isEmpty()?QJsonObject{}:getJob(database.db,profileSource)["reference_binding"].toObject();
            job["reference_binding"]=bindReferenceViews(database,config,project+"/jobs/"+id,previous);
        }
        storeJob(database.db,job);
        QJsonObject result{{"job_id",id},{"project_id",projectId},{"state","queued"}};
        query(database.db,"INSERT INTO requests VALUES(?,?,?)",{key,signature,jsonText(result)});
        ::event(database.db,"job.created",id,{{"type",type}});
        if(!snapshotRecovery.isEmpty())::event(database.db,"processing.snapshot_fallback",id,snapshotRecovery);
        check(database.db.commit(),"Cannot durably register job");
        return result;
    } catch(...) {database.db.rollback();throw;}
}
void Worker::tick() {
    QMutexLocker guard(&mutex);
    if(activeWatcher) return;
    QString selectedPath;
    QJsonObject selected;
    try {
        for(const auto &path:std::as_const(projects)) {
            Database database(path+"/obliqforge.sqlite");
            auto queued=query(database.db,"SELECT data FROM jobs WHERE state='queued' ORDER BY created LIMIT 1");
            if(queued.next()) {
                auto candidate=objectText(queued.value(0).toString());
                if(selected.isEmpty()||candidate["created_utc"].toString()<selected["created_utc"].toString()) {
                    selected=candidate;selectedPath=path;
                }
            }
        }
        if(selected.isEmpty()) return;
        activeTree=std::make_shared<ProcessTree>();
        activeProject=selectedPath;activeJob=selected["job_id"].toString();
        Database database(selectedPath+"/obliqforge.sqlite");
        selected["state"]="running"; selected["started_utc"]=nowUtc();selected["updated_utc"]=nowUtc();
        storeJob(database.db,selected);
        ::event(database.db,"job.running",activeJob);
        activeWatcher=new QFutureWatcher<JobOutcome>(this);
        connect(activeWatcher,&QFutureWatcher<JobOutcome>::finished,this,[this] {
            QMutexLocker guard(&mutex);
            const auto outcome=activeWatcher->result();
            try {
                Database database(activeProject+"/obliqforge.sqlite");
                auto job=getJob(database.db,activeJob);
                if(job["state"]!="succeeded") {
                    job["state"]=outcome.state;job["error"]=outcome.error;job["result"]=outcome.result;
                    if(outcome.result.contains("failure")) job["error_code"]=outcome.result["failure"].toObject()["code"];
                    job["finished_utc"]=nowUtc();job["updated_utc"]=nowUtc();
                    storeJob(database.db,job);
                    ::event(database.db,"job."+outcome.state,activeJob,{{"error",outcome.error}});
                } else if(!job.contains("finished_utc")) {
                    job["finished_utc"]=nowUtc();storeJob(database.db,job);
                }
                if(QFileInfo::exists(activeProject+"/jobs/"+activeJob))
                    writeJson(activeProject+"/jobs/"+activeJob+"/job.json",job);
            } catch(const std::exception &e) {qCritical()<<"Cannot finish job:"<<e.what();}
            activeWatcher->deleteLater();activeWatcher=nullptr;activeTree.reset();
            activeProject.clear();activeJob.clear();
        });
        auto tree=activeTree;
        activeWatcher->setFuture(QtConcurrent::run([selectedPath,selected,tree,config=baseConfig]{
            return performJob(selectedPath,selected,config,tree);
        }));
    } catch(const std::exception &e) {qCritical()<<"Queue error:"<<e.what();}
}
QJsonObject Worker::status(const QString &project,const QString &id) {
    Database database(project+"/obliqforge.sqlite");
    auto job=getJob(database.db,id);
    QJsonArray reports;
    QString stage=job["state"].toString();
    for(const QString phase:{"prepare","dense","processing","integrity","lod","export","scan-model","game-asset"}) {
        const auto path=project+"/jobs/"+id+"/"+phase+"-report.json";
        if(QFileInfo::exists(path)) {
            try {
                const auto report=readJson(canonicalAllowed(path,{project}));
                reports.append(QJsonObject{{"phase",phase},{"report",report}});
                auto stages=report["stages"].toArray();
                if(!stages.isEmpty())stage=phase+"/"+stages.last().toObject()["stage"].toString();
            }catch(const std::exception &error) {
                reports.append(QJsonObject{{"phase",phase},{"integrity","unreadable"},{"path",path},
                    {"error",QString::fromUtf8(error.what())}});
            }
        }
    }
    job["reports"]=reports;
    const auto start=QDateTime::fromString(job["started_utc"].toString(),Qt::ISODateWithMs);
    auto end=QDateTime::fromString(job["finished_utc"].toString(),Qt::ISODateWithMs);
    if(!end.isValid()&&QStringList{"succeeded","failed","cancelled","interrupted"}.contains(job["state"].toString()))
        end=QDateTime::fromString(job["updated_utc"].toString(),Qt::ISODateWithMs);
    if(!end.isValid()) end=QDateTime::currentDateTimeUtc();
    const bool staged=QStringList{"lod_generate","build_scan_model","import_mesh","optimize_game_asset"}.contains(job["type"].toString());
    auto progress=(job["type"]=="verify_artifact"||staged)?job["progress"].toObject():QJsonObject{};
    if(staged&&!progress["stage"].toString().isEmpty())stage=progress["stage"].toString();
    progress["stage"]=stage;progress["elapsed_ms"]=start.isValid()?start.msecsTo(end):0;
    if(!progress.contains("percent"))progress["percent"]=QJsonValue::Null;
    job["progress"]=progress;
    job["stage"]=stage;
    {
        QMutexLocker guard(&mutex);
        if(activeJob==id&&activeProject==project&&activeTree) job["processes"]=activeTree->processes();
        else job["processes"]=QJsonArray{};
    }
    return publicJob(job);
}
QJsonObject Worker::logs(const QString &project,const QJsonObject &params) {
    const auto id=requiredString(params,"job_id",64);
    Database database(project+"/obliqforge.sqlite");
    const auto requestedJob=getJob(database.db,id);
    const qint64 offset=qint64(params["offset"].toDouble(0));
    const int limit=params["limit"].toInt(32768);
    require(offset>=0&&limit>=1&&limit<=65536,"Invalid log bounds");
    const auto work=baseConfig["staging_root"].toString()+"/"+id;
    QJsonArray available;
    QMap<QString,QString> paths;
    QString latest;QDateTime latestTime;
    QStringList roots{work,project+"/jobs/"+id+"/logs"};
    QStringList prefixes{"0","1"};
    if(requestedJob["type"]=="lod_generate"||requestedJob["type"]=="build_scan_model"||requestedJob["type"]=="optimize_game_asset"||isFbxExport(requestedJob["type"].toString(),requestedJob["params"].toObject()["parameters"].toObject())) {
        auto children=query(database.db,"SELECT data FROM jobs ORDER BY id");
        while(children.next()) {
            const auto child=objectText(children.value(0).toString());
            if(child["parent_job_id"]!=id)continue;
            const auto childId=child["job_id"].toString();
            roots<<baseConfig["staging_root"].toString()+"/"+childId<<project+"/jobs/"+childId+"/logs";
            prefixes<<childId+"/stage"<<childId+"/saved";
        }
    }
    for(int index=0;index<roots.size();++index) {
        if(!QFileInfo::exists(roots[index])) continue;
        QDirIterator it(roots[index],{"*.log"},QDir::Files,QDirIterator::Subdirectories);
        while(it.hasNext()) {
            const auto path=canonicalAllowed(it.next(),{roots[index]});
            const auto logId=prefixes[index]+"/"+QDir(roots[index]).relativeFilePath(path);
            const QFileInfo file(path);
            paths[logId]=path;
            available.append(QJsonObject{{"log_id",logId},{"size",file.size()}});
            if(file.size()&&(!latestTime.isValid()||file.lastModified()>latestTime)) {latest=logId;latestTime=file.lastModified();}
        }
    }
    const auto selected=params["log_id"].toString(latest);
    if(selected.isEmpty()) return {{"logs",available},{"text",""},{"next_offset",0},{"eof",true}};
    require(paths.contains(selected),"Unknown log identifier",-32004);
    QFile file(paths[selected]);check(file.open(QIODevice::ReadOnly)&&file.seek(offset),"Cannot read job log");
    const auto bytes=file.read(limit);
    return {{"logs",available},{"log_id",selected},{"text",QString::fromUtf8(bytes)},
        {"next_offset",offset+bytes.size()},{"eof",file.atEnd()}};
}
QJsonObject Worker::profileDetail(const QJsonObject &config,const QString &key) {
    const auto spec=config["profiles"].toObject()[key].toObject();
    require(!spec.isEmpty(),"Unknown profile");
    require(sha256(spec["path"].toString())==spec["sha256"].toString(),"Profile hash changed",-32020);
    auto detail=profileIdentity(readJson(spec["path"].toString()));
    const bool legacy=detail["roi_policy"]=="legacy-auto";
    require(key==(legacy?detail["device"].toString():detail["profile_id"].toString()),"Profile key does not match immutable identity");
    const auto qualification=legacy?QString("legacy_known_failure"):spec["qualification_status"].toString("candidate");
    require(QStringList{"candidate","qualified","legacy_known_failure"}.contains(qualification),"Unsupported profile qualification status");
    detail["key"]=key;detail["profile_sha256"]=spec["sha256"];
    detail["qualification_status"]=qualification;
    if (spec["distribution"] == "bundled-cpu-v1" && key == "cpu-roi-off-v1")
        detail["distribution"] = spec["distribution"];
    if(spec.contains("qualification_evidence")) detail["qualification_evidence"]=spec["qualification_evidence"];
    return detail;
}
QJsonObject Worker::doctor(const QJsonObject &config) {
    QJsonArray profiles;
    auto configured=config["profiles"].toObject();
    for(auto it=configured.begin();it!=configured.end();++it) {
        QJsonObject result{{"name",it.key()},{"status","available"}};
        try {
            result["profile_detail"]=profileDetail(config,it.key());
            const auto spec=it.value().toObject();
            check(sha256(spec["path"].toString())==spec["sha256"].toString(),"Profile changed");
            const auto profile=readJson(spec["path"].toString());
            result["build_has_cuda"]=profile["cuda_capable"];
            QJsonArray tools;
            const auto definitions=profile["tools"].toObject();
            for(auto tool=definitions.begin();tool!=definitions.end();++tool) {
                const auto entry=tool.value().toObject();
                check(sha256(entry["path"].toString())==entry["sha256"].toString(),"Executable changed: "+tool.key());
                const auto probe=runtime+"/doctor/"+uuid();
                QDir().mkpath(probe);
                auto env=QProcessEnvironment::systemEnvironment();
                env.insert("PATH",stringList(entry["runtime_dirs"]).join(';')+";"+env.value("PATH"));
                ProcessTree tree;
                const auto cli=tree.execute(entry["path"].toString(),
                    {tool.key()=="blender"?"--version":"--help"},probe,env,probe+"/probe.log",10000);
                result["last_probe"]=QJsonObject{{"tool",tool.key()},{"exit_code",cli.exitCode},
                    {"normal_exit",cli.normalExit},{"timed_out",cli.timedOut},{"identity",cli.identity},{"log",probe+"/probe.log"}};
                check(cli.normalExit&&(cli.exitCode==0||cli.exitCode==1),"Library/CLI probe failed: "+tool.key());
                tools.append(QJsonObject{{"name",tool.key()},{"sha256",entry["sha256"]},
                    {"version",entry["version"]},{"exit_code",cli.exitCode}});
            }
            result["tools"]=tools;
            const auto evidence=config["qualification_1a"].toObject()[it.key()].toObject();
            if(!evidence.isEmpty()&&sha256(evidence["path"].toString())==evidence["sha256"].toString()) {
                const auto report=readJson(evidence["path"].toString());
                result["historical_qualification"]=QJsonObject{{"scope","1A host and Buddha only"},
                    {"effective_device",report["effective_device"]},{"device_evidence",report["device_evidence"]},
                    {"report_sha256",evidence["sha256"]}};
            }
        } catch(const std::exception &e) {result["status"]="unavailable";result["error"]=QString::fromUtf8(e.what());}
        profiles.append(result);
    }
    QJsonObject gpu{{"driver_detected",false},{"count",0},{"computation_tested_now",false}};
#ifdef Q_OS_WIN
    auto library=LoadLibraryW(L"nvcuda.dll");
    if(library) {
        using Init=int(__stdcall *)(unsigned);
        using Count=int(__stdcall *)(int *);
        auto init=reinterpret_cast<Init>(GetProcAddress(library,"cuInit"));
        auto count=reinterpret_cast<Count>(GetProcAddress(library,"cuDeviceGetCount"));
        int devices=0;
        if(init&&count&&init(0)==0&&count(&devices)==0) {gpu["driver_detected"]=true;gpu["count"]=devices;}
        FreeLibrary(library);
    }
#else
    QLibrary library(QStringLiteral("libcuda.so.1"));
    using Init = int (*)(unsigned);
    using Count = int (*)(int *);
    const auto init = reinterpret_cast<Init>(library.resolve("cuInit"));
    const auto count = reinterpret_cast<Count>(library.resolve("cuDeviceGetCount"));
    int devices = 0;
    if (init && count && init(0) == 0 && count(&devices) == 0) {
        gpu["driver_detected"] = true;
        gpu["count"] = devices;
    }
#endif
    QJsonArray storage;
    for(const auto &root:writeRoots) {
        QStorageInfo disk(root);
        QTemporaryFile probe(root+"/.obliqforge-write-test-XXXXXX");
        storage.append(QJsonObject{{"root",root},{"bytes_available",disk.bytesAvailable()},
            {"writable",probe.open()},{"minimum_free_bytes",config["minimum_free_bytes"]}});
    }
    return {{"worker","available"},{"profiles",profiles},{"gpu",gpu},{"storage",storage},
        {"api_version",1},{"fresh_cuda_computation",false}};
}
QJsonObject Worker::dispatch(const QString &method,const QJsonObject &params) {
    // Each request sees one preference snapshot. Jobs continue with the bindings stored at submission.
    const bool usesBlender = method=="get_capabilities" || method=="list_export_profiles" || method=="plan_export"
        || method=="doctor" || method=="build_reference_model" || method=="build_scan_model" || method=="import_mesh" || method=="optimize_game_asset" || method=="plan_pipeline" || method=="reconstruct" || method=="lod_generate" || isAssetOperation(method);
    auto config = baseConfig;
    QString preferenceError;
    if (usesBlender) {
        try { config=configWithBlenderLocation(baseConfig,runtime,blenderSelection(runtime)); }
        catch (const std::exception &e) {
            if(method!="get_capabilities") throw;
            // Keep the desktop reachable so a damaged preference can be repaired.
            preferenceError=QString::fromUtf8(e.what());
        }
    }
    require(methods().contains(method),"Method not found",-32601);
    for(const QString field:{"project_id","job_id","artifact_id","path","name","idempotency_key","profile","fixture","log_id","before"})
        if(params.contains(field)) require(params[field].isString(),"Expected string: "+field);
    for(const QString field:{"after","offset","limit","index"})
        if(params.contains(field)) require(params[field].isDouble()&&params[field].toDouble()>=0&&
            params[field].toDouble()<=9007199254740991.0&&std::floor(params[field].toDouble())==params[field].toDouble(),"Expected nonnegative integer: "+field);
    if(method=="get_capabilities") {
        only(params,{});
        QJsonArray details,keys,recommended;
        const auto profiles=config["profiles"].toObject();
        for(auto it=profiles.begin();it!=profiles.end();++it) {keys.append(it.key());details.append(profileDetail(config,it.key()));}
        for(const auto &key:config["recommended_profiles"].toArray())
            if(profileDetail(config,key.toString())["qualification_status"]=="qualified") recommended.append(key);
        QJsonArray optimizerDevices;
        try {
            const auto package=bundledMeshProcessing(referenceBlender(config))["script_sha256"].toObject();
            if(package.contains("import_game_mesh.py"))
                optimizerDevices=package.contains("cycles_devices.py")?QJsonArray::fromStringList(bakeDevicePolicies())
                    :QJsonArray{"cpu_only","gpu_required","gpu_preferred"};
        } catch(const std::exception &) {
            // A missing package should not disable project recovery and settings.
        }
        return {{"blender_location_config",baseConfigPath},{"methods",QJsonArray::fromStringList(methods())},{"profiles",keys},{"profile_details",details},{"recommended_profiles",recommended},
            {"max_message_bytes",65536},{"max_log_bytes",65536},{"max_preview_bytes",1048576},
            {"max_event_page",100},{"heavy_concurrency",1},{"units","unknown"},
            {"scan_mesh_profiles",QJsonArray{"balanced","quality","game"}},
            {"reference_mesh_profiles",QJsonArray{"balanced","quality","game"}},{"partial_reference_views",true},
            {"reference_calibration",true},{"optimizer_history",true},{"bake_device_policies",optimizerDevices},
            {"processing",processingCapabilities()},{"lod",lodCapabilities()},{"photo_masks",photoMaskCapabilities(config)},
            {"export_profiles",preferenceError.isEmpty()?exportProfiles(config):QJsonObject{{"profiles",QJsonArray{}},{"available",false},{"error",preferenceError},{"unreal_import","unverified"}}},
            {"pipeline","Blender static mesh optimization, UVs, baking and export; optional COLMAP and OpenMVS photo reconstruction"}};
    }
    if(method=="list_export_profiles") {only(params,{});return exportProfiles(config);}
    if(method=="doctor") {only(params,{});return doctor(config);}
    if(method=="list_projects") {
        only(params,{});
        QMutexLocker guard(&mutex);
        QJsonArray list;
        for(auto it=projects.begin();it!=projects.end();++it) {
            auto manifest=readJson(it.value()+"/project.json");manifest["path"]=it.value();list.append(manifest);
        }
        return {{"projects",list}};
    }
    if(method=="create_project") {
        only(params,{"path","name","idempotency_key"});
        const auto path=canonicalAllowed(requiredString(params,"path"),writeRoots,false);
        const auto name=requiredString(params,"name",200);
        const auto key=requiredString(params,"idempotency_key",128);
        const auto signature=jsonHash({{"path",path},{"name",name}});
        QJsonObject result;
        {
            QMutexLocker guard(&mutex);
            Database registry(runtime+"/registry.sqlite");
            query(registry.db,"BEGIN IMMEDIATE");
            try {
                auto previous=query(registry.db,"SELECT signature,result FROM requests WHERE key=?",{key});
                if(previous.next()) {
                    require(previous.value(0).toString()==signature,"Idempotency key reused with different parameters",-32009);
                    result=objectText(previous.value(1).toString());
                } else {
                    QJsonObject manifest;
                    if(QFileInfo::exists(path)) {
                        require(QFileInfo::exists(path+"/project.json"),"Project path already exists",-32010);
                        manifest=readJson(path+"/project.json");
                        require(manifest["create_signature"]==signature&&manifest["create_key"]==key,
                            "Existing project was not created by this request",-32010);
                    } else {
                        check(QDir().mkdir(path),"Cannot create project");
                        manifest={{"schema_version",1},{"project_id",uuid()},{"name",name},
                            {"created_utc",nowUtc()},{"units","unknown"},{"coordinate_system","COLMAP world"},
                            {"create_signature",signature},{"create_key",key}};
                        writeJson(path+"/project.json",manifest);
                    }
                    for(const auto &folder:{"photos","jobs","artifacts"}) check(QDir().mkpath(path+"/"+folder),"Cannot initialize project directories");
                    Database database(path+"/obliqforge.sqlite");
                    initializeProject(database.db,manifest["project_id"].toString());
                    result={{"project_id",manifest["project_id"]},{"path",path},{"name",name},{"units","unknown"}};
                    query(registry.db,"INSERT INTO requests VALUES(?,?,?)",{key,signature,jsonText(result)});
                }
                check(registry.db.commit(),"Cannot commit project registration");
            } catch(...) {registry.db.rollback();throw;}
        }
        return openProject(path);
    }
    if(method=="open_project") {only(params,{"path"});return openProject(requiredString(params,"path"));}
    const auto project=projectPath(requiredString(params,"project_id",64));
    if(method=="import_mesh") {
        only(params,{"project_id","path","idempotency_key"});
        const auto options=meshImportOptions(requiredString(params,"path"),readRoots);
        return enqueue(config,project,method,options,requiredString(params,"idempotency_key",128));
    }
    if(method=="optimize_game_asset") {
        only(params,{"project_id","source_artifact_id","mesh_profile","triangle_limit","texture_size","bake_device","idempotency_key"});
        auto options=meshOptions(params);
        const auto device=params.contains("bake_device")?requiredString(params,"bake_device",16):QStringLiteral("gpu_preferred");
        require(bakeDevicePolicies().contains(device),"Choose one of these bake_device values: "+bakeDevicePolicies().join(", "));
        const auto source=registeredArtifact(project,requiredString(params,"source_artifact_id",64));
        const auto manifest=source["manifest"].toObject();
        require(manifest["kind"]=="master"&&manifest["method"]=="external_mesh","Select a model from Import 3D model");
        options["source_artifact_id"]=source["artifact_id"];
        options["source_manifest_sha256"]=source["manifest_sha256"];
        options["bake_device"]=device;
        return enqueue(config,project,method,options,requiredString(params,"idempotency_key",128));
    }
    if(method=="build_reference_model") {
        only(params,{"project_id","idempotency_key","mesh_profile","triangle_limit","texture_size","reference_calibration"});
        auto options=meshOptions(params);
        if(params.contains("reference_calibration")) {
            require(params["reference_calibration"].isObject(),"Reference calibration must be an object.");
            const auto calibration=params["reference_calibration"].toObject();
            const QStringList fields{"width_mm","depth_mm","height_mm","frame_width_mm"};
            require(calibration.size()==fields.size(),"Enter width, depth, height and frame width in millimeters.");
            for(const auto &field:fields) {
                const double value=calibration[field].toDouble();
                require(std::isfinite(value) && value>0,"Enter a finite positive measurement for "+field);
            }
            const double width=calibration["width_mm"].toDouble(), depth=calibration["depth_mm"].toDouble();
            const double height=calibration["height_mm"].toDouble(), frameWidth=calibration["frame_width_mm"].toDouble();
            const double longest=std::max({width,depth,height});
            require(longest<1e8 && std::min({width,depth,height})/longest>=0.05,"Reference dimensions are outside the supported range.");
            require(frameWidth>std::hypot(width,depth),"The shared orthographic frame must be wider than the object diagonal.");
            options["reference_calibration"]=calibration;
        }
        return enqueue(config,project,method,options,requiredString(params,"idempotency_key",128));
    }
    if(method=="plan_export") {
        only(params,{"project_id","source_artifact_id","parameters"});require(params["parameters"].isObject(),"parameters must be a typed object");
        const auto source=registeredArtifact(project,requiredString(params,"source_artifact_id",64));
        return planExport(project,source,params["parameters"].toObject(),config);
    }
    if(QStringList{"list_photos","list_mask_sets","mask_set_info","plan_mask_import"}.contains(method))
        for(const QString field:{"offset","limit"})if(params.contains(field))require(params[field].isDouble()&&params[field].toDouble()==params[field].toInt(),"Expected integer: "+field);
    if(method=="list_photos"||method=="list_mask_sets"||method=="mask_set_info") {
        only(params,method=="mask_set_info"?QStringList{"project_id","artifact_id","manifest_sha256","offset","limit"}:QStringList{"project_id","offset","limit"});
        const int offset=params["offset"].toInt(),limit=params["limit"].toInt(50);
        if(method=="list_photos")return listPhotoRecords(project,offset,limit);
        if(method=="list_mask_sets")return listPhotoMaskSets(project,offset,limit);
        const auto result=photoMaskSetInfo(project,requiredString(params,"artifact_id",64),offset,limit);
        require(!params.contains("manifest_sha256")||params["manifest_sha256"]==result["manifest_sha256"],"MASK_SET_MANIFEST_CHANGED");return result;
    }
    if(method=="plan_mask_import") {only(params,{"project_id","directory","offset","limit"});return planPhotoMaskImport(project,params,config);}
    if(isPhotoMaskOperation(method)) {
        if(method=="import_mask_set")only(params,{"project_id","manifest_path","manifest_sha256","idempotency_key"});
        else if(method=="edit_mask_set")only(params,{"project_id","parent","edits","name","idempotency_key"});
        else only(params,{"project_id","artifact_id","manifest_sha256","output_directory","idempotency_key"});
        auto operationParams=params;operationParams.remove("project_id");operationParams.remove("idempotency_key");operationParams.remove("api_version");
        return enqueue(config,project,method,normalizePhotoMaskOperation(method,project,operationParams,config),requiredString(params,"idempotency_key",128));
    }
    if(method=="lod_generate") {
        only(params,{"project_id","source_artifact_id","parameters","idempotency_key"});
        require(params["parameters"].isObject(),"LOD parameters object required");
        const auto project=projectPath(requiredString(params,"project_id",64));
        const auto source=registeredArtifact(project,requiredString(params,"source_artifact_id",64));
        QJsonObject normalized,high;
        try {
            validateLodSource(source);
            const auto manifest=source["manifest"].toObject();
            high=registeredArtifact(project,manifest["lineage"].toObject()["prepared_artifact_id"].toString());
            check(high["manifest"].toObject()["kind"]=="prepared_mesh","LOD_HIGH_BINDING_REQUIRED: original prepared high-poly unavailable");
            normalized=normalizeLodParameters(params["parameters"].toObject(),manifest["processing"].toObject()["statistics"].toObject()["triangles"].toInt());
            validateLodReferences(project,normalized,source,high);
            for(const QString attribute:{"roughness","metallic"})
                check(std::abs(normalized["export"].toObject()[attribute].toDouble()-manifest["parameters"].toObject()[attribute].toDouble(attribute=="roughness"?.8:0))<1e-12,
                    "LOD_MATERIAL_MISMATCH: preserve LOD0 material constants");
        }catch(const std::exception &e){throw RpcError(-32602,QString::fromUtf8(e.what()));}
        return enqueue(config,project,method,{{"source_artifact_id",source["artifact_id"]},{"source_manifest_sha256",source["manifest_sha256"]},
            {"high_manifest_sha256",high["manifest_sha256"]},{"parameters",normalized}},requiredString(params,"idempotency_key",128));
    }
    if(isAssetOperation(method)) {
        only(params,{"project_id","source_artifact_id","parameters","idempotency_key"});
        require(params["parameters"].isObject(),"parameters must be a typed object");
        const auto source=registeredArtifact(project,requiredString(params,"source_artifact_id",64));
        QJsonObject normalized;
        try {
            normalized=normalizeAssetParameters(method,params["parameters"].toObject());
            if(isFbxExport(method,normalized))planExport(project,source,normalized,config);
            if(method=="unwrap_uv"&&normalized["uv_profile"]=="smart66-clearance-v1")
                check(source["manifest"].toObject()["kind"]=="optimized_mesh"&&!source["manifest"].toObject()["lod_metadata"].toObject().isEmpty(),"UV_CLEARANCE_LOD_GEOMETRY_REQUIRED");
        }
        catch(const std::exception &e) {throw RpcError(-32602,QString::fromUtf8(e.what()));}
        return enqueue(config,project,method,{{"source_artifact_id",source["artifact_id"]},
            {"source_manifest_sha256",source["manifest_sha256"]},{"parameters",normalized}},requiredString(params,"idempotency_key",128));
    }
    if(method=="import_photos") {
        only(params,{"project_id","paths","idempotency_key"});
        require(params["paths"].isArray()&&!params["paths"].toArray().isEmpty()&&params["paths"].toArray().size()<=10000,
            "paths must contain 1..10000 entries");
        QJsonArray paths;
        for(const auto &value:params["paths"].toArray()) {
            require(value.isString(),"Photo path must be a string");
            paths.append(canonicalAllowed(value.toString(),readRoots));
        }
        return enqueue(config,project,"import",{{"paths",paths}},requiredString(params,"idempotency_key",128));
    }
    if(method=="reconstruct"||method=="plan_pipeline"||method=="build_scan_model") {
        QStringList fields{"project_id","profile","fixture","mask_set","mask_mode"};
        if(method!="plan_pipeline")fields<<"idempotency_key";
        if(method=="build_scan_model")fields<<"mesh_profile"<<"triangle_limit"<<"texture_size";
        only(params,fields);
        const auto profile=requiredString(params,"profile",32);
        const auto detail=profileDetail(config,profile);
        const auto pinned=config["profiles"].toObject()[profile].toObject();
        const auto blender=readJson(pinned["path"].toString())["tools"].toObject()["blender"].toObject();
        require(QFileInfo(blender["path"].toString()).isFile() && sha256(blender["path"].toString())==blender["sha256"],
                "Reconstruction requires the pinned Blender " + blender["version"].toString() + ". Open Blender settings and select its executable.",-32020);
        const auto fixture=params["fixture"].toString("custom");
        require(fixture=="custom"||fixture=="buddha","Unknown fixture");
        QJsonObject pipelineParams{{"profile",profile},{"fixture",fixture}};
        QJsonObject maskPlan;
        if(detail["adapter"]=="colmap-3.12.6_openmvs-2.4.0-boost/4") {
            require(fixture=="custom","Photo mask profiles require an explicitly imported custom fixture");
            require(!params.contains("mask_set")||params["mask_set"].isObject(),"mask_set must be a reference object");
            require(!params.contains("mask_mode")||params["mask_mode"].isString(),"mask_mode must be a string");
            const auto mode=params["mask_mode"].toString(params.contains("mask_set")?"full":"");
            const auto pin=pinPhotoMaskInputs(project,params["mask_set"].toObject(),mode);pipelineParams["photo_mask_inputs"]=pin;
            maskPlan=pin;maskPlan.remove("images");maskPlan["affected_stages"]=QJsonArray{"sift","matching","mapper","undistort","densify","mesh","texture"};
            maskPlan["requires_new_sfm"]=true;maskPlan["supported_camera_models"]=photoMaskCapabilities(config)["supported_camera_models"];
            maskPlan["stage_support"]=photoMaskCapabilities(config)["stage_support"];maskPlan["camera_limits"]=photoMaskCapabilities(config)["camera_limits"];
        }else require(!params.contains("mask_set")&&!params.contains("mask_mode"),"MASK_PROFILE_REQUIRED: old profiles cannot silently ignore masks");
        if(method=="build_scan_model") {
            const auto options=meshOptions(params);
            for(auto it=options.begin();it!=options.end();++it)pipelineParams[it.key()]=it.value();
            return enqueue(config,project,method,pipelineParams,requiredString(params,"idempotency_key",128));
        }
        if(method=="reconstruct") return enqueue(config,project,"reconstruct",pipelineParams,requiredString(params,"idempotency_key",128));
        Database database(project+"/obliqforge.sqlite");
        auto count=query(database.db,"SELECT count(*) FROM photos");count.next();
        return {{"profile",profile},{"profile_detail",detail},{"photo_masks",maskPlan},{"roi_policy",detail["roi_policy"]},{"fixture",fixture},{"photos",count.value(0).toInt()},
            {"stages",QJsonArray{"sift","matching","mapper","undistort","mvs-import","roundtrip-export","densify","mesh","texture","validate","publish"}},
            {"quality",QJsonObject{{"resolution-level",1},{"max-resolution",1600},{"min-resolution",320},
                {"number-views",4},{"number-views-fuse",2},{"iters",3},{"geometric-iters",1},{"max-threads",6}}},
            {"estimated_seconds",QJsonValue::Null},{"estimated_vram",QJsonValue::Null},{"starts_computation",false}};
    }
    if(method=="job_status") {only(params,{"project_id","job_id"});return status(project,requiredString(params,"job_id",64));}
    if(method=="job_logs") {
        only(params,{"project_id","job_id","log_id","offset","limit"});return logs(project,params);
    }
    if(method=="list_jobs") {
        only(params,{"project_id","limit","before"});
        const auto limit=params["limit"].toInt(50);require(limit>0&&limit<=100,"Job page limit is 1..100");
        Database database(project+"/obliqforge.sqlite");
        auto q=query(database.db,"SELECT id FROM jobs WHERE created < ? ORDER BY created DESC LIMIT ?",
            {params["before"].toString("9999"),limit});
        QJsonArray jobs;
        while(q.next()) {
            auto summary=status(project,q.value(0).toString());QJsonArray phases;
            for(const auto &entry:summary["reports"].toArray()) {
                auto phase=entry.toObject();
                if(phase["report"].isObject()) {
                    const auto detailed=phase["report"].toObject();QJsonObject brief;
                    for(const QString key:{"state","operation","stage","cache_hit","artifact_id","completed_levels","error"})
                        if(detailed.contains(key))brief[key]=detailed[key];
                    phase["report"]=brief;
                }
                phases.append(phase);
            }
            summary["reports"]=phases;summary["report_detail"]="job_status returns complete phase reports";
            jobs.append(summary);
        }
        return {{"jobs",jobs},{"next_cursor",jobs.isEmpty()?QJsonValue():jobs.last().toObject()["created_utc"]}};
    }
    if(method=="job_events") {
        only(params,{"project_id","after","limit","job_id"});
        const auto after=qint64(params["after"].toDouble(0));
        const auto limit=params["limit"].toInt(100);
        require(after>=0&&limit>0&&limit<=100,"Invalid event bounds");
        Database database(project+"/obliqforge.sqlite");
        const auto job=params["job_id"].toString();
        auto q=job.isEmpty() ? query(database.db,"SELECT sequence,timestamp,type,job_id,payload FROM events WHERE sequence>? ORDER BY sequence LIMIT ?",{after,limit}) :
            query(database.db,"SELECT sequence,timestamp,type,job_id,payload FROM events WHERE sequence>? AND job_id=? ORDER BY sequence LIMIT ?",{after,job,limit});
        QJsonArray events;qint64 cursor=after;
        while(q.next()) {
            cursor=q.value(0).toLongLong();
            events.append(QJsonObject{{"sequence",cursor},{"timestamp",q.value(1).toString()},
                {"type",q.value(2).toString()},{"job_id",q.value(3).toString()},{"payload",objectText(q.value(4).toString())}});
        }
        return {{"events",events},{"next_cursor",cursor},{"oldest_sequence",1},{"resync_required",false}};
    }
    if(method=="cancel_job") {
        only(params,{"project_id","job_id"});
        auto id=requiredString(params,"job_id",64);
        QMutexLocker guard(&mutex);
        Database database(project+"/obliqforge.sqlite");
        query(database.db,"BEGIN IMMEDIATE");
        try {
            auto job=getJob(database.db,id);
            if(!job["parent_job_id"].toString().isEmpty()&&QStringList{"queued","running","cancel_requested"}.contains(job["state"].toString())) {
                id=job["parent_job_id"].toString();job=getJob(database.db,id);
            }
            if(job["state"]=="queued") {
                job["state"]="cancelled";job["finished_utc"]=nowUtc();
            } else if(job["state"]=="running"||job["state"]=="cancel_requested") {
                job["state"]="cancel_requested";job["cancel_requested_utc"]=nowUtc();
                require(activeJob==id&&activeProject==project&&activeTree,"Job ownership is not active",-32010);
                activeTree->requestCancel();
            } else {database.db.rollback();return publicJob(job);}
            job["updated_utc"]=nowUtc();storeJob(database.db,job);
            ::event(database.db,"job."+job["state"].toString(),id);
            check(database.db.commit(),"Cannot commit cancellation request");
            return publicJob(job);
        } catch(...) {database.db.rollback();throw;}
    }
    if(method=="retry_job") {
        only(params,{"project_id","job_id","resume","idempotency_key"});
        Database database(project+"/obliqforge.sqlite");
        const auto job=getJob(database.db,requiredString(params,"job_id",64));
        if(!job["parent_job_id"].toString().isEmpty()) {
            const auto parent=getJob(database.db,job["parent_job_id"].toString());
            require(false,parent["type"]=="lod_generate"?"LOD_CHILD_RETRY_USE_PARENT: retry the owning lod_generate job":
                "CHILD_RETRY_USE_PARENT: retry the owning workflow job",-32602);
        }
        require(QStringList{"failed","cancelled","interrupted","succeeded"}.contains(job["state"].toString()),"Job is still active",-32010);
        require(!params.contains("resume")||params["resume"].isBool(),"resume must be boolean");
        return enqueue(config,project,job["type"].toString(),job["params"].toObject(),
            requiredString(params,"idempotency_key",128),params["resume"].toBool(true)?job["job_id"].toString():QString(),job["job_id"].toString());
    }
    if(method=="verify_artifact") {
        only(params,{"project_id","artifact_id","idempotency_key"});
        const auto artifactId=requiredString(params,"artifact_id",64);
        require(!QUuid(artifactId).isNull(),"Invalid artifact_id");
        Database database(project+"/obliqforge.sqlite");
        auto artifact=query(database.db,"SELECT id FROM artifacts WHERE id=?",{artifactId});
        require(artifact.next(),"Artifact is not registered",-32004);
        return enqueue(config,project,"verify_artifact",{{"artifact_id",artifactId}},
            requiredString(params,"idempotency_key",128));
    }
    if(method=="list_artifacts") {
        only(params,{"project_id","limit","include_imports"});
        require(!params.contains("include_imports")||params["include_imports"].isBool(),"Expected boolean: include_imports");
        auto limit=params["limit"].toInt(100);require(limit>0&&limit<=100,"Artifact page limit is 1..100");
        Database database(project+"/obliqforge.sqlite");
        auto summarize=[&](const QSqlQuery &q) {
            auto entry=objectText(q.value(2).toString());
            if(entry["kind"]=="photo_mask_set")entry.remove("inventory");
            entry["artifact_id"]=q.value(0).toString();entry["state"]=q.value(1).toString();
            const auto integrity=latestArtifactIntegrity(database.db,q.value(0).toString());
            QJsonObject summary;
            for(const QString key:{"state","timestamp_utc","scope","effective_usability","original_publication_state",
                    "checked_file_count","verification_ms"})if(integrity.contains(key))summary[key]=integrity[key];
            const auto issues=integrity["issues"].toArray();QJsonArray reasons;
            for(qsizetype i=0;i<qMin(qsizetype(8),issues.size());++i)reasons.append(issues[i]);
            if(!issues.isEmpty()){summary["issues"]=reasons;summary["issues_truncated"]=issues.size()>reasons.size();}
            summary["details"]= "verify_artifact result contains the full per-file receipt";
            entry["integrity"]=summary;
            entry["effective_usability"]=integrity.contains("effective_usability")?integrity["effective_usability"]:QJsonValue::Null;
            if(q.value(1).toString()!="ready")entry["effective_usability"]=false;
            return entry;
        };
        auto q=query(database.db,"SELECT id,state,data,rowid FROM artifacts ORDER BY rowid DESC LIMIT ?",{limit});
        QJsonArray artifacts;
        qint64 oldest=0;
        while(q.next()) {
            oldest=q.value(3).toLongLong();
            artifacts.append(summarize(q));
        }
        QJsonObject result{{"artifacts",artifacts}};
        if(params["include_imports"].toBool()) {
            // Each optimization produces several artifacts. A long experiment
            // should not displace the input model from Studio's source picker.
            QJsonArray imports;
            auto older=query(database.db,"SELECT id,state,data FROM artifacts WHERE rowid < ? "
                "AND json_extract(data,'$.method')='external_mesh' AND state='ready' "
                "ORDER BY rowid DESC LIMIT 100",{oldest});
            while(older.next())imports.append(summarize(older));
            result["older_imports"]=imports;
        }
        return result;
    }
    if(method=="artifact_info"||method=="get_preview") {
        only(params,method=="get_preview"?QStringList{"project_id","artifact_id","index"}:QStringList{"project_id","artifact_id"});
        Database database(project+"/obliqforge.sqlite");
        const auto id=requiredString(params,"artifact_id",64);
        const auto descriptor=verifiedArtifactDescriptor(project,id,method);
        if(descriptor["kind"]=="photo_mask_set") {
            require(method=="artifact_info","Photo mask pixels are available only in the local editor",-32602);
            auto summary=photoMaskSetInfo(project,id,0,1);summary.remove("images");summary["details_method"]="mask_set_info";return summary;
        }
        const auto directory=descriptor["directory"].toString();
        if(method=="artifact_info") return descriptor;
        const auto manifest=descriptor["manifest"].toObject();
        const auto previews=manifest["validation"].toObject()["previews"].toArray();
        const auto index=params["index"].toInt(0);
        require(index>=0&&index<previews.size(),"Preview index is unavailable",-32004);
        const auto path=canonicalAllowed(directory+"/"+previews[index].toObject()["path"].toString(),{directory});
        QImage image(path);check(!image.isNull(),"Cannot decode preview");
        QByteArray bytes;
        for(int size:{720,512,384}) {
            bytes.clear();QBuffer buffer(&bytes);buffer.open(QIODevice::WriteOnly);
            image.scaled(size,size,Qt::KeepAspectRatio,Qt::SmoothTransformation).save(&buffer,"PNG");
            if(bytes.size()<=1048576) break;
        }
        check(bytes.size()<=1048576,"Preview exceeds limit");
        QImage encoded=QImage::fromData(bytes,"PNG");
        return {{"artifact_id",id},{"index",index},{"mime_type","image/png"},
            {"data",QString::fromLatin1(bytes.toBase64())},{"width",encoded.width()},{"height",encoded.height()},
            {"sha256",QString::fromLatin1(QCryptographicHash::hash(bytes,QCryptographicHash::Sha256).toHex())}};
    }
    throw RpcError(-32601,"Method not found");
}

