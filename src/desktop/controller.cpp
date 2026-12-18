#include "controller.h"
#include <QDesktopServices>
#include "../runtime/reference_roles.h"
#include "../runtime/blender_location.h"
#include "../qualification/run.h"
#include <QNetworkRequest>
#include <QtConcurrent>

namespace {
QJsonObject objectFile(const QString &path){QFile f(path);if(!f.open(QIODevice::ReadOnly)||f.size()>64*1024)throw std::runtime_error(QT_TRANSLATE_NOOP("Studio", "Cannot read local runtime configuration"));const auto d=QJsonDocument::fromJson(f.readAll());if(!d.isObject())throw std::runtime_error(QT_TRANSLATE_NOOP("Studio", "Invalid runtime configuration"));return d.object();}
QVariantList arrayResult(const QJsonObject &o,const QString &name){return o[name].toArray().toVariantList();}
QString localPath(const QString &text){const QUrl url(text);return url.isLocalFile()?url.toLocalFile():text;}
const QSet<QString> processingOperations{"analyze_mesh","prepare_mesh","optimize_mesh","remesh_quad","unwrap_uv","bake_textures","export_asset","lod_generate"};
}
Controller::Controller(QString runtime,QString project,QString artifact,QObject *parent):QObject(parent),runtime_(std::move(runtime)),initialProject_(std::move(project)),initialArtifact_(std::move(artifact)){
    if(runtime_.isEmpty())return; // Portable LOD viewing has no worker dependency.
    if(initialProject_.isEmpty() && QFileInfo::exists(runtime_+"/desktop-state.json"))try{initialProject_=objectFile(runtime_+"/desktop-state.json")["project_path"].toString();restoredProject_=!initialProject_.isEmpty();}catch(...){}
    blenderConfigPath_=runtime_+"/config.json";
    timer_.setInterval(2000);
    connect(&timer_,&QTimer::timeout,this,[this]{
        if(!connected_){if(!connecting_)connectWorker();return;}
        const auto now=QDateTime::currentMSecsSinceEpoch();
        for(auto it=pending_.begin();it!=pending_.end();){if(now-it->started>(it->method=="plan_export"?120000:15000)){const auto method=it->method;const auto project=it->project;inflight_.remove(method);it=pending_.erase(it);if(method=="plan_export"){exportPlanning_=false;invalidateExportPlan();}if(project.isEmpty()||project==projectId_){if(method=="cancel_job")cancellingJob_.clear();setError(QT_TRANSLATE_NOOP("Studio", "Worker request timed out; accepted jobs continue on the worker"));if(method.contains("mask")||method=="list_photos")QTimer::singleShot(0,this,[this,method,project]{if(project.isEmpty()||project==projectId_)emit photoMasksFailed(method,{{"message","Photo-mask request timed out; accepted jobs continue on the worker"}});});}}else ++it;}
        refresh();
    });
    timer_.start();QTimer::singleShot(0,this,&Controller::connectWorker);
}
void Controller::setError(QString error){error_=std::move(error);emit changed();}
void Controller::enableWorkerStartup(){
    if(!startup_ && !runtime_.isEmpty()) startup_=std::make_unique<WorkerStartup>(runtime_);
}
void Controller::retryConnection(){
    if(startup_) startup_->retry();
    connectWorker();
}
void Controller::connectWorker(){
    if(connected_||connecting_)return;
    if(startup_) {
        startup_->update();
        if(!startup_->error().isEmpty()){setError(startup_->error());return;}
        emit changed();
    }
    try{
        const auto d=objectFile(runtime_+"/discovery.json");const QUrl url(d["url"].toString());
        if(d["api_version"].toInt()!=1 || url.scheme()!="ws" || url.host()!="127.0.0.1" || url.port()<=0 || url.path()!="/rpc" || !url.userInfo().isEmpty() || !url.query().isEmpty())throw std::runtime_error("Refusing incompatible or non-loopback worker endpoint");
        const auto tokenPath=d["token_file"].toString();
        if(QFileInfo(tokenPath).dir().canonicalPath()!=QFileInfo(runtime_).canonicalFilePath() || QFileInfo(tokenPath).isSymLink())throw std::runtime_error("Token is outside the local runtime directory");
        QFile tokenFile(tokenPath);if(!tokenFile.open(QIODevice::ReadOnly)||tokenFile.size()>512)throw std::runtime_error("Cannot read worker token");
        const auto token=tokenFile.readAll().trimmed();if(token.size()<32)throw std::runtime_error("Invalid local worker token");
        // A fresh socket per connection mitigates Qt CVE-2026-114366 without upgrading 6.8.5.
        if(socket_){socket_->disconnect(this);socket_->deleteLater();}
        socket_=new QWebSocket(QString(),QWebSocketProtocol::VersionLatest,this);
        socket_->setMaxAllowedIncomingFrameSize(2*1024*1024);
        socket_->setMaxAllowedIncomingMessageSize(2*1024*1024);
        connecting_=true;
        connect(socket_,&QWebSocket::connected,this,[this]{connecting_=false;connected_=true;if(startup_)startup_->connected();error_.clear();emit changed();
            call("get_capabilities",{},[this](QJsonObject r){acceptCapabilities(r);if(!initialProject_.isEmpty()){const auto path=initialProject_;initialProject_.clear();openProject(path);}else if(!projectPath_.isEmpty())openProject(projectPath_);else refresh();});});
        connect(socket_,&QWebSocket::disconnected,this,[this]{connecting_=false;connected_=false;referenceSupported_=false;partialReferencesSupported_=false;referenceProfilesSupported_=false;scanProfilesSupported_=false;pending_.clear();inflight_.clear();submittedOperation_.clear();submittedScan_.clear();cancellingJob_.clear();exportPlanning_=false;invalidateExportPlan();emit changed();});
        connect(socket_,&QWebSocket::errorOccurred,this,[this](QAbstractSocket::SocketError){connecting_=false;setError(startup_ && !startup_->status().isEmpty() && socket_->error()==QAbstractSocket::ConnectionRefusedError ? QString() : socket_->errorString());});
        connect(socket_,&QWebSocket::textMessageReceived,this,[this](const QString &text){
            const auto response=QJsonDocument::fromJson(text.toUtf8()).object();const auto id=response["id"].toInteger(-1);
            if(!pending_.contains(id))return;
            const auto pending=pending_.take(id);inflight_.remove(pending.method);
            const bool current=pending.project.isEmpty()||pending.project==projectId_;
            if(response.contains("error")){
                if(pending.method=="plan_export"){exportPlanning_=false;invalidateExportPlan();}
                if(!current){
                    if(pending.method=="artifact_info"&&!requestedArtifact_.isEmpty())openArtifact(requestedArtifact_);
                    return;
                }
                if(pending.method=="cancel_job")cancellingJob_.clear();
                const auto error=response["error"].toObject();setError(error["message"].toString());emit rpcFailed(pending.method,error);
                if(pending.method.contains("mask")||pending.method=="list_photos")emit photoMasksFailed(pending.method,error);
                return;
            }
            const auto result=response["result"].toObject();
            if(current&&!pending.method.startsWith("list_")&&pending.method!="get_capabilities"&&pending.method!="job_logs"&&pending.method!="job_status")error_.clear();
            if(pending.reply)pending.reply(result);
            if(current)emit rpcCompleted(pending.method);
            emit changed();
        });
        QNetworkRequest request(url);request.setRawHeader("Authorization","Bearer "+token);socket_->open(request);
    }catch(const std::exception &e){connecting_=false;setError(startup_ && !QFileInfo::exists(runtime_+"/discovery.json") ? QString() : QString::fromUtf8(e.what()));}
}
void Controller::call(QString method,QJsonObject params,Reply reply){
    if(!connected_){setError(QT_TRANSLATE_NOOP("Studio", "Start the worker and connect before making a request"));return;}
    if(inflight_.contains(method)||pending_.size()>=32)return;
    params["api_version"]=1;const auto id=++requestId_;
    const auto message=QJsonDocument(QJsonObject{{"jsonrpc","2.0"},{"id",id},{"method",method},{"params",params}}).toJson(QJsonDocument::Compact);
    if(message.size()>64*1024){setError(QT_TRANSLATE_NOOP("Studio", "Request exceeds the desktop's 64 KiB limit; import a containing folder instead"));return;}
    pending_[id]={method,std::move(reply),QDateTime::currentMSecsSinceEpoch(),params["project_id"].toString()};inflight_.insert(method);
    socket_->sendTextMessage(QString::fromUtf8(message));
}
void Controller::acceptProject(const QJsonObject &response){
    const auto p=response.contains("project")?response["project"].toObject():response;
    const bool switched=projectId_!=p["project_id"].toString();
    if(!projectId_.isEmpty() && projectId_!=p["project_id"].toString())initialArtifact_.clear();
    projectId_=p["project_id"].toString();projectPath_=p["path"].toString();selectedJob_.clear();logText_.clear();jobs_.clear();artifacts_.clear();
    if(switched){submittedScan_.clear();submittedOperation_.clear();cancellingJob_.clear();importRevision_.clear();selectedArtifact_.clear();requestedArtifact_.clear();pipelinePlan_.clear();++artifactRequest_;invalidateExportPlan();}
    if(projectId_.isEmpty()){setError(QT_TRANSLATE_NOOP("Studio", "Worker returned no project_id"));return;}
    if(switched){
        // Ignore old read replies so the new project's first photo list can start immediately.
        for(auto it=pending_.begin();it!=pending_.end();) {
            if(it->method=="list_photos" || it->method=="list_mask_sets" || it->method=="mask_set_info"){
                inflight_.remove(it->method);it=pending_.erase(it);
            }else ++it;
        }
        emit projectChanged();
    }else emit importedPhotosChanged();
    if(persistState_){QSaveFile state(runtime_+"/desktop-state.json");if(state.open(QIODevice::WriteOnly)){state.write(QJsonDocument(QJsonObject{{"project_path",projectPath_}}).toJson());state.commit();}}
    emit changed();refresh();
    if(!initialArtifact_.isEmpty())openArtifact(initialArtifact_);
}
void Controller::acceptCapabilities(const QJsonObject &capabilities){
    if(startup_ && !capabilitiesSeen_) {
        qInfo().noquote()<<"Desktop received worker capabilities for"<<runtime_;
        capabilitiesSeen_=true;
    }
    blenderSettingsSupported_=capabilities.contains("blender_location_config");
    if(blenderSettingsSupported_)blenderConfigPath_=capabilities["blender_location_config"].toString();
    try {workspaceFolders_=workspaceFolders(blenderConfigPath_,runtime_);}
    catch(const std::exception &e){workspaceFolders_={};setError(QString::fromUtf8(e.what()));}
    referenceSupported_=capabilities["methods"].toArray().contains("build_reference_model");
    referenceCalibrationSupported_=referenceSupported_&&capabilities["reference_calibration"].toBool();
    partialReferencesSupported_=capabilities["partial_reference_views"].toBool();
    const auto meshProfiles=capabilities["reference_mesh_profiles"].toArray();
    referenceProfilesSupported_=referenceSupported_ && meshProfiles.contains("balanced") && meshProfiles.contains("quality") && meshProfiles.contains("game");
    const auto scanProfiles=capabilities["scan_mesh_profiles"].toArray();
    scanProfilesSupported_=capabilities["methods"].toArray().contains("build_scan_model") &&
        scanProfiles.contains("balanced") && scanProfiles.contains("quality") && scanProfiles.contains("game");
    processingAvailable_=capabilities.contains("processing");
    const auto methods=capabilities["methods"].toArray();
    gameOptimizationSupported_=methods.contains("import_mesh")&&methods.contains("optimize_game_asset");
    const auto policies=capabilities.contains("bake_device_policies")?capabilities.value("bake_device_policies").toArray()
        :capabilities.value("processing").toObject().value("device_policies").toArray();
    cyclesHipSupported_=policies.contains("hip_required")&&policies.contains("cuda_required");
    optimizerHistorySupported_=capabilities["optimizer_history"].toBool();
    const auto exportProfiles=arrayResult(capabilities.value("export_profiles").toObject(),"profiles");
    if(exportProfiles_!=exportProfiles){exportProfiles_=exportProfiles;invalidateExportPlan();emit exportProfilesChanged();}
    maskTransferRoot_=capabilities.value("photo_masks").toObject().value("transfer_root").toString();
    maskExportRoot_=capabilities.value("photo_masks").toObject().value("export_root").toString();
    maskStageSupport_=capabilities.value("photo_masks").toObject().value("stage_support").toArray().toVariantList();
    maskCameraLimits_=capabilities.value("photo_masks").toObject().value("camera_limits").toString();
    profileDetails_=arrayResult(capabilities,"profile_details");recommendedProfiles_.clear();
    for(const auto &value:capabilities["recommended_profiles"].toArray())recommendedProfiles_<<value.toString();
    portableCpuProfile_.clear();
    for (const auto &value : capabilities["profile_details"].toArray()) {
        const auto profile = value.toObject();
        if (profile["distribution"] == "bundled-cpu-v1" && profile["key"] == "cpu-roi-off-v1" &&
            profile["roi_policy"] == "disabled" && profile["qualification_status"] == "candidate")
            portableCpuProfile_ = profile["key"].toString();
    }
    localTools_.clear();
    try {
        const auto config=objectFile(runtime_+"/config.json").value("profiles").toObject();
        auto installed = recommendedProfiles_;
        if (!portableCpuProfile_.isEmpty()) installed.append(portableCpuProfile_);
        for(const auto &key:installed) {
            try {
                const auto tools=objectFile(config.value(key).toObject().value("path").toString()).value("tools").toObject();
                QVariantList entries;
                for(const QString name:{"colmap","InterfaceCOLMAP","DensifyPointCloud","ReconstructMesh","TextureMesh"}) {
                    const auto tool=tools.value(name).toObject();
                    const auto path=tool.value("path").toString();
                    if(!path.isEmpty())entries.append(QVariantMap{{"name",name},{"path",path},{"version",tool.value("version").toString()},
                        {"exists",QFileInfo(path).isFile()}});
                }
                if(!entries.isEmpty())localTools_.insert(key,entries);
            }catch(const std::exception &){}
        }
    }catch(const std::exception &){}
    if(profileDetails_.isEmpty())for(const auto &value:capabilities["profiles"].toArray()){
        const auto key=value.toString();
        profileDetails_<<QVariantMap{{"key",key},{"profile_id",key},{"profile_version",0},
            {"device",key.contains("cuda")?"cuda":"cpu"},{"roi_policy","unknown"},
            {"qualification_status","unverified"},{"warnings",QStringList{"This worker does not report profile qualification or ROI policy."}}};
    }
    for(auto &value:profileDetails_){auto detail=value.toMap();
        const auto key=detail.value("key").toString();
        detail["label"]=QString("%1 · %2 · %3").arg(detail.value("device").toString().toUpper(),
            detail.value("roi_policy").toString(),detail.value("qualification_status").toString());
        QStringList warnings;for(const auto &warning:detail.value("warnings").toList())warnings<<warning.toString();
        if(key=="cpu"||key=="cuda")warnings.prepend("Legacy profile: known synthetic completeness failure from automatic ROI cropping. Retained for reproducibility.");
        if(detail.value("roi_policy").toString()=="disabled")warnings.prepend("ROI disabled: additional background geometry and resource use are possible. No automatic cleanup is applied.");
        warnings.removeDuplicates();detail["warning_text"]=warnings.join('\n');value=detail;
    }
    emit changed();
}
void Controller::refreshExportProfiles(){
    invalidateExportPlan();
    call("list_export_profiles",{},[this](QJsonObject result){const auto profiles=arrayResult(result,"profiles");if(exportProfiles_!=profiles){exportProfiles_=profiles;emit exportProfilesChanged();}});
}
void Controller::invalidateExportPlan(){++exportGeneration_;exportPlan_.clear();exportParameters_={};exportSource_.clear();exportSourceSha_.clear();emit exportPlanChanged();}
void Controller::planExport(const QString &source,const QVariantMap &parameters){
    if(!connected_||projectId_.isEmpty()||source!=selectedArtifactId()||inflight_.contains("plan_export"))return;
    if(selectedArtifact_.value("effective_usability").metaType()==QMetaType::fromType<bool>()&&!selectedArtifact_["effective_usability"].toBool()){setError(QT_TRANSLATE_NOOP("Studio", "Export source integrity is blocked"));return;}
    const auto sourceSha=selectedArtifact_.value("manifest_sha256").toString();
    if(source.isEmpty()||sourceSha.size()!=64){setError(QT_TRANSLATE_NOOP("Studio", "Open a verified export source first"));return;}
    invalidateExportPlan();exportPlanning_=true;const auto generation=exportGeneration_;const auto project=projectId_;const auto input=QJsonObject::fromVariantMap(parameters);
    call("plan_export",{{"project_id",project},{"source_artifact_id",source},{"parameters",input}},[this,generation,project,source,sourceSha,input](QJsonObject result){
        exportPlanning_=false;
        if(generation!=exportGeneration_||project!=projectId_||source!=selectedArtifactId()||sourceSha!=selectedArtifact_.value("manifest_sha256").toString()){emit exportPlanChanged();return;}
        if(result.value("source_artifact_id")!=source||result.value("source_manifest_sha256")!=sourceSha||!result.value("parameters").isObject()){emit exportPlanChanged();setError(QT_TRANSLATE_NOOP("Studio", "Export plan does not match the selected immutable source"));return;}
        exportPlan_=result.toVariantMap();exportParameters_=input;exportSource_=source;exportSourceSha_=sourceSha;
        emit exportPlanChanged();
    });emit exportPlanChanged();
}
void Controller::submitPlannedExport(const QString &source,const QVariantMap &parameters){
    if(!exportPlanReady()||source!=exportSource_||source!=selectedArtifactId()||exportSourceSha_!=selectedArtifact_.value("manifest_sha256").toString()||exportParameters_!=QJsonObject::fromVariantMap(parameters)){setError(QT_TRANSLATE_NOOP("Studio", "Review a fresh matching export plan before submitting"));return;}
    processArtifact("export_asset",source,exportPlan_.value("parameters").toMap());invalidateExportPlan();
}
void Controller::refresh(){
    call("list_projects",{},[this](QJsonObject r){projects_=arrayResult(r,"projects");});
    if(projectId_.isEmpty())return;
    const auto project=projectId_;
    call("list_jobs",{{"project_id",project},{"limit",100}},[this,project](QJsonObject r){if(project!=projectId_)return;
        jobs_=arrayResult(r,"jobs");
        QStringList completed;
        for(const auto &item:jobs_){
            const auto job=item.toMap();
            if(job["job_id"]==submittedScan_)submittedScan_.clear();
            if(job["job_id"]==submittedOperation_)submittedOperation_.clear();
            if(job["job_id"]==cancellingJob_ && job["state"]!="queued" && job["state"]!="running")cancellingJob_.clear();
            if(job["type"]=="import" && job["state"]!="queued" && job["state"]!="running") completed.append(job["job_id"].toString());
        }
        const auto revision=completed.join('/');
        if(revision!=importRevision_){importRevision_=revision;emit importedPhotosChanged();}});
    QJsonObject listParams{{"project_id",project}};
    if(optimizerHistorySupported_)listParams["include_imports"]=true;
    call("list_artifacts",listParams,[this,project](QJsonObject r){
        if(project!=projectId_)return;
        artifacts_.clear();
        for(const auto &value:r.value("artifacts").toArray())
            if(value.toObject().value("kind")!="photo_mask_set")artifacts_.append(value.toObject().toVariantMap());
        artifacts_.append(arrayResult(r,"older_imports"));
        for(const auto &value:artifacts_){const auto record=value.toMap();if(record.value("artifact_id").toString()!=selectedArtifactId())continue;
            const bool wasBlocked=selectedArtifact_.value("effective_usability").metaType()==QMetaType::fromType<bool>()&&!selectedArtifact_.value("effective_usability").toBool();
            if(record.contains("integrity"))selectedArtifact_["integrity"]=record["integrity"];
            if(record.contains("effective_usability"))selectedArtifact_["effective_usability"]=record["effective_usability"];
            if(!wasBlocked&&record.value("effective_usability").metaType()==QMetaType::fromType<bool>()&&!record["effective_usability"].toBool())emit artifactSelectionChanged();
        }
    });
}
void Controller::createNamedProject(const QString &name){
    try {createProject(newProjectPath(workspaceFolders_.projects,name.trimmed()),name.trimmed());}
    catch(const std::exception &e){setError(QString::fromUtf8(e.what()));}
}
void Controller::createProject(const QString &path,const QString &name){if(inflight_.contains("create_project"))return;const auto generation=++projectRequest_;call("create_project",{{"path",localPath(path)},{"name",name},{"idempotency_key",key()}},[this,generation](QJsonObject r){if(generation==projectRequest_)acceptProject(r);});}
void Controller::openProject(const QString &path){if(inflight_.contains("open_project"))return;
    if(!QFileInfo(QDir(localPath(path)).filePath("project.json")).isFile()){
        setError(QT_TRANSLATE_NOOP("Studio", "Choose an existing ObliqForge project. For a folder of images, create a project and use Add photos."));return;
    }
    const auto generation=++projectRequest_;call("open_project",{{"path",localPath(path)}},[this,generation](QJsonObject r){if(generation==projectRequest_)acceptProject(r);});}
