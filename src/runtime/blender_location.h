#pragma once
#include <QJsonObject>

QString blenderPreferencePath(const QString &runtime);
QJsonObject blenderSelection(const QString &runtime);
QString selectedBlender(const QString &runtime);
QJsonObject referenceBlender(const QJsonObject &config);
QJsonObject bundledMeshProcessing(const QJsonObject &blender);
QJsonObject blenderLocationInfo(const QJsonObject &config, const QString &selection, const QJsonObject &preference = {});
void saveBlenderSelection(const QJsonObject &config, const QString &runtime, const QString &selection);
QJsonObject configWithBlenderLocation(const QJsonObject &base, const QString &runtime, const QJsonObject &selection);
