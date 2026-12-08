#pragma once
#include <QQuickPaintedItem>
#include <QFutureWatcher>
#include <QImage>
#include <QJsonObject>
#include <QVariantMap>
#include <QtQml/qqmlregistration.h>

// View coordinates are Qt logical pixels. Device pixel ratio is intentionally
// absent from this transform: QQuickPaintedItem handles backing-store scaling.
struct MaskViewport {
    QSizeF viewport;
    QSize image;
    double zoom = 1.;
    QPointF pan;
    double scale() const;
    QPointF origin() const;
    QPointF imagePoint(QPointF viewPoint) const;
    QPointF viewPoint(QPointF imagePoint) const;
};

class MaskCanvas : public QQuickPaintedItem {
    Q_OBJECT
    QML_ELEMENT
    Q_PROPERTY(QString imageId READ imageId NOTIFY changed)
    Q_PROPERTY(QSize imageSize READ imageSize NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(bool dirty READ dirty NOTIFY changed)
    Q_PROPERTY(QString error READ error NOTIFY changed)
    Q_PROPERTY(bool canUndo READ canUndo NOTIFY changed)
    Q_PROPERTY(bool canRedo READ canRedo NOTIFY changed)
    Q_PROPERTY(bool overlayVisible READ overlayVisible WRITE setOverlayVisible NOTIFY changed)
    Q_PROPERTY(QString tool READ tool WRITE setTool NOTIFY changed)
    Q_PROPERTY(QString mode READ mode WRITE setMode NOTIFY changed)
    Q_PROPERTY(double radiusPx READ radiusPx WRITE setRadiusPx NOTIFY changed)
    Q_PROPERTY(double zoomFactor READ zoomFactor NOTIFY changed)
    Q_PROPERTY(int polygonCount READ polygonCount NOTIFY changed)
public:
    explicit MaskCanvas(QQuickItem *parent=nullptr);
    ~MaskCanvas() override;
    QString imageId() const{return imageId_;}
    QSize imageSize() const{return photo_.size();}
    bool busy() const{return loading_||saving_;}
    bool dirty() const{return revision_!=cleanRevision_;}
    QString error() const{return error_;}
    bool canUndo() const{return !busy()&&!undo_.isEmpty();}
    bool canRedo() const{return !busy()&&!redo_.isEmpty();}
    bool overlayVisible() const{return overlay_;}
    QString tool() const{return tool_;}
    QString mode() const{return mode_;}
    double radiusPx() const{return radius_;}
    double zoomFactor() const{return zoom_;}
    int polygonCount() const{return polygon_.size();}
    void setOverlayVisible(bool value);
    void setTool(const QString &value);
    void setMode(const QString &value);
    void setRadiusPx(double value);
    void paint(QPainter *painter) override;
    Q_INVOKABLE bool loadPhoto(const QVariantMap &photo,const QString &maskPath,const QString &maskSha,bool explicitlyUnmasked);
    Q_INVOKABLE void clear(bool discardDraft=false);
    Q_INVOKABLE void fit();
    Q_INVOKABLE void zoomAt(double factor,double x,double y);
    Q_INVOKABLE void panBy(double x,double y);
    Q_INVOKABLE QPointF imagePoint(double x,double y) const;
    Q_INVOKABLE QPointF viewPoint(double x,double y) const;
    Q_INVOKABLE bool edit(const QVariantMap &parameters);
    Q_INVOKABLE void undo();
    Q_INVOKABLE void redo();
    Q_INVOKABLE void resetMask();
    Q_INVOKABLE void invertMask();
    Q_INVOKABLE void addPolygonPoint(double x,double y);
    Q_INVOKABLE bool fillPolygon();
    Q_INVOKABLE void cancelPolygon();
    Q_INVOKABLE bool saveDraft(const QString &transferRoot);
    QJsonObject diagnostics() const;
    // The same validated replacement is used by asynchronous decoding and CPU tests.
    bool setImages(const QString &imageId,QImage photo,QImage mask,QString *error=nullptr);
    const QImage &maskImage() const{return mask_;}
signals:
    void changed();
    void loaded();
    void draftSaved(QVariantMap descriptor);
protected:
    void geometryChange(const QRectF &newGeometry,const QRectF &oldGeometry) override;
    void mousePressEvent(QMouseEvent *event) override;
    void mouseMoveEvent(QMouseEvent *event) override;
    void mouseReleaseEvent(QMouseEvent *event) override;
    void wheelEvent(QWheelEvent *event) override;
private:
    struct Snapshot {QImage mask;quint64 revision;};
    struct Decoded {QString id,error;QImage photo,mask;};
    struct Saved {QString error;QVariantMap descriptor;quint64 revision=0;};
    MaskViewport viewport() const;
    void refreshOverlay();
    void notify();
    void trimHistory();
    void setError(const QString &message);
    QPointF clippedImagePoint(QPointF point) const;
    QImage photo_,mask_,overlayImage_;
    QString imageId_,error_,tool_="brush",mode_="exclude";
    double radius_=20,zoom_=1;
    QPointF pan_,previousPointer_;
    bool overlay_=true,loading_=false,saving_=false,dragPan_=false,strokeActive_=false;
    QVector<QPointF> stroke_,polygon_;
    QVector<Snapshot> undo_,redo_;
    quint64 generation_=0,revision_=0,cleanRevision_=0,nextRevision_=0;
    qint64 discardedLoads_=0;
    QFutureWatcher<Decoded> *loader_=nullptr;
    QFutureWatcher<Saved> *saver_=nullptr;
};
