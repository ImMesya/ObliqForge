#include "mask_canvas.h"
#include "../photo_masks/mask_image.h"
#include <QCryptographicHash>
#include <QFile>
#include <QFileInfo>
#include <QDir>
#include <QImageReader>
#include <QImageWriter>
#include <QJsonArray>
#include <QLineF>
#include <QMouseEvent>
#include <QPainter>
#include <QPainterPath>
#include <QSaveFile>
#include <QUrl>
#include <QUuid>
#include <QtConcurrent>
#include <algorithm>
#include <cmath>
#include <cstring>

namespace {
constexpr qint64 HistoryBytes=128LL*1024*1024;
QString localPath(const QString &value){const QUrl url(value);return url.isLocalFile()?url.toLocalFile():value;}
void check(bool value,const QString &error){if(!value)throw std::runtime_error(error.toStdString());}
void noLinks(const QString &path){
    QFileInfo entry(path);check(entry.isAbsolute(),"Image paths must be absolute local paths");
    for(;;){check(!entry.isSymLink()&&!entry.isJunction(),"Refusing a symlink or reparse path");const auto parent=entry.dir().absolutePath();if(parent==entry.absoluteFilePath())break;entry=QFileInfo(parent);}
}
QString fileHash(const QString &path){QFile f(path);check(f.open(QIODevice::ReadOnly),"Cannot read image input");QCryptographicHash hash(QCryptographicHash::Sha256);check(hash.addData(&f),"Cannot hash image input");return QString::fromLatin1(hash.result().toHex());}
QString pixelsHash(const QImage &image){QCryptographicHash hash(QCryptographicHash::Sha256);for(int y=0;y<image.height();++y)hash.addData(QByteArrayView(reinterpret_cast<const char*>(image.constScanLine(y)),image.width()));return QString::fromLatin1(hash.result().toHex());}
QJsonArray jsonPoints(const QVector<QPointF> &points){QJsonArray result;for(const auto &p:points)result.append(QJsonArray{p.x(),p.y()});return result;}
}
double MaskViewport::scale() const {if(image.isEmpty()||viewport.isEmpty())return 1;return std::min(viewport.width()/image.width(),viewport.height()/image.height())*zoom;}
QPointF MaskViewport::origin() const {const auto s=scale();return QPointF((viewport.width()-image.width()*s)/2,(viewport.height()-image.height()*s)/2)+pan;}
QPointF MaskViewport::imagePoint(QPointF point) const{return (point-origin())/scale();}
QPointF MaskViewport::viewPoint(QPointF point) const{return origin()+point*scale();}

