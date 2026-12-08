#include "mask_canvas.h"
#include "../src/photo_masks/mask_image.h"
#include "../src/photo_masks/photo_orientation.h"
#include <QGuiApplication>
#include <QImageReader>
#include <QBuffer>
#include <QPainter>
#include <QTemporaryDir>
#include <QSaveFile>
#include <QtCore>
#include <cmath>
#include <cstring>

using obliq::photo_masks::applyMaskEdit;
using obliq::photo_masks::validateBinaryMask;
namespace {
void require(bool okay,const QString &why){if(!okay)throw std::runtime_error(why.toStdString());}
QString hash(const QString &path){QFile file(path);require(file.open(QIODevice::ReadOnly),"Cannot hash fixture");QCryptographicHash sha(QCryptographicHash::Sha256);require(sha.addData(&file),"Cannot hash bytes");return QString::fromLatin1(sha.result().toHex());}
void write(const QString &path,const QByteArray &bytes){QSaveFile file(path);require(file.open(QIODevice::WriteOnly)&&file.write(bytes)==bytes.size()&&file.commit(),"Cannot save fixture");}
QImage white(int w=19,int h=13){QImage image(w,h,QImage::Format_Grayscale8);image.fill(255);return image;}
bool equal(const QImage &a,const QImage &b){if(a.size()!=b.size()||a.format()!=b.format())return false;for(int y=0;y<a.height();++y)if(std::memcmp(a.constScanLine(y),b.constScanLine(y),a.width()))return false;return true;}
void waitUntil(const std::function<bool()> &predicate,int milliseconds=8000){QElapsedTimer timer;timer.start();while(!predicate()&&timer.elapsed()<milliseconds){QCoreApplication::processEvents(QEventLoop::AllEvents,10);QThread::msleep(1);}require(predicate(),"Bounded asynchronous photo operation timed out");}
QPoint oriented(int x,int y,int w,int h,int orientation){
    switch(orientation){case 1:return{x,y};case 2:return{w-1-x,y};case 3:return{w-1-x,h-1-y};case 4:return{x,h-1-y};case 5:return{y,x};case 6:return{h-1-y,x};case 7:return{h-1-y,w-1-x};case 8:return{y,w-1-x};}return{};
}
QByteArray withExif(QByteArray jpeg,int orientation){
    // Little-endian TIFF with a single orientation tag; never relies on Pillow.
    QByteArray payload("Exif\0\0",6);payload.append(QByteArray::fromHex("49492a000800000001001201030001000000"));payload.append(char(orientation));payload.append(char(0));payload.append(QByteArray::fromHex("000000000000"));
    const int length=payload.size()+2;QByteArray marker;marker.append(char(0xff));marker.append(char(0xe1));marker.append(char(length>>8));marker.append(char(length&255));marker.append(payload);jpeg.insert(2,marker);return jpeg;
}
}
int main(int argc,char **argv){
    QGuiApplication app(argc,argv);const QString root=argc>1?QString::fromLocal8Bit(argv[1]):QString();
    require(!root.isEmpty()&&!QFileInfo::exists(root)&&QDir().mkpath(root),"Pass a new output directory");QJsonArray cases;
    auto run=[&](const QString &name,const std::function<void()> &body){body();cases.append(QJsonObject{{"case",name},{"passed",true}});};
    try{
        run("binary-grayscale-only",[]{QString error;auto image=white();require(validateBinaryMask(image,&error),error);image.scanLine(2)[3]=127;require(!validateBinaryMask(image,&error),"Gray value accepted");image=QImage(3,2,QImage::Format_RGBA8888);image.fill(Qt::white);require(!validateBinaryMask(image,&error),"Alpha/color accepted as mask");});
        run("capsule-pixel-centers",[]{auto mask=white(17,11);QString error;require(applyMaskEdit(mask,{{"operation","brush"},{"mode","exclude"},{"radius_px",2.0},{"points",QJsonArray{QJsonArray{4.5,5.5},QJsonArray{11.5,5.5}}}},&error),error);for(int y=0;y<11;++y)for(int x=0;x<17;++x){const int dx=x<4?4-x:x>11?x-11:0,dy=y-5;require(mask.constScanLine(y)[x]==(dx*dx+dy*dy<=4?0:255),"Capsule differs from independent integer reference");}});
        run("brush-restores-only-covered-pixels",[]{auto mask=white(9,7);mask.fill(0);QString error;require(applyMaskEdit(mask,{{"operation","brush"},{"mode","restore"},{"radius_px",.5},{"points",QJsonArray{QJsonValue(QJsonArray{2.5,1.5})}}},&error),error);for(int y=0;y<7;++y)for(int x=0;x<9;++x)require(mask.constScanLine(y)[x]==(x==2&&y==1?255:0),"Restore radius changed other pixels");});
        run("polygon-asymmetric-filled-reference",[]{auto mask=white(10,8);QString error;require(applyMaskEdit(mask,{{"operation","polygon"},{"mode","exclude"},{"points",QJsonArray{QJsonArray{1,1},QJsonArray{8,1},QJsonArray{1,6}}}},&error),error);for(int y=0;y<8;++y)for(int x=0;x<10;++x){const double px=x+.5,py=y+.5;const bool inside=px>=1&&py>=1&&py<6&&px<8-(py-1)*7./5.;require(mask.constScanLine(y)[x]==(inside?0:255),"Polygon is shifted or uses a different sampling convention");}});
        run("invalid-edit-atomic",[]{QString error;for(const auto &edit:QList<QJsonObject>{
            {{"operation","brush"},{"mode","exclude"},{"radius_px",0},{"points",QJsonArray{QJsonValue(QJsonArray{2,2})}}},
            {{"operation","brush"},{"mode","exclude"},{"radius_px",2},{"points",QJsonArray{QJsonArray{2,2},QJsonArray{-1,2}}}},
            {{"operation","polygon"},{"mode","exclude"},{"points",QJsonArray{QJsonArray{1,1},QJsonArray{3,4}}}},
            {{"operation","reset"},{"unexpected",true}},{{"operation","unknown"}}}){auto mask=white();const auto before=mask.copy();require(!applyMaskEdit(mask,edit,&error)&&equal(mask,before),"Invalid edit partially mutated the mask");}});
        run("reset-invert-roundtrip",[]{auto mask=white();mask.scanLine(4)[7]=0;auto before=mask.copy();QString error;require(applyMaskEdit(mask,{{"operation","invert"}},&error)&&applyMaskEdit(mask,{{"operation","invert"}},&error)&&equal(mask,before),"Double invert changed binary pixels");require(applyMaskEdit(mask,{{"operation","reset"}},&error)&&equal(mask,white()),"Reset failed");});
        run("viewport-fit-zoom-pan-boundaries",[]{MaskViewport view{{640,480},{1000,400},1,{}};require(std::abs(view.scale()-.64)<1e-12&&view.origin()==QPointF(0,112),"Fit frame differs");view.zoom=2.75;view.pan={-93.25,74.5};for(const auto &point:QList<QPointF>{{0,0},{1000,400},{37.5,281.5},{999.5,.5}})require(QLineF(view.imagePoint(view.viewPoint(point)),point).length()<1e-10,"Image/view coordinate roundtrip shifted pixels");});
        MaskCanvas canvas;canvas.setWidth(320);canvas.setHeight(240);QImage photo(19,13,QImage::Format_RGB32);photo.fill(QColor(48,82,109));
        run("canvas-undo-redo-branch",[&]{QString error;require(canvas.setImages("cpu-fixture",photo,white(),&error),error);canvas.addPolygonPoint(1,1);canvas.addPolygonPoint(10,2);canvas.addPolygonPoint(3,8);require(canvas.fillPolygon(),canvas.error());const auto painted=canvas.maskImage().copy();require(canvas.dirty()&&canvas.canUndo(),"Edit has no undo");canvas.undo();require(!canvas.dirty()&&equal(canvas.maskImage(),white()),"Undo did not restore original state");canvas.redo();require(equal(canvas.maskImage(),painted),"Redo differs");canvas.undo();canvas.invertMask();require(!canvas.canRedo(),"New edit retained obsolete redo branch");canvas.resetMask();require(equal(canvas.maskImage(),white()),"Canvas reset failed");});
        run("canvas-zoom-anchor-and-radius",[&]{canvas.clear(true);QString error;require(canvas.setImages("coordinate-test",photo,white(),&error),error);const auto point=canvas.imagePoint(110,90);canvas.zoomAt(3.3,110,90);require(QLineF(canvas.imagePoint(110,90),point).length()<1e-10,"Zoom anchor drifted");canvas.panBy(47.25,-31.75);const auto ui=canvas.viewPoint(7.5,4.5),at=canvas.imagePoint(ui.x(),ui.y());require(canvas.edit({{"operation","brush"},{"mode","exclude"},{"radius_px",2},{"points",QVariantList{QVariant(QVariantList{at.x(),at.y()})}}}),canvas.error());for(int y=0;y<13;++y)for(int x=0;x<19;++x)require(canvas.maskImage().constScanLine(y)[x]==((x-7)*(x-7)+(y-4)*(y-4)<=4?0:255),"Brush radius depends on view zoom/pan");});
        run("canvas-DPR-1-1.25-2-overlay",[&]{canvas.fit();QList<QRgb> samples;for(double ratio:{1.,1.25,2.}){QImage target(QSize(qRound(canvas.width()*ratio),qRound(canvas.height()*ratio)),QImage::Format_ARGB32_Premultiplied);target.setDevicePixelRatio(ratio);target.fill(Qt::transparent);QPainter painter(&target);canvas.paint(&painter);painter.end();const auto center=canvas.viewPoint(7.5,4.5);samples<<target.pixel(int(center.x()*ratio),int(center.y()*ratio));require(target.save(root+QString("/overlay-dpr-%1.png").arg(ratio)),"Cannot preserve local CPU paint");}require(samples[0]==samples[1]&&samples[1]==samples[2],"DPR changed overlay sample or brush frame");});
        run("bounded-active-history",[&]{for(int i=0;i<145;++i)canvas.invertMask();const auto data=canvas.diagnostics();require(data.value("history_bytes").toInteger()<=128LL*1024*1024,"Undo exceeded memory cap");int count=0;while(canvas.canUndo()){canvas.undo();++count;}require(count<=128,"Small-image undo entries are unbounded");});
        run("async-temporary-save-reload",[&]{QVariantMap descriptor;const auto connection=QObject::connect(&canvas,&MaskCanvas::draftSaved,&app,[&](QVariantMap value){descriptor=value;});require(canvas.saveDraft(root),canvas.error());waitUntil([&]{return !canvas.busy();});QObject::disconnect(connection);require(!descriptor.isEmpty()&&!canvas.dirty(),"Draft save was not acknowledged");QImageReader reader(descriptor.value("mask_path").toString());const auto loaded=reader.read();QString error;require(validateBinaryMask(loaded,&error)&&equal(loaded,canvas.maskImage()),"Draft PNG is not identical binary pixels");require(hash(descriptor.value("mask_path").toString())==descriptor.value("mask_sha256"),"Draft SHA mismatch");});
        QImage rawPhoto(37,23,QImage::Format_RGB32);for(int y=0;y<rawPhoto.height();++y)for(int x=0;x<rawPhoto.width();++x)rawPhoto.setPixelColor(x,y,QColor((x*19+y*3)%256,(x*x+y*29)%256,(x*7+y*y)%256));
        QByteArray jpeg;QBuffer buffer(&jpeg);buffer.open(QIODevice::WriteOnly);require(rawPhoto.save(&buffer,"JPEG",100),"JPEG encoder unavailable");
        for(int orientation=1;orientation<=8;++orientation)run(QString("EXIF-orientation-%1-asymmetric-pixels").arg(orientation),[&,orientation]{
            const auto file=root+QString("/EXIF-%1-асимметрия.jpg").arg(orientation);write(file,withExif(jpeg,orientation));const auto before=hash(file);QImageReader rawReader(file);rawReader.setAutoTransform(false);const auto raw=rawReader.read();require(!raw.isNull(),"Raw JPEG decode failed");QImageReader reader(file);reader.setAutoTransform(true);const auto transform=int(reader.transformation());const auto upright=reader.read();const auto expectedSize=orientation>=5?QSize(raw.height(),raw.width()):raw.size();require(upright.size()==expectedSize,"EXIF size normalization failed");
            for(int y=0;y<raw.height();++y)for(int x=0;x<raw.width();++x)require(upright.pixel(oriented(x,y,raw.width(),raw.height(),orientation))==raw.pixel(x,y),"EXIF transform is mirrored/rotated incorrectly");
            canvas.clear(true);QVariantMap metadata{{"image_id",before},{"sha256",before},{"display_path",file},{"raw_width",raw.width()},{"raw_height",raw.height()},{"width",upright.width()},{"height",upright.height()},{"qt_orientation",transform}};require(canvas.loadPhoto(metadata,"","",true),canvas.error());waitUntil([&]{return !canvas.busy();});require(canvas.error().isEmpty()&&canvas.imageSize()==expectedSize,canvas.error());canvas.setMode("exclude");canvas.addPolygonPoint(1,1);canvas.addPolygonPoint(expectedSize.width()-2,3);canvas.addPolygonPoint(4,expectedSize.height()-2);require(canvas.fillPolygon(),canvas.error());require(hash(file)==before,"Source photograph was modified");
            const auto rawMask=obliq::photo_masks::uprightMaskToRaw(canvas.maskImage(),transform,raw.size());
            for(int y=0;y<raw.height();++y)for(int x=0;x<raw.width();++x){const auto at=oriented(x,y,raw.width(),raw.height(),orientation);require(rawMask.constScanLine(y)[x]==canvas.maskImage().constScanLine(at.y())[at.x()],"Worker inverse-EXIF mask disagrees with independent raw pixel mapping");}
        });
        run("missing-mask-is-not-white-fallback",[&]{canvas.clear(true);const auto file=root+"/EXIF-1-асимметрия.jpg";const auto sha=hash(file);QVariantMap metadata{{"image_id",sha},{"sha256",sha},{"display_path",file},{"raw_width",37},{"raw_height",23},{"width",37},{"height",23},{"qt_orientation",0}};require(canvas.loadPhoto(metadata,root+"/missing.png",QString(64,'0'),false),canvas.error());waitUntil([&]{return !canvas.busy();});require(!canvas.error().isEmpty()&&canvas.imageId().isEmpty(),"Missing published mask became white");});
        const QJsonObject report{{"schema_version",1},{"state","passed"},{"cases",cases},{"count",cases.size()},{"executable_sha256",hash(QCoreApplication::applicationFilePath())},{"os_input_sent",false},{"gpu_used",false},{"scope","Shared CPU raster math, active-frame lifecycle, local PNG handoff, all eight actual JPEG EXIF orientations, logical-pixel viewport and CPU DPR paint. Production QML/worker publication is a separate acceptance."}};
        write(root+"/report.json",QJsonDocument(report).toJson());qInfo().noquote()<<root+"/report.json";return 0;
    }catch(const std::exception &e){write(root+"/report.json",QJsonDocument(QJsonObject{{"state","failed"},{"error",QString::fromUtf8(e.what())},{"cases",cases}}).toJson());qCritical()<<e.what();return 1;}
}
