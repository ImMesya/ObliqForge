#pragma once
#include "run.h"
void prepare(Run &run, const QDir &photos, bool buddha,const QJsonObject &photoMasks={});
void reconstruct(Run &run, const QDir &shared, const QString &mode);
