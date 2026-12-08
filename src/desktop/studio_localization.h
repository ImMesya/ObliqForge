#pragma once

#include <QJsonObject>
#include <QObject>
#include <QReadWriteLock>
#include <QString>
#include <QTranslator>

class StudioLocalization final : public QObject {
    Q_OBJECT
    Q_PROPERTY(QString language READ language NOTIFY languageChanged)

public:
    explicit StudioLocalization(const QString &runtimePath, bool useSavedLanguage);
    ~StudioLocalization() override;

    QString language() const { return language_; }
    Q_INVOKABLE bool setLanguage(const QString &language);

signals:
    void languageChanged();

private:
    class Catalog final : public QTranslator {
    public:
        bool loadLanguage(const QString &language);
        bool isEmpty() const override;
        QString translate(const char *context, const char *source, const char *disambiguation, int n) const override;

    private:
        mutable QReadWriteLock lock_;
        QJsonObject entries_;
    };

    bool applyLanguage(const QString &language);

    Catalog catalog_;
    QString path_;
    QString language_ = QStringLiteral("en");
};
