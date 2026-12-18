#pragma once
#include <QtCore>
#include <QQuaternion>
#include <QVector3D>
#include <QImage>
#include <QColor>
#include <QQuick3DGeometry>
#include <QQuick3DTextureData>
#include <cmath>

struct ViewerPartData {
    QString name;
    QByteArray vertices;
    QImage texture;
    QImage normalMap,aoMap;
    bool packedOrm=false;
    float roughness=0.8f,metallic=0;
    QColor diffuse{Qt::white};
    QVector3D minimum, maximum;
};
struct ViewerSceneData {
    QList<ViewerPartData> parts;
    QVector3D minimum, maximum, up{0,1,0}, direction{0,0,1};
    qint64 vertices=0, triangles=0;
    QString error,artifactId;
    QString kind="master",qualityStatus;
    QString unitDescription="scale unknown";
    QString identityScope;
    bool hasFinalMaterial=false;
    QUrl uvPreview;
    QByteArray nativeEdges;
    QJsonObject nativeTopology;
};
ViewerSceneData loadViewerScene(const QJsonObject &artifact);
QJsonObject viewerArtifactHashes(const QJsonObject &artifact);

class Viewer : public QObject {
    Q_OBJECT
    Q_PROPERTY(QVariantList parts READ parts NOTIFY changed)
    Q_PROPERTY(bool loading READ loading NOTIFY changed)
    Q_PROPERTY(QString error READ error NOTIFY changed)
    Q_PROPERTY(QString statistics READ statistics NOTIFY changed)
    Q_PROPERTY(QVector3D cameraPosition READ cameraPosition NOTIFY cameraChanged)
    Q_PROPERTY(QQuaternion cameraRotation READ cameraRotation NOTIFY cameraChanged)
    Q_PROPERTY(float radius READ radius NOTIFY cameraChanged)
    Q_PROPERTY(bool hasNormalMap READ hasNormalMap NOTIFY changed)
    Q_PROPERTY(bool hasFinalMaterial READ hasFinalMaterial NOTIFY changed)
    Q_PROPERTY(bool hasAoMap READ hasAoMap NOTIFY changed)
    Q_PROPERTY(QUrl uvPreview READ uvPreview NOTIFY changed)
    Q_PROPERTY(bool holdCamera READ holdCamera WRITE setHoldCamera NOTIFY cameraHoldChanged)
    Q_PROPERTY(QQuick3DGeometry* nativeWireGeometry READ nativeWireGeometry NOTIFY changed)
    Q_PROPERTY(qint64 nativeEdgeCount READ nativeEdgeCount NOTIFY changed)
    Q_PROPERTY(bool orthographic READ orthographic WRITE setOrthographic NOTIFY cameraChanged)
    Q_PROPERTY(float orthographicHeight READ orthographicHeight NOTIFY cameraChanged)
    Q_PROPERTY(QVector3D gridCenter READ gridCenter NOTIFY cameraChanged)
    Q_PROPERTY(QQuaternion gridRotation READ gridRotation NOTIFY cameraChanged)
public:
    explicit Viewer(QObject *parent=nullptr);
    QVariantList parts() const { return parts_; }
    bool loading() const { return loading_; }
    QString error() const { return error_; }
    QString statistics() const { return statistics_; }
    QVector3D cameraPosition() const { return cameraPosition_; }
    QQuaternion cameraRotation() const { return cameraRotation_; }
    float radius() const { return radius_; }
    bool hasNormalMap() const{return hasNormalMap_;}
    bool hasFinalMaterial() const{return hasFinalMaterial_;}
    bool hasAoMap() const{return hasAoMap_;}
    QUrl uvPreview() const{return uvPreview_;}
    bool holdCamera() const{return holdCamera_;}
    QQuick3DGeometry *nativeWireGeometry() const{return nativeWireGeometry_;}
    qint64 nativeEdgeCount() const{return nativeEdgeCount_;}
    void setHoldCamera(bool hold){if(holdCamera_!=hold){holdCamera_=hold;emit cameraHoldChanged();}}
    void resetProject(){setHoldCamera(false);cameraInitialized_=false;clear();}
    void load(const QJsonObject &artifact);
    void setPreparedScene(const ViewerSceneData &scene);
    void initializeSharedCamera(const ViewerSceneData &scene);
    bool orthographic() const{return orthographic_;}
    float orthographicHeight() const{return orthographicHeight_;}
    QVector3D gridCenter() const;
    QQuaternion gridRotation() const{return QQuaternion::rotationTo({0,0,1},up_);}
    void setOrthographic(bool enabled);
    qint64 residentBytes() const;
    void clear();
    void setDiagnosticsEnabled(bool enabled){diagnosticsEnabled_=enabled;}
    quint64 generation() const{return generation_;}
    quint64 appliedGeneration() const{return appliedGeneration_;}
    QString loadedArtifactId() const{return loadedArtifactId_;}
    QJsonObject diagnosticSnapshot() const;
    QJsonObject diagnosticResourceSync() const;
    Q_INVOKABLE void fit();
    Q_INVOKABLE void setAspect(float aspect){if(std::isfinite(aspect)&&aspect>0.1f)aspect_=aspect;}
    Q_INVOKABLE void orbit(float dx,float dy);
    Q_INVOKABLE void pan(float dx,float dy,float height);
    Q_INVOKABLE void zoom(float delta);
signals:
    void changed();
    void cameraChanged();
    void loaded();
    void staleLoadDiscarded();
    void cameraHoldChanged();
    void diagnosticLoadEvent(QJsonObject event);
private:
    void applyScene(const ViewerSceneData &scene,quint64 generation);
    void updateCamera();
    QVariantList parts_;
    QList<QObject*> objects_;
    bool loading_=false;
    bool hasNormalMap_=false,hasAoMap_=false,hasFinalMaterial_=false;
    bool holdCamera_=false,cameraInitialized_=false;
    QUrl uvPreview_;
    QQuick3DGeometry *nativeWireGeometry_=nullptr;
    qint64 nativeEdgeCount_=0;
    QString error_,statistics_;
    QVector3D center_,target_,minimum_,maximum_,up_{0,1,0},front_{0,0,1},cameraPosition_;
    QQuaternion cameraRotation_;
    float radius_=1,distance_=3,yaw_=0,pitch_=12,initialPitch_=12,aspect_=1.5f;
    quint64 generation_=0;
    quint64 appliedGeneration_=0;
    QString loadedArtifactId_;
    bool diagnosticsEnabled_=false;
    bool orthographic_=false;
    float orthographicHeight_=2;
};
