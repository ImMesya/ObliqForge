#pragma once
#include "job_runner.h"

QJsonObject bindReferenceViews(Database &database, const QJsonObject &config, const QString &jobDirectory,
    const QJsonObject &previous);
void buildReferenceModel(const QString &project, const QJsonObject &job, const QString &work,
    const std::shared_ptr<ProcessTree> &tree, JobOutcome &outcome);
void publishMaster(Database &database, const QString &project, const QJsonObject &job, const QString &source,
    QJsonObject manifest, QJsonObject result, const std::shared_ptr<ProcessTree> &tree, JobOutcome &outcome);
