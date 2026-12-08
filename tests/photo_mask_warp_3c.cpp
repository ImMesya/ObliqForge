#include "../src/qualification/photo_mask_warp.h"
#include <QCoreApplication>
#include <functional>

namespace {
void expect(bool condition, const QString &message) {
    if (!condition) throw std::runtime_error(message.toStdString());
}
void rejects(const QString &code, const std::function<void()> &call) {
    try { call(); } catch (const PipelineFailure &error) {
        expect(error.code == code, "Wrong failure code: " + error.code);
        return;
    }
    throw std::runtime_error("Expected typed rejection");
}
void cameraFile(const QDir &directory, quint32 id, quint32 model, QSize size, const QVector<double> &parameters) {
    QFile file(directory.filePath("cameras.bin"));
    expect(file.open(QIODevice::WriteOnly | QIODevice::NewOnly), "Cannot create camera fixture");
    QDataStream stream(&file); stream.setByteOrder(QDataStream::LittleEndian);
    stream << quint64(1) << id << model << quint64(size.width()) << quint64(size.height());
    for (double value : parameters) stream << value;
}
void imageFile(const QDir &directory, quint32 camera, const QString &name) {
    QFile file(directory.filePath("images.bin"));
    expect(file.open(QIODevice::WriteOnly | QIODevice::NewOnly), "Cannot create image fixture");
    QDataStream stream(&file); stream.setByteOrder(QDataStream::LittleEndian);
    stream << quint64(1) << quint32(17);
    for (double value : {1.,0.,0.,0.,0.,0.,0.}) stream << value;
    stream << camera;
    const auto bytes = name.toUtf8();
    expect(stream.writeRawData(bytes.constData(),bytes.size()) == bytes.size(), "Cannot write image name");
    stream << quint8(0) << quint64(0);
}
}

