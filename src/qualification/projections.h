#pragma once
#include "run.h"

QJsonObject compareProjections(const QDir &originalSparse, const QDir &exportedSparse,
                               const QDir &undistortedImages);
QJsonObject verifyProjections(Run &run, const QDir &undistorted, const QString &scenePath);
