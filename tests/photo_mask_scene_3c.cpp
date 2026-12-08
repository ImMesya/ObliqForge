#include "../src/qualification/photo_mask_warp.h"
#include <QCoreApplication>
#include <QtEndian>
#include <array>
#include <bit>

namespace {
void expect(bool value,const QString &message){if(!value)throw std::runtime_error(message.toStdString());}
struct Scene {
    QByteArray data;
    void u32(quint32 value){std::array<uchar,4>b{};qToLittleEndian(value,b.data());data.append(reinterpret_cast<char*>(b.data()),4);}
    void u64(quint64 value){std::array<uchar,8>b{};qToLittleEndian(value,b.data());data.append(reinterpret_cast<char*>(b.data()),8);}
    void f64(double value){u64(std::bit_cast<quint64>(value));}
    void f32(float value){u32(std::bit_cast<quint32>(value));}
    void str(const QString &value){const auto bytes=value.toUtf8();u64(bytes.size());data+=bytes;}
    void identity(int n){for(int i=0;i<n*n;++i)f64(i%(n+1)==0?1:0);}
    Scene(const QString &image,const QString &mask){
        data="MVSI";u32(7);u32(0);u64(1);str("platform");u64(1);str("camera");str("RGB");
        u32(8);u32(6);identity(3);identity(3);f64(0);f64(0);f64(0);
        u64(1);identity(3);f64(0);f64(0);f64(0);u64(1);str(image);str(mask);
        u32(0);u32(0);u32(0);u32(1);f32(1);f32(2);f32(3);u64(0);
        for(int i=0;i<6;++i)u64(0); // points/normals/colors; lines/normals/colors
        identity(4);identity(3);for(int i=0;i<6;++i)f64(0);
    }
};
void save(const QString &path,const QByteArray &data){QFile file(path);expect(file.open(QIODevice::WriteOnly|QIODevice::NewOnly)&&file.write(data)==data.size(),"Cannot write new fixture");}
void preparation(const QDir &root){
    expect(root.mkpath("prepare/undistorted/images")&&root.mkpath("prepare/undistorted/masks")&&root.mkpath("dense"),"Cannot create test paths");
    QDir prep(root.filePath("prepare")),u(prep.filePath("undistorted"));
    QImage image(8,6,QImage::Format_RGB888);image.fill(Qt::black);expect(image.save(u.filePath("images/a.png"),"PNG"),"Cannot save test RGB");
    QImage mask(8,6,QImage::Format_Grayscale8);mask.fill(255);expect(mask.save(u.filePath("masks/a.mask.png"),"PNG"),"Cannot save mask");
    writeJson(u.filePath("masks/mask-warp-report.json"),{{"status","passed"},{"images",QJsonArray{QJsonObject{
        {"image_name","a.png"},{"output_mask","a.mask.png"},{"output_mask_sha256",sha256(u.filePath("masks/a.mask.png"))}}}}});
    QJsonObject files;
    for(const QString &name:{"images/a.png","masks/a.mask.png","masks/mask-warp-report.json"})files[name]=sha256(u.filePath(name));
    writeJson(prep.filePath("undistorted-files.json"),files);
    writeJson(prep.filePath("report.json"),{{"input_fingerprint",sha256(prep.filePath("undistorted-files.json"))}});
}
}

int main(int argc,char **argv){
    QCoreApplication app(argc,argv);if(argc!=2)return 2;QDir root(QString::fromLocal8Bit(argv[1]));
    if(root.exists()||!QDir().mkpath(root.absolutePath()))return 3;QJsonArray results;
    try{
        const QDir original(root.filePath("original"));preparation(original);
        const Scene relative("../prepare/undistorted/images/a.png","../prepare/undistorted/masks/a.mask.png");
        for(const QString &name:{"original","restored"}){
            QDir current(root.filePath(name));if(name!="original")preparation(current);
            const QString scene=current.filePath("dense/dense.mvs");save(scene,relative.data);
            const auto report=verifyPhotoMaskSceneBindings(scene,QDir(current.filePath("prepare/undistorted")));
            expect(report["status"]=="passed"&&report["absolute_input_paths"].toInt()==0,"Relative binding failed");
            results.append(QJsonObject{{"case",name+"_relative"},{"status","passed"},{"scene_sha256",sha256(scene)}});
        }
        const QMap<QString,QString> bad{{"stale_absolute_mask","PHOTO_MASK_SCENE_BINDING_MISMATCH"},
            {"missing_mask_name","PHOTO_MASK_SCENE_BINDING_MISMATCH"},{"changed_current_mask","PHOTO_MASK_SHARED_INPUT_CHANGED"}};
        for(auto it=bad.cbegin();it!=bad.cend();++it){
            QDir current(root.filePath(it.key()));preparation(current);QString mask="../prepare/undistorted/masks/a.mask.png";
            if(it.key()=="stale_absolute_mask")mask=original.filePath("prepare/undistorted/masks/a.mask.png");
            if(it.key()=="missing_mask_name")mask="";
            const auto scene=current.filePath("dense/dense.mvs");save(scene,Scene("../prepare/undistorted/images/a.png",mask).data);
            if(it.key()=="changed_current_mask"){QImage changed(8,6,QImage::Format_Grayscale8);changed.fill(0);expect(changed.save(current.filePath("prepare/undistorted/masks/a.mask.png"),"PNG"),"Cannot create own changed fixture");}
            bool failed=false;
            try{verifyPhotoMaskSceneBindings(scene,QDir(current.filePath("prepare/undistorted")));}
            catch(const PipelineFailure &error){expect(error.code==it.value(),"Unexpected scene error: "+error.code);failed=true;}
            expect(failed,"Stale/corrupt binding accepted");results.append(QJsonObject{{"case",it.key()},{"status","passed"},{"expected_error",it.value()}});
        }
        writeJson(root.filePath("report.json"),{{"schema_version",1},{"status","passed"},{"cases",results},
            {"scope","MVSI strict current-workspace path/hash binding, including same-byte stale absolute mask rejection"}});return 0;
    }catch(const std::exception &error){writeJson(root.filePath("report.json"),{{"schema_version",1},{"status","failed"},{"cases",results},{"error",QString::fromUtf8(error.what())}});return 1;}
}