int main(int argc, char **argv) {
    QCoreApplication application(argc, argv);
    if (argc==6 && QString::fromLocal8Bit(argv[1])=="--workspace") {
        try {
            const auto report=warpPhotoMaskWorkspace(QDir(QString::fromLocal8Bit(argv[2])),
                QDir(QString::fromLocal8Bit(argv[3])),QDir(QString::fromLocal8Bit(argv[4])),
                QDir(QString::fromLocal8Bit(argv[5])));
            QTextStream(stdout)<<QJsonDocument(report).toJson(QJsonDocument::Compact)<<Qt::endl;
            return 0;
        } catch (const std::exception &error) {
            QTextStream(stderr)<<QString::fromUtf8(error.what())<<Qt::endl;
            return 1;
        }
    }
    if (argc != 2) return 2;
    const QDir root(QString::fromLocal8Bit(argv[1]));
    if (root.exists() || !QDir().mkpath(root.absolutePath())) return 3;
    QJsonArray checks;
    try {
        QImage white(QSize(64,64), QImage::Format_Grayscale8); white.fill(255);
        const PhotoMaskCamera identity{1,"PINHOLE",white.size(),{8,8,20.5,20.5}};
        const auto identical = warpPhotoMask(white,identity,identity);
        expect(identical.report["valid_pixels"].toInteger() == 63*63, "Pinned bilinear validity edge convention changed");
        expect(identical.mask.constScanLine(0)[20] == 0 && identical.mask.constScanLine(20)[63] == 0 && identical.mask.constScanLine(63)[0] == 255,
               "COLMAP FreeImage inverted-y edge validity mismatch");
        checks.append(QJsonObject{{"name","identity_and_exact_bilinear_bounds"},{"status","passed"},{"valid_pixels",63*63}});
        struct Known { QString name; QVector<double> p; QPoint sample; };
        const QList<Known> known{{"SIMPLE_PINHOLE",{8,20.5,20.5},{28,24}},
            {"PINHOLE",{8,12,20.5,20.5},{28,26}},
            {"SIMPLE_RADIAL",{8,20.5,20.5,.2},{30,25}},
            {"RADIAL",{8,20.5,20.5,.2,.08},{31,26}}};
        const PhotoMaskCamera target{7,"PINHOLE",{9,7},{4,4,.5,.5}};
        for (const auto &item : known) {
            auto mask = white.copy(); mask.scanLine(item.sample.y())[item.sample.x()] = 0;
            const PhotoMaskCamera source{3,item.name,white.size(),item.p};
            const auto output = warpPhotoMask(mask,source,target);
            expect(output.mask.constScanLine(2)[4] == 0 && output.validity.constScanLine(2)[4] == 255,
                   "Hand-computed nonzero distortion/focal projection differs: " + item.name);
            const PhotoMaskCamera resized{7,"PINHOLE",{5,4},{2,2,.5,.5}};
            const auto resizeOutput = warpPhotoMask(mask,source,resized);
            expect(resizeOutput.mask.constScanLine(1)[2] == 0 && resizeOutput.validity.constScanLine(1)[2] == 255,
                   "Final camera resize projection differs: " + item.name);
            checks.append(QJsonObject{{"name","known_projection_"+item.name},{"status","passed"},
                {"source_pixel",QJsonArray{item.sample.x(),item.sample.y()}},{"final_pixel",QJsonArray{4,2}},
                {"resized_final_pixel",QJsonArray{2,1}}});
        }
        auto gray = white.copy(); gray.scanLine(1)[1]=127;
        rejects("INVALID_PHOTO_MASK",[&]{warpPhotoMask(gray,identity,identity);});
        rejects("INVALID_PHOTO_MASK",[&]{warpPhotoMask(white.convertToFormat(QImage::Format_RGBA8888),identity,identity);});
        auto unsupported = identity; unsupported.model="OPENCV";
        rejects("UNSUPPORTED_MASK_CAMERA_MODEL",[&]{warpPhotoMask(white,unsupported,identity);});
        auto distortedTarget = identity; distortedTarget.model="SIMPLE_RADIAL"; distortedTarget.parameters={8,20.5,20.5,.2};
        rejects("UNSUPPORTED_MASK_CAMERA_MODEL",[&]{warpPhotoMask(white,identity,distortedTarget);});
        checks.append(QJsonObject{{"name","gray_alpha_and_unsupported_models_rejected"},{"status","passed"}});

        for (const QString &directory : {"original", "undistorted/sparse", "undistorted/images", "input-masks"})
            expect(root.mkpath(directory),"Cannot create fixture directory");
        const QDir original(root.filePath("original")), undistorted(root.filePath("undistorted")),
            targetSparse(undistorted.filePath("sparse")), masks(root.filePath("input-masks"));
        const QString imageName = QString::fromUtf8("photo_\xCE\xB1.png");
        cameraFile(original,3,2,white.size(),{8,20.5,20.5,.2});
        cameraFile(targetSparse,7,1,target.size,target.parameters);
        imageFile(original,3,imageName); imageFile(targetSparse,7,imageName);
        expect(white.save(masks.filePath(imageName+".png"),"PNG"),"Cannot write source mask");
        QImage targetRgb(target.size,QImage::Format_RGB888); targetRgb.fill(Qt::black);
        expect(targetRgb.save(undistorted.filePath("images/"+imageName),"PNG"),"Cannot write target image");
        const auto inputHash=sha256(masks.filePath(imageName+".png"));
        const QDir outputs(root.filePath("warped"));
        const auto summary=warpPhotoMaskWorkspace(original,undistorted,masks,outputs);
        expect(summary["status"]=="passed" && !summary.contains("images") && summary["image_count"].toInt()==1,
               "Compact workspace summary invalid");
        const auto full=readJson(outputs.filePath("mask-warp-report.json"));
        const auto item=full["images"].toArray().first().toObject();
        expect(item["output_mask"]==QString::fromUtf8("photo_\xCE\xB1.mask.png") &&
               item["input_mask_sha256"]==inputHash && sha256(masks.filePath(imageName+".png"))==inputHash,
               "Mask naming or immutable input binding differs");
        expect(QImage(outputs.filePath(item["output_mask"].toString())).size()==target.size,
               "Actual output dimensions differ from final camera");
        rejects("MASK_OUTPUT_EXISTS",[&]{warpPhotoMaskWorkspace(original,undistorted,masks,outputs);});
        checks.append(QJsonObject{{"name","binary_model_workspace_unicode_actual_dimensions_and_immutable_output"},
            {"status","passed"},{"summary",summary}});
        writeJson(root.filePath("report.json"),{{"schema_version",1},{"status","passed"},{"checks",checks},
            {"scope","Native helper and model-file fixtures; actual COLMAP CLI comparison is separate"}});
        return 0;
    } catch (const std::exception &error) {
        writeJson(root.filePath("report.json"),{{"schema_version",1},{"status","failed"},{"checks",checks},
            {"error",QString::fromUtf8(error.what())}});
        return 1;
    }
}
