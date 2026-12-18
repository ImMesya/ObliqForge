#pragma once
#include "job_runner.h"
bool isAssetOperation(const QString &operation);
QStringList assetOperations();
QStringList bakeDevicePolicies();
QJsonObject normalizeAssetParameters(const QString &operation,const QJsonObject &parameters,bool lodStage=false);
QJsonObject registeredArtifact(const QString &project,const QString &artifactId);
QJsonObject processingCapabilities();
void performAssetJob(const QString &project,const QJsonObject &job,const QJsonObject &config,
    const QString &work,const std::shared_ptr<ProcessTree> &tree,JobOutcome &outcome);
void verifyProcessingBinding(const QJsonObject &binding);
