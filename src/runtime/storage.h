#pragma once
#include "native_process.h"
#include "durable_io.h"
#include <QtSql>
#include <functional>
QString uuid();
QString jsonText(const QJsonObject &object);
QString jsonHash(const QJsonObject &object);
QSqlQuery query(QSqlDatabase db, const QString &sql, const QVariantList &values = {});
QJsonObject objectText(const QString &text);
class Database {
public:
    explicit Database(const QString &path);
    ~Database();
    QSqlDatabase db;
private:
    QString name;
};
QJsonObject treeHashes(const QString &directory, bool checkpoint = false);
void verifyTree(const QString &directory, const QJsonObject &files);
using IntegrityProgress = std::function<void(qsizetype done, qsizetype total, const QString &file)>;
QJsonObject copyTree(const QString &source, const QString &destination, const QJsonObject &files,
    const IntegrityProgress &progress = {});
QJsonObject inspectArtifactIntegrity(const QString &directory, const QJsonObject &publicationReceipt,
    const QString &publicationState, const IntegrityProgress &progress = {});
void initializeProject(QSqlDatabase db, const QString &id);
void event(QSqlDatabase db, const QString &type, const QString &jobId, const QJsonObject &payload = {});
QJsonObject getJob(QSqlDatabase db, const QString &id);
void storeJob(QSqlDatabase db, const QJsonObject &job);
QJsonObject artifactDescriptor(const QString &projectId, const QString &directory, bool verify = true);

