#pragma once
#include <QtCore>

struct WorkspaceFolders {
    QString projects;
    QString inbox;
    QStringList readable;
    qint64 reserve=0;
};
WorkspaceFolders workspaceFolders(const QString &configFile,const QString &runtime);
QString newProjectPath(const QString &root,const QString &name);
QStringList preparePhotoSelection(const QStringList &paths,const WorkspaceFolders &folders);
QString prepareMeshSelection(const QString &path,const WorkspaceFolders &folders);
