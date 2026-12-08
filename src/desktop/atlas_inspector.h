#pragma once
#include <QImage>
#include <QQuickPaintedItem>
#include <QVariantMap>
#include <QtQml/qqmlregistration.h>
#include <atomic>
#include <memory>

class AtlasInspector : public QQuickPaintedItem {
    Q_OBJECT
    QML_ELEMENT
    Q_PROPERTY(QVariantMap part READ part WRITE setPart NOTIFY partChanged)
    Q_PROPERTY(bool wire READ wire WRITE setWire NOTIFY optionsChanged)
    Q_PROPERTY(bool color READ color WRITE setColor NOTIFY optionsChanged)
    Q_PROPERTY(bool ready READ ready NOTIFY imagesChanged)
    Q_PROPERTY(QSize atlasSize READ atlasSize NOTIFY partChanged)
public:
    using QQuickPaintedItem::QQuickPaintedItem;
    ~AtlasInspector() override;
    QVariantMap part() const { return part_; }
    void setPart(const QVariantMap &part);
    bool wire() const { return wire_; }
    bool color() const { return color_; }
    void setWire(bool value);
    void setColor(bool value);
    bool ready() const { return !texture_.isNull() && !edges_.isNull(); }
    QSize atlasSize() const { return atlasSize_; }
    void paint(QPainter *painter) override;
signals:
    void partChanged();
    void optionsChanged();
    void imagesChanged();
private:
    QVariantMap part_;
    QSize atlasSize_;
    QImage texture_, edges_;
    bool wire_ = true, color_ = true;
    std::shared_ptr<std::atomic_bool> cancelled_;
};
