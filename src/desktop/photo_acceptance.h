#pragma once
#include <QObject>
#include <QString>
#include <memory>
class Controller;
class PhotoWorkspace;
class QQmlApplicationEngine;
struct PhotoAcceptanceOptions {QString directory;int timeoutSeconds=240;};
std::unique_ptr<QObject> beginPhotoAcceptance(Controller &,PhotoWorkspace &,QQmlApplicationEngine &,PhotoAcceptanceOptions);
