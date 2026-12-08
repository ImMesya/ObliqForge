#include "photo_mask_warp.h"

#include <QImageReader>
#include <QtEndian>
#include <array>
#include <cmath>
#include <limits>

namespace {
constexpr auto policy = "colmap-final-camera-ray-nearest-binary/1";

void require(bool condition, const QString &code, const QString &message) {
    if (!condition) throw PipelineFailure(code, message);
}

struct Intrinsics { double fx, fy, cx, cy, k1, k2; };

Intrinsics intrinsics(const PhotoMaskCamera &camera, bool target) {
    const auto &p = camera.parameters;
    const int expected = camera.model == "SIMPLE_PINHOLE" ? 3 :
        (camera.model == "PINHOLE" || camera.model == "SIMPLE_RADIAL") ? 4 :
        camera.model == "RADIAL" ? 5 : 0;
    require(expected && (!target || camera.model == "PINHOLE" || camera.model == "SIMPLE_PINHOLE"),
            "UNSUPPORTED_MASK_CAMERA_MODEL", "Unsupported mask camera model: " + camera.model);
    require(p.size() == expected && camera.size.width() > 0 && camera.size.height() > 0,
            "INVALID_MASK_CAMERA", "Invalid camera parameters or dimensions");
    for (double value : p)
        require(std::isfinite(value), "INVALID_MASK_CAMERA", "Nonfinite camera parameter");
    const bool pinhole = camera.model == "PINHOLE";
    Intrinsics result{p[0], pinhole ? p[1] : p[0], p[pinhole ? 2 : 1], p[pinhole ? 3 : 2],
        camera.model == "SIMPLE_RADIAL" || camera.model == "RADIAL" ? p[3] : 0.0,
        camera.model == "RADIAL" ? p[4] : 0.0};
    require(result.fx > 0 && result.fy > 0, "INVALID_MASK_CAMERA", "Nonpositive camera focal length");
    return result;
}

QJsonObject cameraJson(const PhotoMaskCamera &camera) {
    QJsonArray parameters;
    for (double value : camera.parameters) parameters.append(value);
    return {{"camera_id", qint64(camera.id)}, {"model", camera.model},
        {"width", camera.size.width()}, {"height", camera.size.height()}, {"parameters", parameters}};
}

// This intentionally follows projections.cpp's bounded COLMAP binary-reader
// pattern. Its private pinhole-only parser cannot read pre-undistortion models.
class BinaryTable {
public:
    explicit BinaryTable(const QString &path) : file(path), stream(&file) {
        require(file.open(QIODevice::ReadOnly), "MASK_CAMERA_MODEL_MISSING", "Cannot read " + path);
        stream.setByteOrder(QDataStream::LittleEndian);
    }
    template<class T> T read() {
        T value{};
        stream >> value;
        require(stream.status() == QDataStream::Ok, "INVALID_MASK_CAMERA_MODEL", "Truncated " + file.fileName());
        return value;
    }
    quint64 count(int minimumBytes) {
        const auto value = read<quint64>();
        require(value <= quint64(file.bytesAvailable()) / minimumBytes,
                "INVALID_MASK_CAMERA_MODEL", "Invalid count in " + file.fileName());
        return value;
    }
    void skip(qint64 bytes) {
        require(bytes >= 0 && bytes <= file.bytesAvailable() && file.seek(file.pos() + bytes),
                "INVALID_MASK_CAMERA_MODEL", "Invalid seek in " + file.fileName());
    }
    QString name() {
        QByteArray bytes;
        for (auto ch = read<quint8>(); ch; ch = read<quint8>()) {
            require(bytes.size() < 32768, "INVALID_MASK_CAMERA_MODEL", "Oversized image name");
            bytes += char(ch);
        }
        const QString value = QString::fromUtf8(bytes);
        require(value.toUtf8() == bytes && !value.isEmpty() && value != "." && value != ".." &&
                !value.contains('/') && !value.contains('\\') && !value.contains(':'),
                "INVALID_MASK_IMAGE_NAME", "Expected a flat, normalized computational image name");
        return value;
    }
    void finish() {
        require(file.atEnd(), "INVALID_MASK_CAMERA_MODEL", "Trailing bytes in " + file.fileName());
    }
private:
    QFile file;
    QDataStream stream;
};

QHash<quint32, PhotoMaskCamera> readCameras(const QDir &directory, bool target) {
    BinaryTable table(directory.filePath("cameras.bin"));
    QHash<quint32, PhotoMaskCamera> cameras;
    const auto count = table.count(48);
    const QStringList models{"SIMPLE_PINHOLE", "PINHOLE", "SIMPLE_RADIAL", "RADIAL"};
    const int parameterCounts[]{3,4,4,5};
    for (quint64 i = 0; i < count; ++i) {
        const auto id = table.read<quint32>(), model = table.read<quint32>();
        require(model < 4 && (!target || model < 2), "UNSUPPORTED_MASK_CAMERA_MODEL",
                "Unsupported COLMAP mask camera model ID " + QString::number(model));
        const auto width = table.read<quint64>(), height = table.read<quint64>();
        require(width && height && width <= INT_MAX && height <= INT_MAX && !cameras.contains(id),
                "INVALID_MASK_CAMERA_MODEL", "Invalid or duplicate camera record");
        PhotoMaskCamera camera{id, models[int(model)], QSize(int(width), int(height)), {}};
        for (int j = 0; j < parameterCounts[model]; ++j) camera.parameters.append(table.read<double>());
        intrinsics(camera, target);
        cameras.insert(id, camera);
    }
    table.finish();
    return cameras;
}

struct ImageRecord { quint32 camera; QString name; std::array<double,7> pose; };
QMap<quint32, ImageRecord> readImages(const QDir &directory) {
    BinaryTable table(directory.filePath("images.bin"));
    QMap<quint32, ImageRecord> images;
    QSet<QString> names;
    const auto count = table.count(73);
    for (quint64 i = 0; i < count; ++i) {
        const auto id = table.read<quint32>();
        ImageRecord image;
        for (double &value : image.pose) {
            value = table.read<double>();
            require(std::isfinite(value), "INVALID_MASK_CAMERA_MODEL", "Nonfinite image pose");
        }
        image.camera = table.read<quint32>();
        image.name = table.name();
        const auto points = table.count(24);
        table.skip(qint64(points * 24));
        require(!images.contains(id) && !names.contains(image.name.toCaseFolded()),
                "INVALID_MASK_CAMERA_MODEL", "Duplicate image ID or case-insensitive name");
        names.insert(image.name.toCaseFolded());
        images.insert(id, image);
    }
    table.finish();
    return images;
}

QImage readBinaryPng(const QString &path) {
    QFile file(path);
    require(file.open(QIODevice::ReadOnly), "PHOTO_MASK_MISSING", "Cannot read photo mask: " + path);
    const auto header = file.peek(29);
    require(header.size() == 29 && header.startsWith(QByteArray::fromHex("89504e470d0a1a0a")) &&
            header.mid(12,4) == "IHDR" && quint8(header[24]) == 8 && quint8(header[25]) == 0,
            "INVALID_PHOTO_MASK", "Photo mask must be an 8-bit single-channel PNG without alpha");
    QImageReader reader(&file, "png");
    reader.setAutoTransform(false);
    QImage image = reader.read();
    require(!image.isNull() && image.format() == QImage::Format_Grayscale8,
            "INVALID_PHOTO_MASK", "Cannot decode canonical photo mask: " + path);
    return image;
}

void saveNewPng(const QImage &image, const QString &path) {
    require(!QFileInfo::exists(path), "MASK_OUTPUT_EXISTS", "Preserving existing output: " + path);
    QSaveFile file(path);
    file.setDirectWriteFallback(false);
    require(file.open(QIODevice::WriteOnly) && image.save(&file, "PNG") && file.commit(),
            "MASK_WRITE_FAILED", "Cannot write warped photo mask: " + path);
}
}

