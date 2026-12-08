#pragma once
#include "storage.h"

QJsonObject latestArtifactIntegrity(QSqlDatabase db, const QString &artifactId);
void recordArtifactIntegrity(QSqlDatabase db, const QJsonObject &report, const QString &jobId = {});
QJsonObject verifyRegisteredIntegrity(const QString &project, const QString &artifactId,
    const QString &purpose, const IntegrityProgress &progress = {});
QJsonObject verifiedArtifactDescriptor(const QString &project, const QString &artifactId,
    const QString &purpose);
void publicationFaultPoint(const QJsonObject &config, const QString &project,
    const QString &jobId, const QString &point);
