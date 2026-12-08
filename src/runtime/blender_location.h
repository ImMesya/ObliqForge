#pragma once
#include <QJsonObject>

QString blenderPreferencePath(const QString &runtime);
QString selectedBlender(const QString &runtime);
QJsonObject referenceBlender(const QJsonObject &config);
QJsonObject blenderLocationInfo(const QJsonObject &config, const QString &selection);
void saveBlenderSelection(const QJsonObject &config, const QString &runtime, const QString &selection);
QJsonObject configWithBlenderLocation(const QJsonObject &base, const QString &runtime, const QString &selection);
