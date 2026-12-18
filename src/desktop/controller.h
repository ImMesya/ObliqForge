#pragma once
#include <QtCore>
#include <QWebSocket>
#include <functional>
#include <memory>
#include "worker_startup.h"
#include "workspace_files.h"

class Controller : public QObject {
    Q_OBJECT
    Q_PROPERTY(QVariantMap blenderLocation READ blenderLocation NOTIFY blenderLocationChanged)
    Q_PROPERTY(bool hasRuntime READ hasRuntime CONSTANT)
    Q_PROPERTY(QString startupStatus READ startupStatus NOTIFY changed)
    Q_PROPERTY(bool connected READ connected NOTIFY changed)
    Q_PROPERTY(QString error READ error NOTIFY changed)
    Q_PROPERTY(QString projectId READ projectId NOTIFY changed)
    Q_PROPERTY(QString projectStorage READ projectStorage NOTIFY changed)
    Q_PROPERTY(bool referenceModelsAvailable READ referenceModelsAvailable NOTIFY changed)
    Q_PROPERTY(bool referenceMeshProfilesAvailable READ referenceMeshProfilesAvailable NOTIFY changed)
    Q_PROPERTY(bool referenceCalibrationAvailable READ referenceCalibrationAvailable NOTIFY changed)
    Q_PROPERTY(bool scanMeshProfilesAvailable READ scanMeshProfilesAvailable NOTIFY changed)
    Q_PROPERTY(bool submittingScan READ submittingScan NOTIFY changed)
    Q_PROPERTY(bool importingPhotos READ importingPhotos NOTIFY changed)
    Q_PROPERTY(bool submittingOperation READ submittingOperation NOTIFY changed)
    Q_PROPERTY(QString cancellingJob READ cancellingJob NOTIFY changed)
    Q_PROPERTY(QVariantMap localTools READ localTools NOTIFY changed)
    Q_PROPERTY(QString projectPath READ projectPath NOTIFY changed)
    Q_PROPERTY(QString selectedJob READ selectedJob NOTIFY changed)
    Q_PROPERTY(QString logText READ logText NOTIFY changed)
    Q_PROPERTY(QVariantList projects READ projects NOTIFY changed)
    Q_PROPERTY(QVariantList jobs READ jobs NOTIFY changed)
    Q_PROPERTY(QVariantList artifacts READ artifacts NOTIFY changed)
    Q_PROPERTY(QVariantList profileDetails READ profileDetails NOTIFY changed)
    Q_PROPERTY(QStringList recommendedProfiles READ recommendedProfiles NOTIFY changed)
    Q_PROPERTY(QString portableCpuProfile READ portableCpuProfile NOTIFY changed)
    Q_PROPERTY(QVariantMap selectedArtifact READ selectedArtifact NOTIFY changed)
    Q_PROPERTY(QString selectedArtifactId READ selectedArtifactId NOTIFY changed)
    Q_PROPERTY(quint64 selectionRevision READ selectionRevision NOTIFY changed)
    Q_PROPERTY(bool processingAvailable READ processingAvailable NOTIFY changed)
    Q_PROPERTY(bool gameOptimizationAvailable READ gameOptimizationAvailable NOTIFY changed)
    Q_PROPERTY(bool cyclesHipSupported READ cyclesHipSupported NOTIFY changed)
    Q_PROPERTY(bool artifactPending READ artifactPending NOTIFY changed)
    Q_PROPERTY(QString maskTransferRoot READ maskTransferRoot NOTIFY changed)
    Q_PROPERTY(QString maskExportRoot READ maskExportRoot NOTIFY changed)
    Q_PROPERTY(QString pipelinePlan READ pipelinePlan NOTIFY changed)
    Q_PROPERTY(QVariantList maskStageSupport READ maskStageSupport NOTIFY changed)
    Q_PROPERTY(QString maskCameraLimits READ maskCameraLimits NOTIFY changed)
    Q_PROPERTY(QVariantList exportProfiles READ exportProfiles NOTIFY exportProfilesChanged)
    Q_PROPERTY(QVariantMap exportPlan READ exportPlan NOTIFY exportPlanChanged)
    Q_PROPERTY(bool exportPlanning READ exportPlanning NOTIFY exportPlanChanged)
    Q_PROPERTY(bool exportPlanReady READ exportPlanReady NOTIFY exportPlanChanged)
public:
    Controller(QString runtime,QString initialProject,QString initialArtifact,QObject *parent=nullptr);
    QVariantMap blenderLocation() const{return blenderLocation_;}
    QString blenderConfigPath() const{return blenderConfigPath_;}
    bool hasRuntime() const{return !runtime_.isEmpty();}
    Q_INVOKABLE void inspectBlenderLocation();
    Q_INVOKABLE void chooseBlender(const QString &path);
    void enableWorkerStartup();
    QString startupStatus() const{return startup_ ? startup_->status() : QString();}
    Q_INVOKABLE void retryConnection();
    bool connected() const{return connected_;}
    QString projectStorage() const{return workspaceFolders_.projects;}
    bool referenceModelsAvailable() const{return referenceSupported_;}
    bool referenceMeshProfilesAvailable() const{return referenceProfilesSupported_;}
    bool referenceCalibrationAvailable() const{return connected_&&referenceCalibrationSupported_;}
    bool scanMeshProfilesAvailable() const{return scanProfilesSupported_;}
    bool submittingScan() const{return inflight_.contains("build_scan_model") || inflight_.contains("build_reference_model") || inflight_.contains("reconstruct") || !submittedScan_.isEmpty();}
    bool importingPhotos() const{return copyingPhotos_ || inflight_.contains("import_photos");}
    bool submittingOperation() const;
    QString cancellingJob() const{return cancellingJob_;}
    QVariantMap localTools() const{return localTools_;}
    Q_INVOKABLE void createNamedProject(const QString &name);
    QString error() const{return error_;}
    QString projectId() const{return projectId_;}
    QString projectPath() const{return projectPath_;}
    QString selectedJob() const{return selectedJob_;}
    QString logText() const{return logText_;}
    QVariantList projects() const{return projects_;}
    QVariantList jobs() const{return jobs_;}
    QVariantList artifacts() const{return artifacts_;}
    QVariantList profileDetails() const{return profileDetails_;}
    QStringList recommendedProfiles() const{return recommendedProfiles_;}
    QString portableCpuProfile() const{return portableCpuProfile_;}
    QVariantMap selectedArtifact() const{return selectedArtifact_;}
    QString selectedArtifactId() const{return selectedArtifact_.value("artifact_id").toString();}
    quint64 selectionRevision() const{return artifactRequest_;}
    bool processingAvailable() const{return processingAvailable_;}
    bool gameOptimizationAvailable() const{return connected_&&gameOptimizationSupported_;}
    bool cyclesHipSupported() const{return connected_&&cyclesHipSupported_;}
    bool artifactPending() const{return selectedArtifact_.isEmpty()&&inflight_.contains("artifact_info");}
    QString maskTransferRoot() const{return maskTransferRoot_;}
    QString maskExportRoot() const{return maskExportRoot_;}
    QString pipelinePlan() const{return pipelinePlan_;}
    QVariantList maskStageSupport() const{return maskStageSupport_;}
    QString maskCameraLimits() const{return maskCameraLimits_;}
    QVariantList exportProfiles() const{return exportProfiles_;}
    QVariantMap exportPlan() const{return exportPlan_;}
    bool exportPlanning() const{return exportPlanning_;}
    bool exportPlanReady() const{return !exportPlan_.isEmpty()&&!exportPlanning_;}
    void setPersistState(bool enabled){persistState_=enabled;if(!enabled&&restoredProject_)initialProject_.clear();}
    Q_INVOKABLE void connectWorker();
    Q_INVOKABLE void refresh();
    Q_INVOKABLE void createProject(const QString &path,const QString &name);
    Q_INVOKABLE void openProject(const QString &path);
    Q_INVOKABLE void importPhotos(const QString &paths);
    Q_INVOKABLE void importMesh(const QString &path);
    Q_INVOKABLE void optimizeGameAsset(const QString &source,const QString &profile,int textureSize,int triangleLimit,const QString &bakeDevice);
    Q_INVOKABLE bool hasReferenceViews(const QVariantList &photos) const;
    Q_INVOKABLE QVariantMap referenceAssignments(const QVariantList &photos) const;
    Q_INVOKABLE QUrl photoUrl(const QString &path) const;
    Q_INVOKABLE QVariantMap studioLayout() const;
    Q_INVOKABLE void saveStudioLayout(const QVariantMap &layout);
    Q_INVOKABLE void buildReferenceModel(const QVariantMap &options);
    Q_INVOKABLE void buildScanModel(const QString &profile,const QString &fixture,const QVariantMap &options);
    Q_INVOKABLE void showModelFiles();
    Q_INVOKABLE void reconstruct(const QString &profile,const QString &fixture);
    Q_INVOKABLE void reconstructMasked(const QString &profile,const QString &fixture,const QVariantMap &maskSet,const QString &maskMode);
    Q_INVOKABLE void planReconstruction(const QString &profile,const QString &fixture,const QVariantMap &maskSet,const QString &maskMode);
    Q_INVOKABLE void requestPhotoMasks(const QString &method,const QVariantMap &parameters);
    Q_INVOKABLE void refreshCapabilities();
    Q_INVOKABLE void cancelJob(const QString &job);
    Q_INVOKABLE void selectJob(const QString &job);
    Q_INVOKABLE void readLogs();
    Q_INVOKABLE void openArtifact(const QString &artifact);
    Q_INVOKABLE void clearArtifactSelection();
    Q_INVOKABLE void verifyArtifact(const QString &artifact);
    Q_INVOKABLE void processArtifact(const QString &operation,const QString &source,const QVariantMap &parameters);
    Q_INVOKABLE void refreshExportProfiles();
    Q_INVOKABLE void invalidateExportPlan();
    Q_INVOKABLE void planExport(const QString &source,const QVariantMap &parameters);
    Q_INVOKABLE void submitPlannedExport(const QString &source,const QVariantMap &parameters);
    void readJobEvidence(const QString &job);
    QJsonObject diagnosticIdentity() const{return {{"project_id",projectId_},{"project_request",qint64(projectRequest_)},{"artifact_request",qint64(artifactRequest_)},{"requested_artifact",requestedArtifact_},{"selected_artifact",selectedArtifactId()},{"rpc_request_sequence",requestId_}};}
signals:
    void changed();
    void exportProfilesChanged();
    void blenderLocationChanged();
    void exportPlanChanged();
    void projectChanged();
    void importedPhotosChanged();
    void artifactReady(QJsonObject artifact);
    void artifactSelectionChanged();
    void rpcCompleted(QString method);
    void rpcFailed(QString method,QJsonObject error);
    void jobEvidenceReady(QJsonObject evidence);
    void scanAccepted(QString project,QString job);
    void meshImportAccepted(QString project,QString job);
    void photoMasksReply(QString method,QJsonObject result);
    void photoMasksFailed(QString method,QJsonObject error);
private:
    using Reply=std::function<void(QJsonObject)>;
    struct Pending {QString method;Reply reply;qint64 started;QString project;};
    void call(QString method,QJsonObject params,Reply reply={});
    void acceptProject(const QJsonObject &project);
    void acceptCapabilities(const QJsonObject &capabilities);
    void setError(QString error);
    void acceptOperation(const QString &job);
    QString key() const{return QUuid::createUuid().toString(QUuid::WithoutBraces);}
    std::unique_ptr<WorkerStartup> startup_;
    WorkspaceFolders workspaceFolders_;
    QString importRevision_,submittedScan_,submittedOperation_,cancellingJob_;
    bool copyingPhotos_=false;
    bool capabilitiesSeen_=false;
    QVariantMap blenderLocation_;
    QVariantMap localTools_;
    QString blenderConfigPath_;
    bool blenderSettingsSupported_=true;
    QString runtime_,initialProject_,initialArtifact_,projectId_,projectPath_,selectedJob_,logText_,error_;
    bool connected_=false,connecting_=false,persistState_=true,restoredProject_=false;
    QWebSocket *socket_=nullptr;
    QHash<qint64,Pending> pending_;
    QSet<QString> inflight_;
    qint64 requestId_=0;
    quint64 projectRequest_=0;
    QTimer timer_;
    QVariantList projects_,jobs_,artifacts_,profileDetails_;
    QStringList recommendedProfiles_;
    QString portableCpuProfile_;
    QVariantMap selectedArtifact_;
    QString requestedArtifact_;
    quint64 artifactRequest_=0;
    bool referenceSupported_=false;
    bool gameOptimizationSupported_=false;
    bool cyclesHipSupported_=false;
    bool optimizerHistorySupported_=false;
    bool copyingMesh_=false;
    bool referenceCalibrationSupported_=false;
    bool partialReferencesSupported_=false;
    bool referenceProfilesSupported_=false;
    bool scanProfilesSupported_=false;
    bool processingAvailable_=false;
    QString maskTransferRoot_,maskExportRoot_,pipelinePlan_,maskCameraLimits_;
    QVariantList maskStageSupport_;
    QVariantList exportProfiles_;
    QVariantMap exportPlan_;
    QJsonObject exportParameters_;
    QString exportSource_,exportSourceSha_;
    quint64 exportGeneration_=0;
    bool exportPlanning_=false;
};
