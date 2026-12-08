#pragma once
#include "../qualification/run.h"
#include <atomic>
#include <memory>
class ProcessTree {
public:
    ProcessTree();
    ~ProcessTree();
    ProcessTree(const ProcessTree &) = delete;
    ProcessTree &operator=(const ProcessTree &) = delete;
    void requestCancel();
    bool cancelled() const;
    bool empty() const;
    QJsonArray processes() const;
    void stopAndWait();
    ProcessResult execute(const QString &exe, const QStringList &args, const QString &cwd,
        const QProcessEnvironment &environment, const QString &log, qint64 timeoutMs);
private:
#ifdef Q_OS_LINUX
    mutable QMutex processMutex;
    int processGroup = 0;
#else
    void *handle = nullptr;
#endif
    std::atomic_bool cancelFlag{false};
};
#ifdef Q_OS_WIN
QString currentUserSid();
#endif
void protectUserFile(const QString &path, bool directory);
QString canonicalAllowed(const QString &path, const QStringList &roots, bool existing = true);
void rejectReparsePath(const QString &path);

