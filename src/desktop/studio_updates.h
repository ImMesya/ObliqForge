#pragma once

#include <QNetworkAccessManager>
#include <QObject>
#include <QPointer>
#include <QUrl>

class QNetworkReply;

class StudioUpdates : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool configured READ configured CONSTANT)
    Q_PROPERTY(bool automatic READ automatic WRITE setAutomatic NOTIFY automaticChanged)
    Q_PROPERTY(QString state READ state NOTIFY changed)
    Q_PROPERTY(QString installedVersion READ installedVersion CONSTANT)
    Q_PROPERTY(QString availableVersion READ availableVersion NOTIFY changed)
public:
    struct Release {
        QString version;
        QUrl download;
    };

    StudioUpdates(QString repository, QString installedVersion, QString platform, QString settingsPath,
                  bool requestsAllowed, QObject *parent = nullptr);
    bool configured() const { return requestsAllowed_ && !repository_.isEmpty(); }
    bool automatic() const { return automatic_; }
    void setAutomatic(bool enabled);
    QString state() const { return state_; }
    QString installedVersion() const { return installedVersion_; }
    QString availableVersion() const { return release_.version; }
    Q_INVOKABLE void check();
    Q_INVOKABLE bool openDownload() const;
    static Release newerRelease(const QByteArray &body, const QString &repository,
                                const QString &installedVersion, const QString &platform);

signals:
    void changed();
    void automaticChanged();
    void updateAvailable();

private:
    QString repository_, installedVersion_, platform_, settingsPath_;
    bool requestsAllowed_, automatic_ = true;
    QString state_ = QStringLiteral("idle");
    Release release_;
    QNetworkAccessManager network_;
    QPointer<QNetworkReply> pending_;
};
