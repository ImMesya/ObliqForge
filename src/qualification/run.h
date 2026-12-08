#pragma once
#include <QtCore>
#include <stdexcept>
#include <functional>

struct ProcessResult {
    int exitCode = -1;
    bool normalExit = false;
    bool timedOut = false;
    bool cancelled = false;
    QJsonObject identity;
};

void check(bool ok, const QString &reason);
QString sha256(const QString &path);
QJsonObject readJson(const QString &path);
void writeJson(const QString &path, const QJsonObject &obj);
QString nowUtc();
class PipelineFailure : public std::runtime_error {
public:
    PipelineFailure(QString failureCode, const QString &message) : std::runtime_error(message.toStdString()),code(std::move(failureCode)) {}
    QString code;
};
class Run {
public:
    Run(QString directory, const QString &profilePath, const QString &operation);
    QString execute(const QString &stage, const QString &tool, const QStringList &args);
    void finish(const QString &state, const QString &error = {});
    void save() const;
    void checkpoint(const QString &stage);
    void restore(const QJsonObject &snapshot);
    bool reused(const QString &stage) const;
    bool hasCachedStage(const QString &stage) const;
    std::function<ProcessResult(const QString &, const QStringList &, const QString &,
        const QProcessEnvironment &, const QString &, qint64)> processExecutor;
    std::function<void(const QJsonObject &)> observer;
    std::function<void(const QString &, const QJsonObject &)> checkpointWriter;
    QString cacheRoot;
    QDir dir;
    QJsonObject report;
    QJsonObject profile;
private:
    QJsonArray stages;
    QJsonArray cachedStages;
    QElapsedTimer timer;
    qint64 limitMs;
};
