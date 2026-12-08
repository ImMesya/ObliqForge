#include "photo_mask_warp.h"

#include <QtEndian>
#include <bit>
#include <cmath>
#include <functional>

namespace {
void require(bool condition, const QString &code, const QString &message) {
    if (!condition) throw PipelineFailure(code,message);
}
class DepthReader {
public:
    explicit DepthReader(const QString &path) : file(path), stream(&file) {
        require(file.open(QIODevice::ReadOnly),"PHOTO_MASK_DEPTH_MISSING","Cannot open " + path);
        stream.setByteOrder(QDataStream::LittleEndian);
    }
    template<class T> T read() {
        T value{}; stream >> value;
        require(stream.status()==QDataStream::Ok,"INVALID_PHOTO_MASK_DEPTH","Truncated " + file.fileName());
        return value;
    }
    float f32() { return std::bit_cast<float>(read<quint32>()); }
    QByteArray bytes(qint64 count) {
        require(count>=0 && count<=file.bytesAvailable(),"INVALID_PHOTO_MASK_DEPTH","Invalid size in " + file.fileName());
        auto result=file.read(count);
        require(result.size()==count,"INVALID_PHOTO_MASK_DEPTH","Truncated " + file.fileName());
        return result;
    }
    qint64 remaining() const { return file.bytesAvailable(); }
private:
    QFile file;
    QDataStream stream;
};
}

