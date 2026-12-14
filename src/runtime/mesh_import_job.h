#pragma once
#include "job_runner.h"

QJsonObject meshImportOptions(const QString &path, const QStringList &readRoots);
QJsonObject snapshotMesh(const QJsonObject &options, const QString &directory, qint64 reserve);
QJsonObject gameProcessingBinding(const QJsonObject &config);
void performMeshImport(const QString &project, const QJsonObject &job, const QString &work,
    const std::shared_ptr<ProcessTree> &tree, JobOutcome &outcome);
