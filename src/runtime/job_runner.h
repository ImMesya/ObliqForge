#pragma once
#include "storage.h"
#include "../qualification/pipeline.h"
struct JobOutcome {
    QString state;
    QString error;
    QJsonObject result;
};
JobOutcome performJob(const QString &projectPath, const QJsonObject &job, const QJsonObject &config,
    const std::shared_ptr<ProcessTree> &tree);
void recoverProject(const QString &projectPath, QSqlDatabase db, const QJsonObject &config);
QString writeRunCheckpoint(const QString &sourceDirectory,const QString &jobDirectory,const QString &phase,
    const QString &key,const QJsonObject &job,const QString &stage,const QJsonObject &report,
    const std::shared_ptr<ProcessTree> &tree);
QJsonObject restoreMaskDepthEvidence(const QString &project,const QJsonObject &cached,const QString &folder,
    const QString &shared,const QJsonObject &config,const std::shared_ptr<ProcessTree> &tree);

