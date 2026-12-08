#pragma once
#include <QtCore>
#include <memory>
class Controller;
class Viewer;
class LodView;
class QQmlApplicationEngine;
struct LodAcceptanceOptions {
    QString directory,submitSource,switchProject;
    int budget=550,resolution=256,timeoutSeconds=600;
    bool fullBuddha3b1=false;
};
std::unique_ptr<QObject> beginLodAcceptance(Controller &,Viewer &,LodView &,QQmlApplicationEngine &,const LodAcceptanceOptions &);
