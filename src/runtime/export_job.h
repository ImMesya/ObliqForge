#pragma once
#include "job_runner.h"

bool isFbxExport(const QString &operation,const QJsonObject &parameters);
QJsonObject prefixFbxDisplay(QJsonObject display,const QString &prefix);
QJsonObject normalizeFbxParameters(const QJsonObject &parameters);
void verifyExportBinding(const QJsonObject &binding);
QJsonObject exportProfiles(const QJsonObject &config);
QJsonObject planExport(const QString &project,const QJsonObject &source,
    const QJsonObject &parameters,const QJsonObject &config);
void performFbxJob(const QString &project,const QJsonObject &job,const QJsonObject &config,
    const QString &work,const std::shared_ptr<ProcessTree> &tree,JobOutcome &outcome);
