#pragma once
#include "job_runner.h"

QJsonObject scanProcessingBinding(const QJsonObject &base);

void performScanModelJob(const QString &project, const QJsonObject &job, const QJsonObject &config,
    const std::shared_ptr<ProcessTree> &tree, JobOutcome &outcome);