void Controller::importPhotos(const QString &paths){
    if(!connected_ || projectId_.isEmpty()){setError(QT_TRANSLATE_NOOP("Studio", "Create or open a project before adding photos."));return;}
    if(importingPhotos())return;
    QStringList files;
    for(const auto &p:paths.split('\n',Qt::SkipEmptyParts))files<<localPath(p.trimmed());
    const auto project=projectId_;
    copyingPhotos_=true;error_.clear();emit changed();
    auto watcher=new QFutureWatcher<QPair<QStringList,QString>>(this);
    connect(watcher,&QFutureWatcherBase::finished,this,[this,watcher,project]{
        const auto [prepared,error]=watcher->result();
        copyingPhotos_=false;watcher->deleteLater();
        if(!error.isEmpty()){setError(error);return;}
        if(!connected_ || project!=projectId_){setError(QT_TRANSLATE_NOOP("Studio", "Project changed during photo intake. Select the photos in the intended project."));return;}
        call("import_photos",{{"project_id",project},{"paths",QJsonArray::fromStringList(prepared)},{"idempotency_key",key()}},
            [this,project](QJsonObject r){if(project==projectId_){selectedJob_=r["job_id"].toString();refresh();}});
        emit changed();
    });
    watcher->setFuture(QtConcurrent::run([files,folders=workspaceFolders_]() -> QPair<QStringList,QString> {
        try{return {preparePhotoSelection(files,folders),{}};}
        catch(const std::exception &e){return {{},QString::fromUtf8(e.what())};}
    }));
}
void Controller::importMesh(const QString &path) {
    if(!gameOptimizationAvailable()||projectId_.isEmpty()||submittingOperation())return;
    const auto project=projectId_;
    copyingMesh_=true;error_.clear();emit changed();
    auto watcher=new QFutureWatcher<QPair<QString,QString>>(this);
    connect(watcher,&QFutureWatcherBase::finished,this,[this,watcher,project] {
        const auto [prepared,error]=watcher->result();
        copyingMesh_=false;watcher->deleteLater();
        if(!error.isEmpty()){setError(error);return;}
        if(!connected_||project!=projectId_){
            setError(QT_TRANSLATE_NOOP("Studio", "Model import stopped. Reconnect and choose the file in the intended project."));
            return;
        }
        call("import_mesh",{{"project_id",project},{"path",prepared},{"idempotency_key",key()}},
            [this,project](QJsonObject result){
                if(project!=projectId_)return;
                const auto job=result["job_id"].toString();
                emit meshImportAccepted(project,job);
                acceptOperation(job);
            });
        emit changed();
    });
    watcher->setFuture(QtConcurrent::run([path=localPath(path),folders=workspaceFolders_]() -> QPair<QString,QString> {
        try {return {prepareMeshSelection(path,folders),{}};}
        catch(const std::exception &e) {return {{},QString::fromUtf8(e.what())};}
    }));
}
void Controller::optimizeGameAsset(const QString &source,const QString &profile,int textureSize,int triangleLimit,const QString &bakeDevice) {
    if(!gameOptimizationAvailable()||projectId_.isEmpty()||source.isEmpty()||submittingOperation())return;
    const auto project=projectId_;
    QJsonObject params{{"project_id",project},{"source_artifact_id",source},{"mesh_profile",profile},{"bake_device",bakeDevice},{"idempotency_key",key()}};
    if(textureSize)params["texture_size"]=textureSize;
    if(triangleLimit)params["triangle_limit"]=triangleLimit;
    call("optimize_game_asset",params,[this,project](QJsonObject result){if(project==projectId_)acceptOperation(result["job_id"].toString());});
    emit changed();
}
bool Controller::hasReferenceViews(const QVariantList &photos) const {
    QStringList names;
    for(const auto &photo:photos)names.append(photo.toMap()["name"].toString());
    const auto selection=selectReferenceViews(names);
    return selection.error.isEmpty() && (partialReferencesSupported_ || selection.indices.size()==8);
}
QVariantMap Controller::referenceAssignments(const QVariantList &photos) const {
    QStringList names;
    for(const auto &photo:photos)names.append(photo.toMap()["name"].toString());
    const auto selection=selectReferenceViews(names,true);
    QVariantList displaySlots;
    QString error=selection.error;
    int assigned=0;
    QStringList roles{"front","back","left","right","left_front","right_front","top","bottom"};
    if(selection.indices.contains("high_angle"))roles.append("high_angle");
    for(const QString &role:roles) {
        const auto index=selection.indices.value(role,-1);
        const auto photo=index>=0 ? photos[index].toMap() : QVariantMap{};
        auto issue=selection.issues.value(index);
        if(index>=0) {
            ++assigned;
            if(issue.isEmpty()&&qint64(photo.value("raw_width").toInt())*photo.value("raw_height").toInt()>16000000)
                issue=role+": reference images support up to 16 megapixels.";
            if(error.isEmpty())error=issue;
        }
        displaySlots.append(QVariantMap{{"role",role},{"photo",photo},{"issue",issue}});
    }
    for(auto i=selection.issues.cbegin();i!=selection.issues.cend();++i) {
        bool displayed=false;
        for(const auto &index:selection.indices)displayed|=index==i.key();
        if(!displayed)displaySlots.append(QVariantMap{{"photo",photos[i.key()]},{"issue",i.value()}});
    }
    const bool partial=selection.indices.size()!=8 || selection.indices.contains("high_angle");
    if(error.isEmpty() && partial && !partialReferencesSupported_)
        error=tr("The connected worker requires all eight reference views. Start the current worker to use a partial set.");
    return {{"slots",displaySlots},{"assigned",assigned},{"partial",partial},{"error",error}};
}
QUrl Controller::photoUrl(const QString &path) const {
    return path.isEmpty()?QUrl():QUrl::fromLocalFile(path);
}
QVariantMap Controller::studioLayout() const {
    if(runtime_.isEmpty()||!persistState_)return {};
    try {return objectFile(runtime_+"/studio-layout.json").toVariantMap();}catch(const std::exception &){return {};}
}
void Controller::saveStudioLayout(const QVariantMap &layout) {
    if(runtime_.isEmpty()||!persistState_)return;
    QSaveFile file(runtime_+"/studio-layout.json");
    if(file.open(QIODevice::WriteOnly)){
        file.write(QJsonDocument(QJsonObject::fromVariantMap(layout)).toJson(QJsonDocument::Compact));
        file.commit();
    }
}
bool Controller::submittingOperation() const {
    if(copyingMesh_||inflight_.contains("import_mesh")||inflight_.contains("optimize_game_asset"))return true;
    if(submittingScan()||importingPhotos()||!submittedOperation_.isEmpty()||inflight_.contains("verify_artifact"))return true;
    for(const auto &method:processingOperations)if(inflight_.contains(method))return true;
    return false;
}
void Controller::acceptOperation(const QString &job) {
    selectedJob_=job;submittedOperation_=job;refresh();
}
void Controller::showModelFiles() {
    if(selectedArtifactId().isEmpty()||selectedArtifact_.value("effective_usability",true)==false)return;
    const QFileInfo directory(selectedArtifact_["directory"].toString());
    const auto path=directory.isDir()?directory.canonicalFilePath():QString();
    if(path.isEmpty() || !QDesktopServices::openUrl(QUrl::fromLocalFile(path)))setError(QT_TRANSLATE_NOOP("Studio", "Could not open the model folder."));
}
void Controller::buildScanModel(const QString &profile,const QString &fixture,const QVariantMap &options) {
    if(!connected_ || projectId_.isEmpty() || profile.isEmpty() || !scanProfilesSupported_ || submittingScan())return;
    const auto project=projectId_;
    auto parameters=QJsonObject::fromVariantMap(options);
    parameters["profile"]=profile;
    parameters["fixture"]=fixture;
    parameters["project_id"]=project;
    parameters["idempotency_key"]=key();
    call("build_scan_model",parameters,[this,project](QJsonObject r) {
        if(project==projectId_){selectedJob_=r["job_id"].toString();submittedScan_=selectedJob_;emit scanAccepted(project,selectedJob_);refresh();}
    });
    emit changed();
}
void Controller::buildReferenceModel(const QVariantMap &options) {
    if(!connected_ || projectId_.isEmpty() || !referenceSupported_ || submittingScan())return;
    if(!options.isEmpty() && !referenceProfilesSupported_){setError(QT_TRANSLATE_NOOP("Studio", "The connected worker does not support mesh profiles."));return;}
    const auto project=projectId_;
    auto parameters=QJsonObject::fromVariantMap(options);
    parameters["project_id"]=project;
    parameters["idempotency_key"]=key();
    call("build_reference_model",parameters,[this,project](QJsonObject r) {
        if(project==projectId_){selectedJob_=r["job_id"].toString();submittedScan_=selectedJob_;emit scanAccepted(project,selectedJob_);refresh();}
    });
    emit changed();
}
void Controller::reconstruct(const QString &profile,const QString &fixture){
    if(!connected_ || projectId_.isEmpty()){setError(QT_TRANSLATE_NOOP("Studio", "Create or open a project before building a model."));return;}
    const auto project=projectId_;call("reconstruct",{{"project_id",project},{"profile",profile},{"fixture",fixture},{"idempotency_key",key()}},[this,project](QJsonObject r){if(project==projectId_){selectedJob_=r["job_id"].toString();submittedScan_=selectedJob_;emit scanAccepted(project,selectedJob_);refresh();}});emit changed();}
