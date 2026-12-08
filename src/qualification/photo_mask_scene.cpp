#include "photo_mask_warp.h"
#include "roi_scene.h"
#include <QtEndian>
#include <cstring>

namespace {
void require(bool condition,const QString &code,const QString &message) {
    if (!condition) throw PipelineFailure(code,message);
}
// Full MVSI v7 syntax/count/EOF validation is delegated to the existing ROI
// inspector; this reader only extracts the already validated image prefix.
class PrefixReader {
public:
    explicit PrefixReader(const QString &path) : file(path) {
        require(file.open(QIODevice::ReadOnly),"PHOTO_MASK_SCENE_MISSING","Cannot read scene");
    }
    QByteArray take(qint64 size) {
        require(size>=0 && size<=file.bytesAvailable(),"INVALID_PHOTO_MASK_SCENE","Truncated scene prefix");
        const auto data=file.read(size);
        require(data.size()==size,"INVALID_PHOTO_MASK_SCENE","Cannot read scene prefix");
        return data;
    }
    quint32 u32(){const auto data=take(4);return qFromLittleEndian<quint32>(data.constData());}
    quint64 u64(){const auto data=take(8);return qFromLittleEndian<quint64>(data.constData());}
    QString string(){const auto size=u64();require(size<=32768,"INVALID_PHOTO_MASK_SCENE","Oversized scene name");
        const auto data=take(qint64(size));const auto value=QString::fromUtf8(data);
        require(value.toUtf8()==data && !value.contains(QChar(0)),"INVALID_PHOTO_MASK_SCENE","Invalid scene name");return value;}
private:
    QFile file;
};
QString resolved(const QDir &base,const QString &path) {
    require(!path.isEmpty(),"PHOTO_MASK_SCENE_BINDING_MISMATCH","Empty image or mask path");
    const QFileInfo file(QDir::isAbsolutePath(path)?path:base.filePath(path));
    require(file.isFile() && !file.isSymLink() && !file.canonicalFilePath().isEmpty(),
            "PHOTO_MASK_SCENE_BINDING_MISMATCH","Missing or linked scene input: " + path);
    return QDir::cleanPath(QDir::fromNativeSeparators(file.canonicalFilePath()));
}
bool samePath(const QString &a,const QString &b) {
#ifdef Q_OS_WIN
    return a.compare(b,Qt::CaseInsensitive)==0;
#else
    return a==b;
#endif
}
}

QJsonObject verifyPhotoMaskSceneBindings(const QString &path,const QDir &undistorted) {
    const auto sceneValidation=inspectRoiScene(path);
    Q_UNUSED(sceneValidation);
    QDir preparation(undistorted.absolutePath());require(preparation.cdUp(),"PHOTO_MASK_SCENE_BINDING_MISMATCH","Missing preparation directory");
    const QString inventoryPath=preparation.filePath("undistorted-files.json");
    const auto preparationReport=readJson(preparation.filePath("report.json"));
    require(preparationReport["input_fingerprint"]==sha256(inventoryPath),
            "PHOTO_MASK_SHARED_INPUT_CHANGED","Shared inventory fingerprint changed");
    const auto inventory=readJson(inventoryPath);
    const QString warpRelative="masks/mask-warp-report.json";
    require(inventory[warpRelative]==sha256(undistorted.filePath(warpRelative)),
            "PHOTO_MASK_SHARED_INPUT_CHANGED","Shared mask mapping receipt changed");
    const auto warp=readJson(undistorted.filePath(warpRelative));
    require(warp["status"]=="passed","PHOTO_MASK_SCENE_BINDING_MISMATCH","Mask warp is not verified");
    QHash<QString,QJsonObject> expected;
    for (const auto &value:warp["images"].toArray()) {
        const auto item=value.toObject();const QString name=item["image_name"].toString();
        require(!name.isEmpty() && QFileInfo(name).fileName()==name && !expected.contains(name.toCaseFolded()),
                "PHOTO_MASK_SCENE_BINDING_MISMATCH","Invalid shared image mapping");
        expected.insert(name.toCaseFolded(),item);
    }
    PrefixReader reader(path);
    require(reader.take(4)=="MVSI" && reader.u32()==7 && reader.u32()==0,
            "INVALID_PHOTO_MASK_SCENE","Expected MVSI v7 scene");
    const auto platforms=reader.u64();
    for(quint64 i=0;i<platforms;++i) {
        reader.string();const auto cameras=reader.u64();
        for(quint64 j=0;j<cameras;++j){reader.string();reader.string();reader.take(8+21*8);}
        const auto poses=reader.u64();reader.take(qint64(poses)*12*8);
    }
    const auto count=reader.u64();
    require(count==quint64(expected.size()),"PHOTO_MASK_SCENE_BINDING_MISMATCH","Scene image count differs from shared masks");
    QSet<QString> seen;QJsonArray reports;int absolutePaths=0;
    const QDir sceneDirectory=QFileInfo(path).dir();
    for(quint64 i=0;i<count;++i) {
        const auto imagePath=reader.string(),maskPath=reader.string();
        const QString name=QFileInfo(QDir::fromNativeSeparators(imagePath)).fileName();
        require(expected.contains(name.toCaseFolded()) && !seen.contains(name.toCaseFolded()),
                "PHOTO_MASK_SCENE_BINDING_MISMATCH","Unknown or repeated scene image");
        seen.insert(name.toCaseFolded());const auto item=expected.value(name.toCaseFolded());
        const QString imageRelative="images/"+item["image_name"].toString();
        const QString maskRelative="masks/"+item["output_mask"].toString();
        const auto actualImage=resolved(sceneDirectory,imagePath),actualMask=resolved(sceneDirectory,maskPath);
        const auto wantedImage=resolved(undistorted,imageRelative),wantedMask=resolved(undistorted,maskRelative);
        require(samePath(actualImage,wantedImage) && samePath(actualMask,wantedMask),
                "PHOTO_MASK_SCENE_BINDING_MISMATCH","Serialized image/mask refers to another workspace: " + name);
        require(inventory.contains(imageRelative) && inventory.contains(maskRelative) &&
                inventory[imageRelative]==sha256(actualImage) && inventory[maskRelative]==sha256(actualMask) &&
                inventory[maskRelative]==item["output_mask_sha256"],"PHOTO_MASK_SHARED_INPUT_CHANGED","Scene input hash changed: " + name);
        absolutePaths+=QDir::isAbsolutePath(imagePath) || QDir::isAbsolutePath(maskPath);
        reports.append(QJsonObject{{"image_name",name},{"serialized_image",imagePath},{"serialized_mask",maskPath},
            {"image_sha256",inventory[imageRelative]},{"mask_sha256",inventory[maskRelative]},{"status","passed"}});
        reader.take(4*4+3*4); // platform, camera, pose, ID; min/average/max depth
        const auto scores=reader.u64();reader.take(qint64(scores)*6*4);
    }
    return {{"schema_version",1},{"policy","current-shared-photo-mask-scene-bindings/1"},{"status","passed"},
        {"scene_sha256",sha256(path)},{"shared_fingerprint",sha256(inventoryPath)},
        {"images_checked",reports.size()},{"absolute_input_paths",absolutePaths},
        {"scope","Serialized paths resolve exactly to current verified shared image and mask files"},{"images",reports}};
}
