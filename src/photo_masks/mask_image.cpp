#include "mask_image.h"
#include <QJsonArray>
#include <QPointF>
#include <QSet>
#include <algorithm>
#include <cmath>
#include <limits>

namespace obliq::photo_masks {
namespace {
bool fail(QString *error, const QString &message) { if (error) *error = message; return false; }
bool keys(const QJsonObject &object, const QSet<QString> &allowed) {
    for (auto i = object.begin(); i != object.end(); ++i) if (!allowed.contains(i.key())) return false;
    return true;
}
double distanceSquared(QPointF point, QPointF first, QPointF second) {
    const auto delta = second - first;
    const auto length = QPointF::dotProduct(delta, delta);
    const double t = length > 0 ? std::clamp(QPointF::dotProduct(point-first,delta)/length,0.,1.) : 0.;
    const auto offset = point - (first + t * delta);
    return QPointF::dotProduct(offset, offset);
}
struct Bounds { int left, top, right, bottom; };
Bounds bounds(QPointF a,QPointF b,double radius,const QImage &mask) {
    return {std::max(0,int(std::floor(std::min(a.x(),b.x())-radius))),
        std::max(0,int(std::floor(std::min(a.y(),b.y())-radius))),
        std::min(mask.width()-1,int(std::ceil(std::max(a.x(),b.x())+radius))),
        std::min(mask.height()-1,int(std::ceil(std::max(a.y(),b.y())+radius)))};
}
}
QJsonObject maskCoordinateMetadata() {
    return {{"coordinate_frame","exif_upright_pixels"},{"origin","top_left_pixel_edge"},
        {"pixel_centers","x+0.5,y+0.5"},{"values",QJsonObject{{"keep",255},{"ignore",0}}},
        {"brush","round_capsule_pixel_center"},{"polygon","even_odd_pixel_center"},
        {"antialiasing",false},{"morphology","none"}};
}
bool validateBinaryMask(const QImage &mask,QString *error) {
    if (error) error->clear();
    if (mask.isNull() || mask.format()!=QImage::Format_Grayscale8)
        return fail(error,"Mask must be a decoded single-channel Grayscale8 image");
    if (qint64(mask.width())*mask.height()>MaximumMaskPixels)
        return fail(error,"Mask exceeds the 64 Mi-pixel limit");
    for(int y=0;y<mask.height();++y) {
        const auto *row=mask.constScanLine(y);
        for(int x=0;x<mask.width();++x) if(row[x]!=0&&row[x]!=255)
            return fail(error,QString("Mask is not binary at (%1,%2); explicit normalization is required").arg(x).arg(y));
    }
    return true;
}
bool applyMaskEdit(QImage &mask,const QJsonObject &edit,QString *error) {
    if (!validateBinaryMask(mask,error)) return false;
    const auto operation=edit.value("operation").toString();
    if(operation=="reset"||operation=="invert") {
        if(!keys(edit,{"operation"}))return fail(error,"Unexpected reset/invert parameter");
        if(operation=="reset")mask.fill(255);
        else for(int y=0;y<mask.height();++y) {auto *row=mask.scanLine(y);for(int x=0;x<mask.width();++x)row[x]=255-row[x];}
        return true;
    }
    if(operation!="brush"&&operation!="polygon")return fail(error,"Unsupported mask edit operation");
    const QSet<QString> allowed=operation=="brush"?QSet<QString>{"operation","mode","radius_px","points"}:QSet<QString>{"operation","mode","points"};
    if(!keys(edit,allowed))return fail(error,"Unexpected mask edit parameter");
    const auto mode=edit.value("mode").toString();
    if(mode!="exclude"&&mode!="restore")return fail(error,"Mask edit mode must be exclude or restore");
    if(!edit.value("points").isArray())return fail(error,"Mask edit points must be an array");
    const auto array=edit.value("points").toArray();
    if(array.size()<(operation=="brush"?1:3)||array.size()>MaximumEditPoints)return fail(error,"Mask edit point count is outside its bounded range");
    QVector<QPointF> points;points.reserve(array.size());
    for(const auto &value:array) {
        const auto pair=value.toArray();
        if(!value.isArray()||pair.size()!=2||!pair[0].isDouble()||!pair[1].isDouble())return fail(error,"A point must contain two finite numbers");
        const double x=pair[0].toDouble(),y=pair[1].toDouble();
        if(!std::isfinite(x)||!std::isfinite(y)||x<0||x>mask.width()||y<0||y>mask.height())return fail(error,"Point lies outside the upright image edges");
        points.append({x,y});
    }
    double radius=0;
    if(operation=="brush") {
        radius=edit.value("radius_px").toDouble(-1);
        if(!edit.value("radius_px").isDouble()||!std::isfinite(radius)||radius<.5||radius>8192)return fail(error,"Brush radius must be 0.5..8192 image pixels");
        // Bound pathological API requests before modifying a pixel.
        qint64 work=0;
        for(int i=0;i<std::max(1,int(points.size())-1);++i){const auto box=bounds(points[i],points[std::min(i+1,int(points.size())-1)],radius,mask);work+=qint64(box.right-box.left+1)*(box.bottom-box.top+1);}
        if(work>512LL*1024*1024)return fail(error,"Brush request exceeds the bounded raster work limit; split the stroke");
    }
    const uchar color=mode=="restore"?255:0;
    if(operation=="brush") {
        const double limit=radius*radius;
        for(int i=0;i<std::max(1,int(points.size())-1);++i) {
            const auto a=points[i],b=points[std::min(i+1,int(points.size())-1)];const auto box=bounds(a,b,radius,mask);
            for(int y=box.top;y<=box.bottom;++y){auto *row=mask.scanLine(y);for(int x=box.left;x<=box.right;++x)if(distanceSquared({x+.5,y+.5},a,b)<=limit)row[x]=color;}
        }
    } else {
        // Scanline intersections make complexity O(height*edges + covered pixels),
        // rather than testing every image pixel against every polygon edge.
        double minimum=points[0].y(),maximum=minimum;
        for(const auto &p:points){minimum=std::min(minimum,p.y());maximum=std::max(maximum,p.y());}
        if(qint64(std::ceil(maximum)-std::floor(minimum)+1)*points.size()>128LL*1024*1024)
            return fail(error,"Polygon request exceeds the bounded edge intersection work limit");
        QVector<double> intersections;intersections.reserve(points.size());
        for(int y=std::max(0,int(std::floor(minimum)));y<=std::min(mask.height()-1,int(std::ceil(maximum)));++y) {
            const double center=y+.5;intersections.clear();
            for(int i=0,j=int(points.size())-1;i<points.size();j=i++) {
                const auto a=points[j],b=points[i];
                if((a.y()<=center&&b.y()>center)||(b.y()<=center&&a.y()>center))intersections.append(a.x()+(center-a.y())*(b.x()-a.x())/(b.y()-a.y()));
            }
            std::sort(intersections.begin(),intersections.end());auto *row=mask.scanLine(y);
            for(int i=0;i+1<intersections.size();i+=2) {
                const int left=std::max(0,int(std::ceil(intersections[i]-.5)));
                const int right=std::min(mask.width()-1,int(std::ceil(intersections[i+1]-.5))-1);
                if(left<=right)std::fill(row+left,row+right+1,color);
            }
        }
    }
    return true;
}
}