void Controller::reconstructMasked(const QString &profile,const QString &fixture,const QVariantMap &maskSet,const QString &maskMode){
    if(!connected_ || projectId_.isEmpty()){setError(QT_TRANSLATE_NOOP("Studio", "Create or open a project before building a model."));return;}
    
    if(maskMode!="full"&&maskMode!="unmasked"){setError(QT_TRANSLATE_NOOP("Studio", "Explicitly choose a published mask set or No user masks / validity only"));return;}
    if(maskMode=="full"&&(maskSet.value("artifact_id").toString().isEmpty()||maskSet.value("manifest_sha256").toString().size()!=64)){setError(QT_TRANSLATE_NOOP("Studio", "Choose an immutable mask version before reconstruction"));return;}
    const auto project=projectId_;QJsonObject parameters{{"project_id",project},{"profile",profile},{"fixture",fixture},{"mask_mode",maskMode},{"idempotency_key",key()}};
    if(maskMode=="full")parameters["mask_set"]=QJsonObject::fromVariantMap(maskSet);
    call("reconstruct",parameters,[this,project](QJsonObject r){if(project==projectId_){selectedJob_=r["job_id"].toString();submittedScan_=selectedJob_;refresh();}});
    emit changed();
}
void Controller::planReconstruction(const QString &profile,const QString &fixture,const QVariantMap &maskSet,const QString &maskMode){
    if(!connected_ || projectId_.isEmpty()){setError(QT_TRANSLATE_NOOP("Studio", "Create or open a project before building a model."));return;}
    
    if((profile=="cpu-masks-v1"||profile=="cuda-masks-v1")&&(maskMode!="full"&&maskMode!="unmasked")){setError(QT_TRANSLATE_NOOP("Studio", "Explicitly choose the mask mode before planning"));return;}
    const auto project=projectId_;QJsonObject parameters{{"project_id",project},{"profile",profile},{"fixture",fixture}};
    if(!maskMode.isEmpty()){parameters["mask_mode"]=maskMode;if(maskMode=="full")parameters["mask_set"]=QJsonObject::fromVariantMap(maskSet);}
    call("plan_pipeline",parameters,[this,project](QJsonObject result){if(project!=projectId_)return;pipelinePlan_=QString::fromUtf8(QJsonDocument(result).toJson(QJsonDocument::Indented));const auto masking=result.value("photo_masks").toObject();if(masking.contains("stage_support"))maskStageSupport_=masking.value("stage_support").toArray().toVariantList();if(masking.contains("camera_limits"))maskCameraLimits_=masking.value("camera_limits").toString();});
}
void Controller::refreshCapabilities(){call("get_capabilities",{},[this](QJsonObject result){acceptCapabilities(result);});}
void Controller::requestPhotoMasks(const QString &method,const QVariantMap &parameters){
    static const QSet<QString> methods{"list_photos","plan_mask_import","import_mask_set","edit_mask_set","list_mask_sets","mask_set_info","export_mask_set"};
    if(!methods.contains(method)||projectId_.isEmpty()){setError(QT_TRANSLATE_NOOP("Studio", "Choose a project and a supported photo-mask operation"));return;}
    const auto project=projectId_;const auto generation=projectRequest_;auto args=QJsonObject::fromVariantMap(parameters);args["project_id"]=project;
    if(method=="import_mask_set"||method=="edit_mask_set"||method=="export_mask_set")args["idempotency_key"]=key();
    call(method,args,[this,method,project,generation](QJsonObject result){if(project!=projectId_||generation!=projectRequest_)return;
        if(!result.value("job_id").toString().isEmpty()){selectedJob_=result.value("job_id").toString();refresh();}emit photoMasksReply(method,result);
    });
}
void Controller::cancelJob(const QString &job) {
    if(!connected_||projectId_.isEmpty()||job.isEmpty()||!cancellingJob_.isEmpty()||inflight_.contains("cancel_job"))return;
    const auto project=projectId_;
    call("cancel_job",{{"project_id",project},{"job_id",job}},[this,project](QJsonObject result) {
        if(project!=projectId_)return;
        for(auto &item:jobs_)if(item.toMap().value("job_id")==result.value("job_id").toVariant()){
            item=result.toVariantMap();break;
        }
        cancellingJob_.clear();refresh();
    });
    if(inflight_.contains("cancel_job")){cancellingJob_=job;emit changed();}
}
void Controller::selectJob(const QString &job){selectedJob_=job;logText_.clear();emit changed();readLogs();}
void Controller::readLogs(){
    if(selectedJob_.isEmpty())return;
    const auto project=projectId_,job=selectedJob_;
    call("job_logs",{{"project_id",project},{"job_id",job},{"offset",0},{"limit",32768}},[this,project,job](QJsonObject r){
        if(project!=projectId_||job!=selectedJob_){if(!selectedJob_.isEmpty())readLogs();return;}
        logText_=r["text"].toString();
        if(logText_.isEmpty())logText_=QString::fromUtf8(QJsonDocument(r).toJson(QJsonDocument::Indented));
    });
}
void Controller::openArtifact(const QString &artifact){
    if(artifact.isEmpty())return;
    if(inflight_.contains("artifact_info")&&requestedArtifact_==artifact)return;
    invalidateExportPlan();requestedArtifact_=artifact;const auto generation=++artifactRequest_;
    selectedArtifact_.clear();emit artifactSelectionChanged();
    if(inflight_.contains("artifact_info")){emit changed();return;}
    const auto project=projectId_;
    call("artifact_info",{{"project_id",project},{"artifact_id",artifact}},[this,project,generation,artifact](QJsonObject r){
        if(project==projectId_&&generation==artifactRequest_){
            initialArtifact_.clear();selectedArtifact_=r.toVariantMap();emit artifactReady(r);
        }else if(!projectId_.isEmpty()&&!requestedArtifact_.isEmpty()&&(project!=projectId_||requestedArtifact_!=artifact)){
            const auto desired=requestedArtifact_;QTimer::singleShot(0,this,[this,desired]{openArtifact(desired);});
        }
    });
    emit changed();
}
void Controller::clearArtifactSelection(){invalidateExportPlan();++artifactRequest_;requestedArtifact_.clear();initialArtifact_.clear();selectedArtifact_.clear();emit artifactSelectionChanged();emit changed();}
void Controller::processArtifact(const QString &operation,const QString &source,const QVariantMap &parameters){
    if(!processingOperations.contains(operation)||source.isEmpty()||projectId_.isEmpty()){setError(QT_TRANSLATE_NOOP("Studio", "Choose a source artifact and a supported processing operation"));return;}
    for(const auto &value:artifacts_){const auto record=value.toMap();if(record.value("artifact_id").toString()==source&&record.value("effective_usability").metaType()==QMetaType::fromType<bool>()&&!record["effective_usability"].toBool()){setError(QT_TRANSLATE_NOOP("Studio", "Source integrity is blocked; inspect its verification report"));return;}}
    const auto project=projectId_;
    call(operation,{{"project_id",project},{"source_artifact_id",source},{"parameters",QJsonObject::fromVariantMap(parameters)},{"idempotency_key",key()}},[this,project](QJsonObject r){
        if(project==projectId_)acceptOperation(r["job_id"].toString());
    });
    emit changed();
}
void Controller::verifyArtifact(const QString &artifact){
    if(artifact.isEmpty()||projectId_.isEmpty())return;const auto project=projectId_;
    call("verify_artifact",{{"project_id",project},{"artifact_id",artifact},{"idempotency_key",key()}},[this,project](QJsonObject result){
        if(project==projectId_)acceptOperation(result["job_id"].toString());
    });
    emit changed();
}
void Controller::readJobEvidence(const QString &job){
    if(job.isEmpty()||projectId_.isEmpty())return;
    const auto project=projectId_;
    call("job_status",{{"project_id",project},{"job_id",job}},[this,project,job](QJsonObject status){
        if(project!=projectId_)return;
        call("job_events",{{"project_id",project},{"job_id",job},{"after",0},{"limit",100}},[this,project,status](QJsonObject events){
            if(project==projectId_)emit jobEvidenceReady({{"status",status},{"events",events["events"]}});
        });
    });
}

void Controller::inspectBlenderLocation() {
    try {
        const auto preference=blenderSelection(runtime_);
        const auto path=preference["path"].toString();
        const auto config=readJson(blenderConfigPath_);
        blenderLocation_=blenderLocationInfo(config,path,preference).toVariantMap();
    } catch(const std::exception &e) {
        blenderLocation_={{"message",QString::fromUtf8(e.what())}};
    }
    if(connected_ && !blenderSettingsSupported_)
        blenderLocation_["message"]="The connected worker predates Blender settings. Start the worker supplied with this desktop.";
    emit blenderLocationChanged();
}
void Controller::chooseBlender(const QString &path) {
    try {
        check(hasRuntime(),"Open a local workspace to choose Blender");
        check(!connected_ || blenderSettingsSupported_,"The connected worker does not support Blender settings.");
        saveBlenderSelection(readJson(blenderConfigPath_),runtime_,localPath(path));
        inspectBlenderLocation();
        invalidateExportPlan();
        if(connected_) refreshCapabilities();
    } catch(const std::exception &e) {
        blenderLocation_["message"]=QString::fromUtf8(e.what());
        emit blenderLocationChanged();
    }
}
