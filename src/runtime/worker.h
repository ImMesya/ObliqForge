#pragma once
#include "job_runner.h"
#include <QWebSocketServer>
#include <QWebSocket>
#include <QtConcurrent>
#include <QFutureWatcher>
class Worker : public QObject {
    Q_OBJECT
public:
    Worker(QString configPath, QObject *parent = nullptr);
    ~Worker();
    void listen();
private:
    QJsonObject dispatch(const QString &method, const QJsonObject &params);
    QJsonObject openProject(const QString &path, bool recover = true);
    QString projectPath(const QString &id);
    QJsonObject enqueue(const QJsonObject &config,const QString &project,const QString &type,const QJsonObject &params,
        const QString &idempotencyKey,const QString &resumeFrom = {},const QString &profileSource = {});
    QJsonObject doctor(const QJsonObject &config);
    QJsonObject profileDetail(const QJsonObject &config,const QString &key);
    QJsonObject status(const QString &project,const QString &jobId);
    QJsonObject logs(const QString &project,const QJsonObject &params);
    void tick();
    void connection();
    void request(QWebSocket *socket,const QString &text);
    QString baseConfigPath;
    QJsonObject baseConfig;
    QString runtime;
    QString token;
    QStringList readRoots, writeRoots;
    QWebSocketServer server;
    std::unique_ptr<QLockFile> runtimeLock;
#ifdef Q_OS_WIN
    void *userMutex = nullptr;
#else
    std::unique_ptr<QLockFile> userLock;
#endif
    QMutex mutex;
    QHash<QString,QString> projects;
    QHash<QString,std::shared_ptr<QLockFile>> projectLocks;
    QString activeProject, activeJob;
    std::shared_ptr<ProcessTree> activeTree;
    QFutureWatcher<JobOutcome> *activeWatcher = nullptr;
    std::atomic_int inFlight{0};
};

