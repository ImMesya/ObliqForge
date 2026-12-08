#pragma once
#include <QObject>
#include <QJsonObject>
#include <QVariantList>

class Controller;
class PhotoWorkspace final : public QObject {
    Q_OBJECT
    Q_PROPERTY(QVariantList photos READ photos NOTIFY changed)
    Q_PROPERTY(QVariantList maskSets READ maskSets NOTIFY changed)
    Q_PROPERTY(QVariantList importPreview READ importPreview NOTIFY changed)
    Q_PROPERTY(QVariantMap selectedSet READ selectedSet NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(bool photosReady READ photosReady NOTIFY changed)
    Q_PROPERTY(bool entriesReady READ entriesReady NOTIFY changed)
    Q_PROPERTY(bool importReady READ importReady NOTIFY changed)
    Q_PROPERTY(bool hasDrafts READ hasDrafts NOTIFY changed)
    Q_PROPERTY(int unresolvedCount READ unresolvedCount NOTIFY changed)
    Q_PROPERTY(QString error READ error NOTIFY changed)
    Q_PROPERTY(QString status READ status NOTIFY changed)
public:
    explicit PhotoWorkspace(Controller &controller,QObject *parent=nullptr);
    QVariantList photos() const{return photos_;}
    QVariantList maskSets() const{return sets_;}
    QVariantList importPreview() const{return preview_;}
    QVariantMap selectedSet() const{return selected_.toVariantMap();}
    bool busy() const{return loadingPhotos_||loadingSets_||loadingEntries_||loadingImport_||writing_;}
    bool photosReady() const{return photosReady_;}
    bool entriesReady() const{return !loadingEntries_;}
    bool importReady() const{return importReady_;}
    bool hasDrafts() const{return !drafts_.isEmpty();}
    int unresolvedCount() const;
    QString error() const{return error_;}
    QString status() const{return status_;}
    Q_INVOKABLE void refreshPhotos();
    Q_INVOKABLE void refreshSets();
    Q_INVOKABLE bool selectSet(const QString &artifactId,const QString &manifestSha);
    Q_INVOKABLE QVariantMap entry(const QString &imageId) const;
    Q_INVOKABLE void rememberDraft(const QVariantMap &descriptor);
    Q_INVOKABLE void markUnmasked(const QString &imageId);
    Q_INVOKABLE void startUnmaskedDraft();
    Q_INVOKABLE void discardDrafts();
    Q_INVOKABLE void previewImport(const QString &directory);
    Q_INVOKABLE void applyImportPreview();
    Q_INVOKABLE void publish(const QString &name);
    Q_INVOKABLE void exportSet(const QString &directory);
    QJsonObject diagnostics() const;
signals:
    void changed();
    void selectedSetChanged();
    void draftPublished(QString jobId);
private:
    bool reloadPhotosAfterPage_=false;
    void receive(const QString &method,const QJsonObject &result);
    void request(const QString &method,const QVariantMap &parameters);
    void reset();
    void fail(const QString &error);
    bool knownPhoto(const QString &id) const;
    Controller &controller_;
    QVariantList photos_,sets_,preview_;
    QHash<QString,QJsonObject> entries_,drafts_;
    QJsonObject selected_;
    QString error_,status_,importDirectory_;
    quint64 generation_=0;
    bool loadingPhotos_=false,loadingSets_=false,loadingEntries_=false,loadingImport_=false,writing_=false;
    bool photosReady_=false,importReady_=false;
};
