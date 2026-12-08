#pragma once
#include "run.h"

QJsonObject effectiveRoiParameters(const QJsonObject &profile);
QJsonObject profileIdentity(const QJsonObject &profile);
QStringList roiArguments(const QJsonObject &profile, const QString &tool);
bool roiDisabled(const QJsonObject &profile);

