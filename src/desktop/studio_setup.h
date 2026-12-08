#pragma once
#include <QFutureWatcher>
#include <QUrl>
#include <atomic>

class StudioSetup final : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool showOnLaunch READ showOnLaunch NOTIFY changed)
    Q_PROPERTY(bool downloadAvailable READ downloadAvailable NOTIFY availabilityChanged)
    Q_PROPERTY(QString version READ version CONSTANT)
    Q_PROPERTY(int downloadMiB READ downloadMiB CONSTANT)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(QString phase READ phase NOTIFY changed)
    Q_PROPERTY(double progress READ progress NOTIFY changed)
    Q_PROPERTY(QString error READ error NOTIFY changed)
public:
    StudioSetup(QString runtime, bool interactive);
    ~StudioSetup() override;
    bool showOnLaunch() const { return firstRun_; }
    bool downloadAvailable() const;
    QString version() const;
    int downloadMiB() const;
    bool busy() const { return busy_; }
    QString phase() const { return phase_; }
    double progress() const { return progress_; }
    QString error() const { return error_; }
    void setConfigPath(const QString &path);
    void reportError(const QString &message);
    Q_INVOKABLE void installBlender();
    Q_INVOKABLE void importArchive(const QUrl &archive);
    Q_INVOKABLE void cancelInstall();
    Q_INVOKABLE void startWorker();
    Q_INVOKABLE void openRunningWorkspace();
    static QString runningWorkspace();
    Q_INVOKABLE void finishGuide();
signals:
    void changed();
    void availabilityChanged();
    void workerStartRequested();
    void openWorkspaceRequested(const QString &runtime);
    void installed();
private:
    void start(const QString &localArchive);
    void updateProgress(const QString &phase, double value);
    QString runtime_, configPath_, phase_ = "idle", error_;
    bool firstRun_, busy_ = false;
    bool locating_ = false;
    double progress_ = -1;
    std::atomic_bool cancel_{false};
    QFutureWatcher<QString> watcher_;
};