MaskCanvas::MaskCanvas(QQuickItem *parent):QQuickPaintedItem(parent){setAcceptedMouseButtons(Qt::LeftButton|Qt::MiddleButton|Qt::RightButton);setClip(true);setAntialiasing(false);setOpaquePainting(true);}
MaskCanvas::~MaskCanvas(){++generation_;if(loader_)loader_->disconnect(this);if(saver_)saver_->disconnect(this);}
MaskViewport MaskCanvas::viewport() const{return {{width(),height()},photo_.size(),zoom_,pan_};}
void MaskCanvas::notify(){update();emit changed();}
void MaskCanvas::setError(const QString &message){error_=message;notify();}
void MaskCanvas::setOverlayVisible(bool value){if(overlay_!=value){overlay_=value;notify();}}
void MaskCanvas::setTool(const QString &value){if(value!="brush"&&value!="polygon"&&value!="pan")return;tool_=value;stroke_.clear();strokeActive_=false;notify();}
void MaskCanvas::setMode(const QString &value){if(value=="exclude"||value=="restore"){mode_=value;notify();}}
void MaskCanvas::setRadiusPx(double value){if(std::isfinite(value)&&value>=.5&&value<=8192){radius_=value;notify();}}
void MaskCanvas::fit(){zoom_=1;pan_={};notify();}
void MaskCanvas::zoomAt(double factor,double x,double y){if(photo_.isNull()||!std::isfinite(factor)||factor<=0)return;const QPointF point(x,y);const auto before=viewport().imagePoint(point);zoom_=std::clamp(zoom_*factor,.05,64.);pan_+=point-viewport().viewPoint(before);notify();}
void MaskCanvas::panBy(double x,double y){if(!std::isfinite(x)||!std::isfinite(y))return;pan_+=QPointF(x,y);notify();}
QPointF MaskCanvas::imagePoint(double x,double y)const{return viewport().imagePoint({x,y});}
QPointF MaskCanvas::viewPoint(double x,double y)const{return viewport().viewPoint({x,y});}
QPointF MaskCanvas::clippedImagePoint(QPointF point)const{point=viewport().imagePoint(point);return {std::clamp(point.x(),0.,double(photo_.width())),std::clamp(point.y(),0.,double(photo_.height()))};}
void MaskCanvas::geometryChange(const QRectF &next,const QRectF &previous){QQuickPaintedItem::geometryChange(next,previous);update();}
void MaskCanvas::refreshOverlay(){
    if(mask_.isNull()){overlayImage_={};return;}
    overlayImage_=QImage(mask_.size(),QImage::Format_Indexed8);QList<QRgb> colors(256,qRgba(228,58,46,100));colors[255]=qRgba(0,0,0,0);overlayImage_.setColorTable(colors);
    for(int y=0;y<mask_.height();++y)std::memcpy(overlayImage_.scanLine(y),mask_.constScanLine(y),mask_.width());
}
bool MaskCanvas::setImages(const QString &id,QImage photo,QImage mask,QString *error){
    QString why;if(photo.isNull()||photo.size()!=mask.size())why="Photograph and upright mask dimensions must match";
    else if(!obliq::photo_masks::validateBinaryMask(mask,&why)){}
    if(!why.isEmpty()){if(error)*error=why;return false;}
    photo_=std::move(photo);photo_.setDevicePixelRatio(1);mask_=std::move(mask);mask_.setDevicePixelRatio(1);imageId_=id;
    undo_.clear();redo_.clear();stroke_.clear();polygon_.clear();strokeActive_=false;revision_=cleanRevision_=++nextRevision_;error_.clear();refreshOverlay();fit();return true;
}
bool MaskCanvas::loadPhoto(const QVariantMap &metadata,const QString &maskPath,const QString &maskSha,bool unmasked){
    if(dirty()){setError("Save or discard the active draft before changing photographs");return false;}
    if(loader_||saver_||loading_||saving_){setError("Wait for the active photo transfer");return false;}
    const auto request=++generation_;loading_=true;error_.clear();photo_={};mask_={};overlayImage_={};imageId_.clear();undo_.clear();redo_.clear();polygon_.clear();notify();
    loader_=new QFutureWatcher<Decoded>(this);auto *watcher=loader_;
    connect(watcher,&QFutureWatcher<Decoded>::finished,this,[this,watcher,request]{
        const auto result=watcher->result();watcher->deleteLater();if(loader_==watcher)loader_=nullptr;
        if(request!=generation_){++discardedLoads_;loading_=false;notify();return;}loading_=false;
        if(!result.error.isEmpty()){setError(result.error);return;}QString why;
        if(!setImages(result.id,result.photo,result.mask,&why)){setError(why);return;}emit loaded();
    });
    watcher->setFuture(QtConcurrent::run([metadata,maskPath,maskSha,unmasked]{Decoded result;try{
        const auto path=localPath(metadata.value("display_path").toString());noLinks(path);const auto expected=metadata.value("sha256").toString();
        check(expected.size()==64&&metadata.value("image_id").toString()==expected,"Missing stable image binding");check(fileHash(path)==expected,"Photograph SHA changed");
        QImageReader reader(path);reader.setAutoTransform(true);const auto raw=reader.size();
        check(raw.width()>0&&raw.height()>0&&qint64(raw.width())*raw.height()<=obliq::photo_masks::MaximumMaskPixels,"Photograph dimensions are invalid or exceed the 64 Mi-pixel editor limit");
        check(raw==QSize(metadata.value("raw_width").toInt(),metadata.value("raw_height").toInt())&&int(reader.transformation())==metadata.value("qt_orientation").toInt(),"Raw dimensions or EXIF orientation differ from the worker binding");
        result.photo=reader.read();check(!result.photo.isNull(),"Photograph decode failed: "+reader.errorString());
        check(result.photo.size()==QSize(metadata.value("width").toInt(),metadata.value("height").toInt()),"EXIF-upright photo dimensions differ from the worker binding");
        check(fileHash(path)==expected,"Photograph changed while decoding");
        if(unmasked){check(maskPath.isEmpty()&&maskSha.isEmpty(),"Unmasked state must not include a mask file");result.mask=QImage(result.photo.size(),QImage::Format_Grayscale8);result.mask.fill(255);}
        else{const auto path=localPath(maskPath);noLinks(path);check(maskSha.size()==64&&fileHash(path)==maskSha,"Mask SHA changed or missing");QImageReader reader(path);reader.setAutoTransform(false);check(reader.format()=="png","Mask must be PNG");result.mask=reader.read();QString why;check(obliq::photo_masks::validateBinaryMask(result.mask,&why),why);check(fileHash(path)==maskSha,"Mask changed while decoding");}
        result.id=expected;
    }catch(const std::exception &e){result.error=QString::fromUtf8(e.what());}return result;}));return true;
}
void MaskCanvas::clear(bool discard){if(dirty()&&!discard){setError("Unsaved mask edits require Save draft or Discard");return;}++generation_;loading_=loader_!=nullptr;photo_={};mask_={};overlayImage_={};imageId_.clear();undo_.clear();redo_.clear();stroke_.clear();polygon_.clear();revision_=cleanRevision_=++nextRevision_;error_.clear();notify();}
void MaskCanvas::trimHistory(){qint64 bytes=0;for(const auto &v:undo_)bytes+=v.mask.sizeInBytes();for(const auto &v:redo_)bytes+=v.mask.sizeInBytes();while((bytes>HistoryBytes||undo_.size()+redo_.size()>128)&&!undo_.isEmpty()){bytes-=undo_.first().mask.sizeInBytes();undo_.removeFirst();}while((bytes>HistoryBytes||undo_.size()+redo_.size()>128)&&!redo_.isEmpty()){bytes-=redo_.first().mask.sizeInBytes();redo_.removeFirst();}}
bool MaskCanvas::edit(const QVariantMap &parameters){
    if(busy()||mask_.isNull()){setError("Open a photograph before editing");return false;}QImage next=mask_;QString why;
    if(!obliq::photo_masks::applyMaskEdit(next,QJsonObject::fromVariantMap(parameters),&why)){setError(why);return false;}
    undo_.append({mask_,revision_});redo_.clear();mask_=std::move(next);revision_=++nextRevision_;trimHistory();refreshOverlay();error_.clear();notify();return true;
}
void MaskCanvas::undo(){if(!canUndo())return;redo_.append({mask_,revision_});const auto item=undo_.takeLast();mask_=item.mask;revision_=item.revision;refreshOverlay();notify();}
void MaskCanvas::redo(){if(!canRedo())return;undo_.append({mask_,revision_});const auto item=redo_.takeLast();mask_=item.mask;revision_=item.revision;refreshOverlay();notify();}
void MaskCanvas::resetMask(){edit({{"operation","reset"}});}
void MaskCanvas::invertMask(){edit({{"operation","invert"}});}
void MaskCanvas::addPolygonPoint(double x,double y){if(busy()||mask_.isNull()||polygon_.size()>=obliq::photo_masks::MaximumEditPoints||x<0||y<0||x>mask_.width()||y>mask_.height()||!std::isfinite(x)||!std::isfinite(y))return;polygon_.append({x,y});notify();}
bool MaskCanvas::fillPolygon(){const bool result=edit(QJsonObject{{"operation","polygon"},{"mode",mode_},{"points",jsonPoints(polygon_)}}.toVariantMap());if(result)cancelPolygon();return result;}
void MaskCanvas::cancelPolygon(){polygon_.clear();notify();}
bool MaskCanvas::saveDraft(const QString &transferRoot){
    if(busy()||mask_.isNull()){setError("No active editable mask to save");return false;}
    const auto image=mask_;const auto id=imageId_;const auto revision=revision_;const auto request=generation_;saving_=true;error_.clear();notify();
    saver_=new QFutureWatcher<Saved>(this);auto *watcher=saver_;
    connect(watcher,&QFutureWatcher<Saved>::finished,this,[this,watcher,request]{const auto result=watcher->result();watcher->deleteLater();if(saver_==watcher)saver_=nullptr;saving_=false;
        if(request!=generation_){notify();return;}if(!result.error.isEmpty()){setError(result.error);return;}cleanRevision_=result.revision;emit draftSaved(result.descriptor);notify();});
    watcher->setFuture(QtConcurrent::run([image,id,revision,transferRoot]{Saved result;result.revision=revision;try{
        const auto root=localPath(transferRoot);noLinks(root);check(QFileInfo(root).isDir(),"Worker transfer directory is unavailable");
        const auto path=QDir(root).filePath("draft-"+QUuid::createUuid().toString(QUuid::WithoutBraces)+".png");check(!QFileInfo::exists(path),"Draft filename collision");
        QSaveFile file(path);file.setDirectWriteFallback(false);check(file.open(QIODevice::WriteOnly),"Cannot create temporary draft transfer");QImageWriter writer(&file,"png");check(writer.write(image),"Cannot encode draft mask");check(file.commit(),"Cannot commit temporary draft transfer");
        result.descriptor={{"image_id",id},{"image_sha256",id},{"state","masked"},{"mask_path",path},{"mask_sha256",fileHash(path)},{"width",image.width()},{"height",image.height()},{"coordinate_frame","exif-upright-v1"},{"source","desktop_manual_draft"}};
    }catch(const std::exception &e){result.error=QString::fromUtf8(e.what());}return result;}));return true;
}
void MaskCanvas::paint(QPainter *painter){
    painter->fillRect(boundingRect(),QColor("#26333b"));if(photo_.isNull())return;
    const auto view=viewport();painter->save();painter->translate(view.origin());painter->scale(view.scale(),view.scale());
    painter->setRenderHint(QPainter::SmoothPixmapTransform,true);painter->drawImage(QPointF(),photo_);
    if(overlay_){painter->setRenderHint(QPainter::SmoothPixmapTransform,false);painter->drawImage(QPointF(),overlayImage_);}
    painter->setClipRect(QRectF(QPointF(),photo_.size()));painter->setRenderHint(QPainter::Antialiasing,true);
    if(strokeActive_&&!stroke_.isEmpty()){QPainterPath path(stroke_[0]);for(int i=1;i<stroke_.size();++i)path.lineTo(stroke_[i]);painter->setPen(QPen(mode_=="exclude"?QColor(244,69,49,120):QColor(46,208,194,120),radius_*2,Qt::SolidLine,Qt::RoundCap,Qt::RoundJoin));if(stroke_.size()==1)painter->drawPoint(stroke_[0]);else painter->drawPath(path);}
    if(!polygon_.isEmpty()){QPainterPath path(polygon_[0]);for(int i=1;i<polygon_.size();++i)path.lineTo(polygon_[i]);painter->setPen(QPen(QColor("#ffe19b"),2/view.scale()));painter->drawPath(path);for(const auto &point:polygon_)painter->drawEllipse(point,3/view.scale(),3/view.scale());}
    painter->restore();
}
void MaskCanvas::mousePressEvent(QMouseEvent *event){
    if(busy()||photo_.isNull()){event->ignore();return;}previousPointer_=event->position();dragPan_=tool_=="pan"||event->button()!=Qt::LeftButton;
    if(!dragPan_){const auto point=viewport().imagePoint(event->position());if(point.x()<0||point.y()<0||point.x()>photo_.width()||point.y()>photo_.height()){event->ignore();return;}if(tool_=="polygon")addPolygonPoint(point.x(),point.y());else{strokeActive_=true;stroke_={point};}}
    event->accept();update();
}
void MaskCanvas::mouseMoveEvent(QMouseEvent *event){
    if(dragPan_){const auto delta=event->position()-previousPointer_;panBy(delta.x(),delta.y());previousPointer_=event->position();}
    else if(strokeActive_&&stroke_.size()<obliq::photo_masks::MaximumEditPoints){const auto point=clippedImagePoint(event->position());if(stroke_.isEmpty()||QLineF(stroke_.last(),point).length()>=.25)stroke_.append(point);update();}
    event->accept();
}
void MaskCanvas::mouseReleaseEvent(QMouseEvent *event){
    if(strokeActive_){const auto point=clippedImagePoint(event->position());if(stroke_.size()<obliq::photo_masks::MaximumEditPoints)stroke_.append(point);strokeActive_=false;edit(QJsonObject{{"operation","brush"},{"mode",mode_},{"radius_px",radius_},{"points",jsonPoints(stroke_)}}.toVariantMap());stroke_.clear();update();}dragPan_=false;event->accept();
}
void MaskCanvas::wheelEvent(QWheelEvent *event){if(photo_.isNull()){event->ignore();return;}zoomAt(std::pow(1.2,event->angleDelta().y()/120.),event->position().x(),event->position().y());event->accept();}
QJsonObject MaskCanvas::diagnostics() const{
    qint64 history=0;for(const auto &v:undo_)history+=v.mask.sizeInBytes();for(const auto &v:redo_)history+=v.mask.sizeInBytes();const auto view=viewport();
    return {{"image_id",imageId_},{"width",photo_.width()},{"height",photo_.height()},{"mask_pixels_sha256",pixelsHash(mask_)},{"coordinate_policy",obliq::photo_masks::maskCoordinateMetadata()},
        {"zoom",zoom_},{"pan",QJsonArray{pan_.x(),pan_.y()}},{"view_scale",view.scale()},{"view_origin",QJsonArray{view.origin().x(),view.origin().y()}},
        {"dirty",dirty()},{"revision",qint64(revision_)},{"clean_revision",qint64(cleanRevision_)},{"history_bytes",history},{"history_limit_bytes",HistoryBytes},
        {"active_image_bytes",photo_.sizeInBytes()+mask_.sizeInBytes()+overlayImage_.sizeInBytes()},{"generation",qint64(generation_)},{"discarded_loads",discardedLoads_},{"busy",busy()}};
}
