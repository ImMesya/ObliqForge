#pragma once
#include "lod_bundle.h"
#include <QQuickItem>
#include <QQuickWindow>
#include <atomic>
#include <memory>

class LodView : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool hasSet READ hasSet NOTIFY changed)
    Q_PROPERTY(bool loading READ loading NOTIFY changed)
    Q_PROPERTY(bool ready READ ready NOTIFY changed)
    Q_PROPERTY(QString error READ error NOTIFY changed)
    Q_PROPERTY(QString statistics READ statistics NOTIFY changed)
    Q_PROPERTY(QVariantList levels READ levels NOTIFY changed)
    Q_PROPERTY(QVariantList residentParts READ residentParts NOTIFY changed)
    Q_PROPERTY(Viewer* activeViewer READ activeViewer NOTIFY changed)
    Q_PROPERTY(int currentLevel READ currentLevel NOTIFY changed)
    Q_PROPERTY(bool autoMode READ autoMode WRITE setAutoMode NOTIFY changed)
    Q_PROPERTY(double screenHeight READ screenHeight NOTIFY changed)
    Q_PROPERTY(qint64 residentBytes READ residentBytes NOTIFY changed)
    Q_PROPERTY(QString directory READ directory NOTIFY changed)
public:
    explicit LodView(Viewer &camera,QObject *parent=nullptr);
    ~LodView();
    bool hasSet() const{return !metadata_.isEmpty();}
    bool loading() const{return loading_;}
    bool ready() const{return ready_;}
    QString error() const{return error_;}
    QString statistics() const;
    QVariantList levels() const{return metadata_["levels"].toArray().toVariantList();}
    QVariantList residentParts() const{return parts_;}
    Viewer *activeViewer() const{return ready_&&current_>=0&&current_<views_.size()?views_[current_]:nullptr;}
    int currentLevel() const{return ready_?current_:-1;}
    bool autoMode() const{return auto_;}
    double screenHeight() const{return projection_.height;}
    qint64 residentBytes() const{return bytes_;}
    QString directory() const{return directory_;}
    void openRegistered(const QJsonObject &artifact);
    Q_INVOKABLE void openPortable(const QString &path);
    Q_INVOKABLE void clear();
    Q_INVOKABLE void selectLevel(int level);
    Q_INVOKABLE void setAutoMode(bool enabled);
    Q_INVOKABLE void setSwitching(const QVariantList &thresholds,double hysteresis);
    Q_INVOKABLE void attachViewport(QQuickItem *viewport);
    QJsonObject evidence() const;
signals:
    void changed();
    void loaded();
    void staleLoadDiscarded();
    void switched(int index);
private:
    void request(QString path,QJsonObject registered);
    void startPending();
    void fail(const QString &error);
    void updateSelection();
    void attachWindow(QQuickWindow *window);
    void renderFrameEnded();
    void pump();
    void gpuCompleted(quint64 generation);
    struct Gpu;
    std::unique_ptr<Gpu> gpu_;
    Viewer &camera_;
    QList<Viewer*> views_;
    QVariantList parts_;
    QJsonObject metadata_,hashes_,registered_,queuedRegistered_;
    QJsonObject lastFailure_;
    QVector3D minimum_,maximum_;
    QString directory_,error_,queuedPath_,unitDescription_;
    QList<double> thresholds_;
    double hysteresis_=0.05;
    LodProjection projection_;
    bool loading_=false,ready_=false,auto_=false;
    int current_=-1;
    qint64 bytes_=0;
    quint64 generation_=0,completedGpuGeneration_=0,discarded_=0;
    std::atomic<quint64> armedGeneration_{0};
    std::atomic<bool> completionQueued_{false};
    std::atomic<quint64> renderedFrames_{0};
    quint64 windowBindings_=0;
    QFutureWatcher<LodBundleData> *watcher_=nullptr;
    QPointer<QQuickWindow> window_;
    QPointer<QQuickItem> viewport_;
    QTimer timer_;
    QElapsedTimer preparationClock_;
};
