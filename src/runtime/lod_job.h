#pragma once
#include "job_runner.h"
QJsonObject normalizeLodParameters(const QJsonObject &parameters,int sourceTriangles);
QJsonObject lodCapabilities();
void validateLodSource(const QJsonObject &source);
void validateLodReferences(const QString &project,const QJsonObject &parameters,const QJsonObject &source,const QJsonObject &high);
void performLodJob(const QString &project,const QJsonObject &job,const QJsonObject &config,
    const QString &work,const std::shared_ptr<ProcessTree> &tree,JobOutcome &outcome);