QJsonObject verifyPhotoMaskedDepthMaps(const QDir &workspace, const QDir &maskDirectory) {
    const QString warpPath=maskDirectory.filePath("mask-warp-report.json");
    const auto warp=readJson(warpPath);
    require(warp["status"]=="passed" && warp["policy"]=="colmap-final-camera-ray-nearest-binary/1",
            "INVALID_PHOTO_MASK_WARP_REPORT","Unsupported or failed mask-warp receipt");
    QHash<QString,QJsonObject> masks;
    for (const auto &value : warp["images"].toArray()) {
        const auto item=value.toObject();
        const QString image=item["image_name"].toString(), maskName=item["output_mask"].toString();
        require(!image.isEmpty() && QFileInfo(image).fileName()==image &&
                !masks.contains(image.toCaseFolded()) && QFileInfo(maskName).fileName()==maskName &&
                !maskName.isEmpty(),"INVALID_PHOTO_MASK_WARP_REPORT","Invalid mask-image mapping");
        require(sha256(maskDirectory.filePath(maskName))==item["output_mask_sha256"].toString(),
                "PHOTO_MASK_CORRUPT","Warped mask no longer matches its receipt: " + maskName);
        masks.insert(image.toCaseFolded(),item);
    }
    require(!masks.isEmpty(),"INVALID_PHOTO_MASK_WARP_REPORT","No mapped masks");
    const auto files=workspace.entryInfoList({"*.dmap"},QDir::Files|QDir::NoSymLinks,QDir::Name);
    require(!files.isEmpty(),"PHOTO_MASK_DEPTH_MISSING","No actual OpenMVS depth maps to verify");
    QSet<QString> measured;
    QJsonArray reports;
    qint64 ignoredPixels=0, keepPixels=0, positiveKept=0;
    for (const auto &info : files) {
        DepthReader reader(info.absoluteFilePath());
        const auto magic=reader.read<quint16>();
        const auto flags=reader.read<quint8>(); reader.read<quint8>();
        const auto imageWidth=reader.read<quint32>(),imageHeight=reader.read<quint32>();
        const auto width=reader.read<quint32>(),height=reader.read<quint32>();
        const float dMin=reader.f32(),dMax=reader.f32();
        require(magic==0x5244 && (flags&1) && !(flags&0xf0) && width && height &&
                width<=imageWidth && height<=imageHeight && width<=INT_MAX && height<=INT_MAX &&
                std::isfinite(dMin) && std::isfinite(dMax),
                "INVALID_PHOTO_MASK_DEPTH","Invalid DR header: " + info.fileName());
        const auto nameLength=reader.read<quint16>();
        const auto nameBytes=reader.bytes(nameLength);
        const QString rawName=QString::fromUtf8(nameBytes);
        require(rawName.toUtf8()==nameBytes && !rawName.contains(QChar(0)),"INVALID_PHOTO_MASK_DEPTH","Invalid depth image name");
        const QString imageName=QFileInfo(QDir::fromNativeSeparators(rawName)).fileName();
        require(masks.contains(imageName.toCaseFolded()),"PHOTO_MASK_DEPTH_MAPPING_MISMATCH","Unmapped depth image: " + imageName);
        const auto numberIds=reader.read<quint32>();
        require(numberIds && numberIds<256,"INVALID_PHOTO_MASK_DEPTH","Invalid depth view IDs");
        const auto referenceId=reader.read<quint32>();
        reader.bytes(qint64(numberIds-1)*4);
        for (int i=0;i<21;++i)
            require(std::isfinite(reader.read<double>()),"INVALID_PHOTO_MASK_DEPTH","Nonfinite depth camera");
        const qint64 count=qint64(width)*height;
        const int bytesPerPixel=4+((flags&2)?12:0)+((flags&4)?4:0)+((flags&8)?4:0);
        require(count<=INT_MAX && reader.remaining()==count*bytesPerPixel,"INVALID_PHOTO_MASK_DEPTH","Truncated or trailing DR payload: " + info.fileName());
        const auto maskItem=masks.value(imageName.toCaseFolded());
        const QImage mask(maskDirectory.filePath(maskItem["output_mask"].toString()));
        require(!mask.isNull() && mask.format()==QImage::Format_Grayscale8,
                "INVALID_PHOTO_MASK","Cannot decode canonical warped mask");
        QByteArray ignored(count,Qt::Uninitialized);
        qint64 ignoredCount=0, validCount=0;
        // OpenCV INTER_NEAREST uses floor(dst * (1 / (dstSize/srcSize))).
        const double scaleX=1.0/(double(width)/mask.width()),scaleY=1.0/(double(height)/mask.height());
        for (quint32 y=0;y<height;++y) {
            const auto row=mask.constScanLine(qMin(int(std::floor(y*scaleY)),mask.height()-1));
            for (quint32 x=0;x<width;++x) {
                const auto value=row[qMin(int(std::floor(x*scaleX)),mask.width()-1)];
                require(value==0 || value==255,"INVALID_PHOTO_MASK","Warped mask is not binary");
                ignored[qint64(y)*width+x]=value==0;
                ignoredCount+=value==0;
            }
        }
        qint64 leakDepth=0,leakNormal=0,leakConfidence=0;
        auto scan=[&](int components,qint64 &leaks,bool depth) {
            for (quint32 y=0;y<height;++y) {
                const auto row=reader.bytes(qint64(width)*components*4);
                for (quint32 x=0;x<width;++x) {
                    bool leaked=false;
                    for (int component=0;component<components;++component) {
                        const auto bits=qFromLittleEndian<quint32>(row.constData()+(qint64(x)*components+component)*4);
                        const float value=std::bit_cast<float>(bits);
                        require(std::isfinite(value) && (!depth || value>=0),"INVALID_PHOTO_MASK_DEPTH","Nonfinite or negative depth payload");
                        if (ignored[qint64(y)*width+x]) leaked|=value!=0.f;
                        else if (depth && value>0) ++validCount;
                    }
                    leaks+=leaked;
                }
            }
        };
        scan(1,leakDepth,true);
        if (flags&2) scan(3,leakNormal,false);
        if (flags&4) scan(1,leakConfidence,false);
        if (flags&8) reader.bytes(count*4);
        require(leakDepth==0 && leakNormal==0 && leakConfidence==0,"PHOTO_MASK_DEPTH_LEAK",
                QString("Ignored depth pixels were restored in %1: depth=%2 normal=%3 confidence=%4")
                    .arg(info.fileName()).arg(leakDepth).arg(leakNormal).arg(leakConfidence));
        reports.append(QJsonObject{{"file",info.fileName()},{"sha256",sha256(info.absoluteFilePath())},
            {"image_name",imageName},{"reference_view_id",qint64(referenceId)},
            {"width",qint64(width)},{"height",qint64(height)},{"mask_width",mask.width()},{"mask_height",mask.height()},
            {"mask_sha256",maskItem["output_mask_sha256"]},{"ignored_pixels",ignoredCount},
            {"kept_pixels",count-ignoredCount},{"positive_kept_depth_pixels",validCount},
            {"ignored_depth_nonzero",leakDepth},{"ignored_normal_nonzero",leakNormal},{"ignored_confidence_nonzero",leakConfidence},
            {"normal_present",bool(flags&2)},{"confidence_present",bool(flags&4)},{"status","passed"}});
        measured.insert(imageName.toCaseFolded());
        ignoredPixels+=ignoredCount; keepPixels+=count-ignoredCount; positiveKept+=validCount;
    }
    QJsonArray absent;
    auto names=masks.keys(); names.sort();
    for (const auto &name : names) if (!measured.contains(name)) absent.append(masks[name]["image_name"]);
    return {{"schema_version",1},{"policy","openmvs-dr-masked-zero/1"},{"status","passed"},
        {"mask_warp_report_sha256",sha256(warpPath)},{"depth_map_files",reports.size()},
        {"images_with_depth",measured.size()},{"mapped_images",masks.size()},{"images_without_depth",absent},
        {"ignored_pixels",ignoredPixels},{"kept_pixels",keepPixels},{"positive_kept_depth_pixels",positiveKept},
        {"mask_resize","OpenCV INTER_NEAREST floor mapping"},{"postprocess_dmaps_required",0},
        {"scope","Saved reference depth, normal and confidence; not descriptor or neighbor-patch sampling"},
        {"images",reports}};
}
