#include "roi_scene.h"

#include <QCryptographicHash>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QVector>
#include <QtEndian>
#include <array>
#include <bit>
#include <cmath>
#include <cstring>
#include <limits>
#include <stdexcept>

namespace {
// Layout is pinned to OpenMVS 2.4.0 libs/MVS/Interface.h, MVSI_PROJECT_VER=7.
// All lengths are uint64, integer fields are little-endian on the pinned host,
// and floats/doubles are serialized without padding. No upstream deserializer
// is used: it allocates from unchecked counts and does not enforce exact EOF.
class Reader {
public:
    explicit Reader(const QString &path) : file(path) {
        require(file.open(QIODevice::ReadOnly), "Cannot open scene");
        require(file.size() >= 12, "Truncated header");
        size = quint64(file.size());
        data = file.map(0, file.size());
        require(data != nullptr, "Cannot map scene read-only");
    }
    ~Reader() { if (data) file.unmap(data); }
    void require(bool ok, const QString &message) const {
        if (!ok) throw std::runtime_error(("ROI_SCENE_INVALID: " + message + "; " + file.fileName()).toStdString());
    }
    const uchar *take(quint64 bytes) {
        require(bytes <= size - offset, "Truncated field or invalid length");
        const auto *value = data + offset;
        offset += bytes;
        return value;
    }
    quint32 u32() { return qFromLittleEndian<quint32>(take(4)); }
    quint64 u64() { return qFromLittleEndian<quint64>(take(8)); }
    double f64() {
        const auto value = std::bit_cast<double>(u64());
        require(std::isfinite(value), "Nonfinite double");
        return value;
    }
    float f32() {
        const auto value = std::bit_cast<float>(u32());
        require(std::isfinite(value), "Nonfinite float");
        return value;
    }
    void doubles(quint64 count) {
        require(count <= (size-offset)/8, "Invalid double array length");
        while (count--) f64();
    }
    void floats(quint64 count) {
        require(count <= (size-offset)/4, "Invalid float array length");
        while (count--) f32();
    }
    quint64 count(quint64 minimumBytes) {
        const auto value = u64();
        require(value <= (size-offset)/minimumBytes, "Invalid array count");
        return value;
    }
    void string(bool nonempty = false) {
        const auto length = u64();
        require(length <= 32768 && (!nonempty || length), "Invalid string length");
        const auto *value = take(length);
        require(std::memchr(value, 0, size_t(length)) == nullptr, "Embedded NUL in string");
    }
    void views(quint64 imageCount) {
        const auto n = count(8);
        for (quint64 index=0; index<n; ++index) {
            require(u32() < imageCount, "Point/line view references an unknown image");
            f32();
        }
    }
    void normals(quint64 parentCount) {
        const auto n = count(12);
        require(n == 0 || n == parentCount, "Normal array does not match its geometry");
        floats(n*3);
    }
    void colors(quint64 parentCount) {
        const auto n = count(3);
        require(n == 0 || n == parentCount, "Color array does not match its geometry");
        take(n*3);
    }
    void finish() const { require(offset == size, "Trailing data after the OBB"); }
    qint64 bytes() const { return qint64(size); }
    QString hash() const {
        return QString::fromLatin1(QCryptographicHash::hash(
            QByteArrayView(reinterpret_cast<const char *>(data), qsizetype(size)), QCryptographicHash::Sha256).toHex());
    }
private:
    QFile file;
    uchar *data = nullptr;
    quint64 size = 0, offset = 0;
};
QJsonArray values(const std::array<double, 15> &box, int first, int count) {
    QJsonArray result;
    for (int i=first; i<first+count; ++i) result.append(box[size_t(i)]);
    return result;
}
}

