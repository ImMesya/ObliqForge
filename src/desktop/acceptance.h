#pragma once
#include <QtCore>
#include <memory>
class Controller;
class Viewer;
class QQmlApplicationEngine;
struct DesktopAcceptanceOptions {
    QString directory,project,switchProject,artifact,variant;
    int timeoutSeconds=180;
    bool materialSmoke=false;
    QString comparisonArtifact;
    QString remeshSource;
    int remeshFaces=384,remeshSeed=17;
    QString fbxProfile;
    bool allowFbxCacheReuse=false;
};
std::unique_ptr<QObject> beginDesktopAcceptance(Controller &controller,Viewer &viewer,
    QQmlApplicationEngine &engine,const DesktopAcceptanceOptions &options);
