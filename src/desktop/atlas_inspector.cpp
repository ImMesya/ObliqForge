#include "atlas_inspector.h"
#include <QFutureWatcher>
#include <QPainter>
#include <QQuick3DGeometry>
#include <QQuick3DTextureData>
#include <QtConcurrent>
#include <cstring>

AtlasInspector::~AtlasInspector() {
    if (cancelled_) cancelled_->store(true);
}

void AtlasInspector::setPart(const QVariantMap &part) {
    if (part == part_) return;
    if (cancelled_) cancelled_->store(true);
    part_ = part;
    texture_ = {};
    edges_ = {};
    auto *geometry = part.value("geometry").value<QQuick3DGeometry *>();
    auto *texture = part.value("textureData").value<QQuick3DTextureData *>();
    atlasSize_ = texture ? texture->size() : QSize();
    emit partChanged();
    emit imagesChanged();
    update();
    if (!geometry || !texture) return;

    // Snapshot implicitly shared buffers on the GUI thread. The result or LOD
    // can change while a large UV mesh is being rasterized.
    const auto token = cancelled_ = std::make_shared<std::atomic_bool>(false);
    using Images = QPair<QImage, QImage>;
    auto *watcher = new QFutureWatcher<Images>(this);
    connect(watcher, &QFutureWatcher<Images>::finished, this, [this, watcher, token] {
        watcher->deleteLater();
        if (token->load()) return;
        const auto images = watcher->result();
        texture_ = images.first;
        edges_ = images.second;
        emit imagesChanged();
        update();
    });
    watcher->setFuture(QtConcurrent::run([token, size=atlasSize_, rgba=texture->textureData(),
                                         vertices=geometry->vertexData(), stride=geometry->stride()]() -> Images {
        const auto preview = size.boundedTo({1024,1024});
        const auto fit = size.scaled(preview, Qt::KeepAspectRatio).expandedTo({1,1});
        const QImage pixels(reinterpret_cast<const uchar *>(rgba.constData()), size.width(), size.height(), QImage::Format_RGBA8888);
        // Quick3D holds bottom-up RGBA. The 2D atlas displays its top row first.
        auto color = pixels.scaled(fit, Qt::IgnoreAspectRatio, Qt::SmoothTransformation).mirrored(false,true);
        QImage edges(fit, QImage::Format_ARGB32_Premultiplied);
        edges.fill(Qt::transparent);
        QPainter p(&edges);
        p.setPen(QColor("#62e8ea"));
        for (qsizetype offset=0; offset+3*stride<=vertices.size(); offset+=3*stride) {
            if (token->load()) return {};
            QPointF triangle[3];
            for (int corner=0; corner<3; ++corner) {
                float uv[2];
                std::memcpy(uv, vertices.constData()+offset+corner*stride+6*sizeof(float), sizeof(uv));
                triangle[corner] = {(fit.width()-1)*double(uv[0]), (fit.height()-1)*(1.-double(uv[1]))};
            }
            p.drawPolygon(triangle,3);
        }
        p.end();
        return {color,edges};
    }));
}

void AtlasInspector::setColor(bool value) {
    if (color_==value) return;
    color_=value;
    emit optionsChanged();
    update();
}
void AtlasInspector::setWire(bool value) {
    if (wire_==value) return;
    wire_=value;
    emit optionsChanged();
    update();
}
void AtlasInspector::paint(QPainter *p) {
    if (!ready()) return;
    const QSizeF size=QSizeF(texture_.size()).scaled(boundingRect().size(),Qt::KeepAspectRatio);
    QRectF area(QPointF(),size);
    area.moveCenter(boundingRect().center());
    p->fillRect(area,QColor("#20252c"));
    p->setRenderHint(QPainter::SmoothPixmapTransform);
    if (color_) p->drawImage(area,texture_);
    if (wire_) p->drawImage(area,edges_);
}
