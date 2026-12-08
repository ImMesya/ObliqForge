#pragma once
#include <QtCore>
#include <QQuaternion>
#include <QVector3D>
#include "viewer.h"

struct LodBundleData {
    QJsonObject metadata, hashes;
    QList<QJsonObject> descriptors;
    QList<ViewerSceneData> scenes;
    QVector3D minimum, maximum;
    QString directory, manifestHash, error;
    qint64 plannedResidentBytes=0;
};

LodBundleData loadLodBundle(const QString &path,const QJsonObject &registered={});
constexpr qint64 LodResidentLimit=512ll*1024*1024;

struct LodProjection {
    double height=0;
    bool valid=false, nearIntersection=false, behind=false;
};
LodProjection projectedSourceHeight(const QVector3D &minimum,const QVector3D &maximum,
    const QVector3D &camera,const QQuaternion &rotation,double nearPlane,
    bool orthographic,double orthographicHeight,double verticalFieldOfView=45);
int selectLod(double height,const QList<double> &thresholds,double hysteresis,int current);