PhotoMaskWarpResult warpPhotoMask(const QImage &mask, const PhotoMaskCamera &source,
                                  const PhotoMaskCamera &target) {
    const auto s = intrinsics(source, false), t = intrinsics(target, true);
    require(!mask.isNull() && mask.format() == QImage::Format_Grayscale8 && mask.size() == source.size,
            "INVALID_PHOTO_MASK", "Mask pixels must be canonical Grayscale8 in the source camera frame");
    qint64 sourceKeep = 0;
    for (int y = 0; y < mask.height(); ++y) {
        const auto row = mask.constScanLine(y);
        for (int x = 0; x < mask.width(); ++x) {
            require(row[x] == 0 || row[x] == 255, "INVALID_PHOTO_MASK", "Mask contains a nonbinary sample");
            sourceKeep += row[x] == 255;
        }
    }
    PhotoMaskWarpResult result{QImage(target.size, QImage::Format_Grayscale8),
                              QImage(target.size, QImage::Format_Grayscale8), {}};
    require(!result.mask.isNull() && !result.validity.isNull(), "MASK_ALLOCATION_FAILED", "Cannot allocate warped mask");
    result.mask.fill(0);
    result.validity.fill(0);
    qint64 valid = 0, keep = 0;
    for (int y = 0; y < target.size.height(); ++y) {
        auto output = result.mask.scanLine(y), validity = result.validity.scanLine(y);
        for (int x = 0; x < target.size.width(); ++x) {
            const double u = (x + 0.5 - t.cx) / t.fx, v = (y + 0.5 - t.cy) / t.fy;
            const double r2 = u*u + v*v, radial = s.k1*r2 + s.k2*r2*r2;
            const double sx = s.fx*(u + u*radial) + s.cx;
            const double sy = s.fy*(v + v*radial) + s.cy;
            if (!std::isfinite(sx) || !std::isfinite(sy)) continue;
            // COLMAP WarpImageBetweenCameras uses centers (0.5,0.5), then
            // Bitmap::InterpolateBilinear(sx-0.5,sy-0.5). Reproduce its
            // in-bounds support test, including FreeImage's inverted y axis.
            // This is geometric validity at the final camera ray, not a claim
            // to reproduce the RGB rescaling filter's complete support.
            const double bx = std::floor(sx - 0.5);
            const double by = std::floor(source.size.height() - 0.5 - sy);
            if (bx < 0 || bx + 1 >= source.size.width() || by < 0 || by + 1 >= source.size.height()) continue;
            const int ix = int(std::round(sx - 0.5)), iy = int(std::round(sy - 0.5));
            if (ix < 0 || iy < 0 || ix >= mask.width() || iy >= mask.height()) continue;
            validity[x] = 255;
            ++valid;
            output[x] = mask.constScanLine(iy)[ix];
            keep += output[x] == 255;
        }
    }
    const qint64 pixels = qint64(target.size.width()) * target.size.height();
    result.report = {{"policy", policy}, {"source_frame", "computational-raw-v1"},
        {"target_frame", "colmap_undistorted"}, {"sampling", "nearest_neighbor"},
        {"pixel_center", 0.5}, {"outside", "ignore"}, {"combination", "validity AND user_mask"},
        {"erosion_pixels", 0}, {"rgb_filter_support_equivalent", false},
        {"validity_scope", "COLMAP bilinear bounds at final camera ray"},
        {"source_camera", cameraJson(source)}, {"target_camera", cameraJson(target)},
        {"source_keep_pixels", sourceKeep}, {"output_pixels", pixels},
        {"valid_pixels", valid}, {"outside_pixels", pixels-valid}, {"keep_pixels", keep},
        {"ignored_pixels", pixels-keep}, {"status", "passed"}};
    return result;
}

