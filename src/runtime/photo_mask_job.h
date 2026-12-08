#pragma once
#include "job_runner.h"

QJsonObject photoMaskCapabilities(const QJsonObject &config);
void validatePhotoMaskRequestJson(const QByteArray &bytes);
QJsonObject listPhotoRecords(const QString &project,int offset,int limit);
QJsonObject listPhotoMaskSets(const QString &project,int offset,int limit);
QJsonObject photoMaskSetInfo(const QString &project,const QString &id,int offset,int limit);
QJsonObject planPhotoMaskImport(const QString &project,const QJsonObject &params,const QJsonObject &config);
bool isPhotoMaskOperation(const QString &operation);
QJsonObject normalizePhotoMaskOperation(const QString &operation,const QString &project,const QJsonObject &params,const QJsonObject &config);
void performPhotoMaskJob(const QString &project,const QJsonObject &job,const QJsonObject &config,
    const QString &work,const std::shared_ptr<ProcessTree> &tree,JobOutcome &outcome);
QJsonObject pinPhotoMaskInputs(const QString &project,const QJsonObject &maskReference,const QString &mode);
QJsonObject stagePhotoMaskInputs(const QString &project,const QJsonObject &pinned,const QString &maskDirectory);
QJsonObject photoMetadata(const QString &project,const QJsonObject &photo);
