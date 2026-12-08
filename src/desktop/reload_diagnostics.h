#pragma once
#include <QtCore>
#include <memory>
class Controller;
class Viewer;
class QQmlApplicationEngine;
struct ReloadDiagnosticOptions {
    QString directory,artifact;
    int cycles=3,timeoutSeconds=180;
};
std::unique_ptr<QObject> beginReloadDiagnostics(Controller &,Viewer &,QQmlApplicationEngine &,const ReloadDiagnosticOptions &);
struct IntegrityAcceptanceOptions {
    QString directory,goodArtifact;
    QStringList corruptArtifacts;
    int timeoutSeconds=180;
};
std::unique_ptr<QObject> beginIntegrityAcceptance(Controller &,Viewer &,QQmlApplicationEngine &,const IntegrityAcceptanceOptions &);