QJsonObject warpPhotoMaskWorkspace(const QDir &sourceSparse, const QDir &undistorted,
                                   const QDir &sourceMasks, const QDir &outputMasks) {
    const QDir targetSparse(undistorted.filePath("sparse"));
    const auto sourceCameras = readCameras(sourceSparse, false), targetCameras = readCameras(targetSparse, true);
    const auto sourceImages = readImages(sourceSparse), targetImages = readImages(targetSparse);
    require(!sourceImages.isEmpty() && sourceImages.keys() == targetImages.keys(),
            "MASK_IMAGE_MAPPING_MISMATCH", "Source and undistorted image IDs differ");
    require(!outputMasks.exists() || outputMasks.entryList(QDir::AllEntries | QDir::Hidden | QDir::NoDotAndDotDot).isEmpty(),
            "MASK_OUTPUT_EXISTS", "Mask output directory is not empty; preserving it");
    require(QDir().mkpath(outputMasks.absolutePath()), "MASK_WRITE_FAILED", "Cannot create mask output directory");
    QSet<QString> outputNames;
    QJsonArray reports;
    qint64 totalKeep = 0, totalPixels = 0;
    for (auto it = sourceImages.cbegin(); it != sourceImages.cend(); ++it) {
        const auto &source = it.value();
        const auto &target = targetImages[it.key()];
        require(source.name == target.name && source.pose == target.pose &&
                sourceCameras.contains(source.camera) && targetCameras.contains(target.camera),
                "MASK_IMAGE_MAPPING_MISMATCH", "Changed image name/pose or missing camera");
        const QString fileName = QFileInfo(source.name).completeBaseName() + ".mask.png";
        require(!outputNames.contains(fileName.toCaseFolded()), "MASK_FILENAME_COLLISION", "Duplicate OpenMVS mask stem");
        outputNames.insert(fileName.toCaseFolded());
        const auto inputPath = sourceMasks.filePath(source.name + ".png");
        const auto outputPath = outputMasks.filePath(fileName);
        QImageReader targetReader(undistorted.filePath("images/" + target.name));
        targetReader.setAutoTransform(false);
        require(targetReader.size() == targetCameras[target.camera].size,
                "MASK_IMAGE_MAPPING_MISMATCH", "Actual undistorted image dimensions differ from its camera");
        auto warped = warpPhotoMask(readBinaryPng(inputPath), sourceCameras[source.camera], targetCameras[target.camera]);
        saveNewPng(warped.mask, outputPath);
        const QString validityName = QFileInfo(source.name).completeBaseName() + ".validity.png";
        saveNewPng(warped.validity, outputMasks.filePath(validityName));
        auto report = warped.report;
        report["image_id"] = qint64(it.key());
        report["image_name"] = source.name;
        report["input_mask_sha256"] = sha256(inputPath);
        report["output_mask"] = fileName;
        report["output_mask_sha256"] = sha256(outputPath);
        report["validity_mask"] = validityName;
        report["validity_mask_sha256"] = sha256(outputMasks.filePath(validityName));
        reports.append(report);
        totalKeep += report["keep_pixels"].toInteger();
        totalPixels += report["output_pixels"].toInteger();
    }
    const QJsonObject report{{"schema_version",1}, {"policy",policy}, {"status","passed"},
        {"source_cameras_sha256",sha256(sourceSparse.filePath("cameras.bin"))},
        {"source_images_sha256",sha256(sourceSparse.filePath("images.bin"))},
        {"target_cameras_sha256",sha256(targetSparse.filePath("cameras.bin"))},
        {"target_images_sha256",sha256(targetSparse.filePath("images.bin"))},
        {"image_count",reports.size()}, {"keep_pixels",totalKeep}, {"output_pixels",totalPixels},
        {"images",reports}};
    const QString reportPath = outputMasks.filePath("mask-warp-report.json");
    writeJson(reportPath, report);
    auto summary = report;
    summary.remove("images");
    summary["mapping_report"] = "mask-warp-report.json";
    summary["mapping_report_sha256"] = sha256(reportPath);
    return summary;
}
