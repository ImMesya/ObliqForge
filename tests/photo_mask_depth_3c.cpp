#include "../src/qualification/photo_mask_warp.h"
#include <QCoreApplication>
#include <bit>

namespace {
void expect(bool value,const QString &message) { if (!value) throw std::runtime_error(message.toStdString()); }
void makeCase(const QDir &root,const QString &variant) {
    expect(root.mkpath("masks") && root.mkpath("depth"),"Cannot create new fixture");
    QImage mask(8,6,QImage::Format_Grayscale8); mask.fill(255);
    for (int y=0;y<6;++y) for (int x=0;x<4;++x) mask.scanLine(y)[x]=0;
    const QString maskPath=root.filePath("masks/a.mask.png");
    expect(mask.save(maskPath,"PNG"),"Cannot write fixture mask");
    const QString maskHash=sha256(maskPath);
    QJsonArray masks;
    for (const QString &name : {"a.png","b.png"}) masks.append(QJsonObject{{"image_name",name},
        {"output_mask","a.mask.png"},{"output_mask_sha256",maskHash}});
    writeJson(root.filePath("masks/mask-warp-report.json"),{{"status","passed"},
        {"policy","colmap-final-camera-ray-nearest-binary/1"},{"images",masks}});
    if (variant=="corrupt_mask") {
        mask.scanLine(0)[0]=255;
        expect(mask.save(maskPath,"PNG"),"Cannot create corruption fixture");
    }
    if (variant=="missing_depth") return;
    QFile file(root.filePath("depth/depth0001.dmap"));
    expect(file.open(QIODevice::WriteOnly|QIODevice::NewOnly),"Cannot create DR fixture");
    QDataStream stream(&file); stream.setByteOrder(QDataStream::LittleEndian);
    stream << quint16(0x5244) << quint8(7) << quint8(0) << quint32(4) << quint32(3) << quint32(4) << quint32(3);
    auto f32=[&](float value){stream << std::bit_cast<quint32>(value);};
    f32(1);f32(3);
    const QByteArray name=variant=="unmapped_image"?"../images/other.png":"../images/a.png";
    stream << quint16(name.size());stream.writeRawData(name.constData(),name.size());
    stream << quint32(2) << quint32(1) << quint32(2);
    for (int i=0;i<21;++i) stream << (i<18 && i%4==0?1.:0.);
    for (int i=0;i<12;++i) f32(i%4<2 ? (variant=="leaked_depth" && i==0?2.f:0.f) : 2.f);
    for (int i=0;i<12;++i) for (int c=0;c<3;++c)
        f32(i%4<2 ? (variant=="leaked_normal" && i==0 && c==2?1.f:0.f) : (c==2?1.f:0.f));
    for (int i=0;i<12;++i) f32(i%4<2 ? (variant=="leaked_confidence" && i==0?1.f:0.f) : 1.f);
    file.close();
    if (variant=="truncated") {
        expect(file.open(QIODevice::ReadWrite),"Cannot open own corruption fixture");
        expect(file.resize(file.size()-1),"Cannot truncate own corruption fixture");
    }
}
}

int main(int argc,char **argv) {
    QCoreApplication app(argc,argv);
    if (argc!=2) return 2;
    QDir root(QString::fromLocal8Bit(argv[1]));
    if (root.exists() || !QDir().mkpath(root.absolutePath())) return 3;
    QJsonArray results;
    try {
        const QMap<QString,QString> cases{{"valid",""},{"leaked_depth","PHOTO_MASK_DEPTH_LEAK"},
            {"leaked_normal","PHOTO_MASK_DEPTH_LEAK"},{"leaked_confidence","PHOTO_MASK_DEPTH_LEAK"},
            {"truncated","INVALID_PHOTO_MASK_DEPTH"},{"unmapped_image","PHOTO_MASK_DEPTH_MAPPING_MISMATCH"},
            {"corrupt_mask","PHOTO_MASK_CORRUPT"},{"missing_depth","PHOTO_MASK_DEPTH_MISSING"}};
        for (auto it=cases.cbegin();it!=cases.cend();++it) {
            QDir current(root.filePath(it.key())); makeCase(current,it.key());
            bool rejected=false;
            try {
                const auto report=verifyPhotoMaskedDepthMaps(QDir(current.filePath("depth")),QDir(current.filePath("masks")));
                expect(it.value().isEmpty(),"Expected typed depth rejection");
                expect(report["status"]=="passed" && report["depth_map_files"].toInt()==1 &&
                       report["ignored_pixels"].toInteger()==6 && report["positive_kept_depth_pixels"].toInteger()==6 &&
                       report["images_without_depth"].toArray()==QJsonArray{"b.png"},"Valid DR audit metrics differ");
                writeJson(current.filePath("audit.json"),report);
            } catch (const PipelineFailure &error) {
                expect(error.code==it.value(),"Unexpected typed error: " + error.code);
                rejected=true;
            }
            results.append(QJsonObject{{"case",it.key()},{"expected_error",it.value()},{"rejected",rejected},{"status","passed"}});
        }
        writeJson(root.filePath("report.json"),{{"schema_version",1},{"status","passed"},{"cases",results},
            {"scope","Analytic DR parser/mask-zero regression; actual native CPU/CUDA reconstruction is separate"}});
        return 0;
    } catch (const std::exception &error) {
        writeJson(root.filePath("report.json"),{{"schema_version",1},{"status","failed"},{"cases",results},
            {"error",QString::fromUtf8(error.what())}});
        return 1;
    }
}
