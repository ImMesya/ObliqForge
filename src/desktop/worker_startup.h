#pragma once
#include <QLockFile>
#include <QString>

// The worker stays detached when a window closes. This object only observes it.
class WorkerStartup {
public:
    explicit WorkerStartup(const QString &runtime);
    ~WorkerStartup();
    void update();
    void connected();
    void retry();
    const QString &status() const { return status_; }
    const QString &error() const { return error_; }
private:
    void fail(const QString &message);
    QString runtime_, status_, error_, log_;
    QLockFile launchLock_;
#ifdef Q_OS_WIN
    void *child_=nullptr;
#else
    int child_=-1;
#endif
    bool launched_=false;
};