QJsonObject inspectRoiScene(const QString &path) {
    Reader input(path);
    if (std::memcmp(input.take(4), "MVSI", 4) != 0)
        throw std::runtime_error("ROI_SCENE_UNSUPPORTED: Only the pinned MVSI interface format is supported");
    const auto version = input.u32();
    if (version != 7)
        throw std::runtime_error("ROI_SCENE_UNSUPPORTED: Expected pinned MVSI version 7");
    input.require(input.u32() == 0, "Nonzero reserved header bytes");

    const auto platforms = input.count(24);
    input.require(platforms > 0 && platforms <= std::numeric_limits<quint32>::max(), "Invalid platform count");
    QVector<QPair<quint64,quint64>> platformSizes;
    quint64 cameraTotal = 0, poseTotal = 0;
    for (quint64 i=0; i<platforms; ++i) {
        input.string();
        const auto cameras = input.count(192);
        input.require(cameras <= std::numeric_limits<quint32>::max(), "Too many cameras");
        for (quint64 j=0; j<cameras; ++j) {
            input.string(); // name
            input.string(); // band name, version > 3
            const auto width = input.u32(), height = input.u32();
            input.require((width == 0) == (height == 0), "Inconsistent optional image resolution");
            input.doubles(21); // K(9), R(9), C(3)
        }
        const auto poses = input.count(96);
        input.require(poses <= std::numeric_limits<quint32>::max(), "Too many poses");
        input.doubles(poses*12);
        platformSizes.append({cameras, poses});
        cameraTotal += cameras;
        poseTotal += poses;
    }
    const auto images = input.count(52);
    input.require(images > 0 && images <= std::numeric_limits<quint32>::max(), "Invalid image count");
    for (quint64 i=0; i<images; ++i) {
        input.string(true); // image name
        input.string(); // mask name, version > 4
        const auto platform = input.u32(), camera = input.u32(), pose = input.u32();
        input.require(platform < platforms, "Image references an unknown platform");
        input.require(camera < platformSizes[platform].first && pose < platformSizes[platform].second,
                      "Image references an unknown camera or uncalibrated pose");
        input.u32(); // optional global image ID, version > 2
        input.floats(3); // minimum, average and maximum depths, version > 6
        const auto neighbors = input.count(24);
        for (quint64 j=0; j<neighbors; ++j) {
            input.require(input.u32() < images, "Neighbor references an unknown image");
            input.u32(); // shared points
            input.floats(4); // scale, angle, area and score
        }
    }
    const auto points = input.count(20);
    for (quint64 i=0; i<points; ++i) {
        input.floats(3);
        input.views(images);
    }
    input.normals(points);
    input.colors(points);
    const auto lines = input.count(32);
    for (quint64 i=0; i<lines; ++i) {
        input.floats(6);
        input.views(images);
    }
    input.normals(lines);
    input.colors(lines);
    input.doubles(16); // transform, version > 1
    std::array<double, 15> box{};
    for (auto &value : box) value = input.f64(); // OBB, version > 5
    input.finish();

    bool bounded = true, canonical = true;
    for (int i=0; i<3; ++i) bounded = bounded && box[9+i] < box[12+i];
    for (int i=0; i<9; ++i) canonical = canonical && box[i] == (i%4 == 0 ? 1.0 : 0.0);
    for (int i=9; i<15; ++i) canonical = canonical && box[i] == 0.0;
    return {{"format","MVSI"},{"version",int(version)},{"bounded",bounded},{"canonical_unbounded",canonical},
            {"obb",QJsonObject{{"rotation_row_major",values(box,0,9)},{"minimum",values(box,9,3)},{"maximum",values(box,12,3)}}},
            {"platforms",qint64(platforms)},{"cameras",qint64(cameraTotal)},{"poses",qint64(poseTotal)},
            {"images",qint64(images)},{"points",qint64(points)},{"lines",qint64(lines)},
            {"bytes",input.bytes()},{"sha256",input.hash()},{"exact_eof",true},
            {"scope","Pinned calibrated MVSI v7 interface; native/compressed MVS archives are rejected"}};
}

void requireUnboundedScene(const QString &path) {
    const auto result = inspectRoiScene(path);
    if (!result["canonical_unbounded"].toBool())
        throw std::runtime_error(("ROI_SCENE_BOUNDED: Disabled ROI policy requires the canonical unbounded scene; " + path).toStdString());
}
