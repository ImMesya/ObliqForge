#include "projections.h"

#include <array>
#include <cmath>
#include <limits>
#include <QtEndian>

namespace {
using Vec = std::array<double, 3>;
constexpr double tolerancePx = 0.05;  // Strict enough to detect a half-pixel conversion error.

class BinaryTable {
public:
    explicit BinaryTable(const QString &path) : file(path), stream(&file) {
        check(file.open(QIODevice::ReadOnly), "Cannot open " + path);
        stream.setByteOrder(QDataStream::LittleEndian);
    }
    template<class T> T read() {
        T value{};
        stream >> value;
        check(stream.status() == QDataStream::Ok, "Truncated " + file.fileName());
        return value;
    }
    quint64 count(int minimumRecordBytes) {
        const auto n = read<quint64>();
        check(n <= quint64(file.bytesAvailable()) / minimumRecordBytes, "Invalid record count: " + file.fileName());
        return n;
    }
    void skip(qint64 bytes) {
        check(bytes >= 0 && bytes <= file.bytesAvailable() && file.seek(file.pos() + bytes),
              "Invalid seek in " + file.fileName());
    }
    QString name() {
        QByteArray name;
        for (auto ch = read<quint8>(); ch; ch = read<quint8>()) {
            check(name.size() < 32768, "Invalid image name");
            name += char(ch);
        }
        return QDir::fromNativeSeparators(QString::fromUtf8(name));
    }
    void finish() { check(file.atEnd(), "Unexpected trailing data in " + file.fileName()); }
private:
    QFile file;
    QDataStream stream;
};

struct Camera { QSize size; double fx, fy, cx, cy; };
QHash<quint32, Camera> cameras(const QDir &sparse) {
    BinaryTable table(sparse.filePath("cameras.bin"));
    QHash<quint32, Camera> result;
    const auto n = table.count(48);
    for (quint64 i = 0; i < n; ++i) {
        const auto id = table.read<quint32>(), model = table.read<quint32>();
        check(!result.contains(id) && model <= 1, "Expected unique undistorted pinhole camera");
        const auto w = table.read<quint64>(), h = table.read<quint64>();
        check(w && h && w <= INT_MAX && h <= INT_MAX, "Invalid camera resolution");
        const auto fx = table.read<double>(), fy = model == 1 ? table.read<double>() : fx;
        const auto cx = table.read<double>(), cy = table.read<double>();
        check(fx > 0 && fy > 0 && std::isfinite(fx + fy + cx + cy), "Invalid camera intrinsics");
        result.insert(id, {QSize(int(w),int(h)),fx,fy,cx,cy});
    }
    table.finish();
    return result;
}

struct Pixel { double x, y; quint64 point; };
struct Image {
    std::array<double,4> q;
    Vec t;
    quint32 camera;
    QString name;
    QVector<Pixel> projected;
};
QHash<quint32, Image> images(const QDir &sparse, bool readGeneratedPixels) {
    BinaryTable table(sparse.filePath("images.bin"));
    QHash<quint32, Image> result;
    const auto n = table.count(73);
    for (quint64 i = 0; i < n; ++i) {
        const auto id = table.read<quint32>();
        Image img;
        for (auto &value : img.q) value = table.read<double>();
        for (auto &value : img.t) value = table.read<double>();
        img.camera = table.read<quint32>();
        img.name = table.name();
        const auto pixels = table.count(24);
        if (readGeneratedPixels) {
            img.projected.reserve(qsizetype(pixels));
            for (quint64 j = 0; j < pixels; ++j)
                img.projected.append({table.read<double>(),table.read<double>(),table.read<quint64>()});
        } else {
            table.skip(qint64(pixels * 24));
        }
        check(!result.contains(id) && !img.name.isEmpty(), "Invalid or duplicate image ID");
        result.insert(id, std::move(img));
    }
    table.finish();
    return result;
}

QSet<quint32> readTrack(BinaryTable &table) {
    table.skip(11); // RGB, then the double reprojection error.
    QSet<quint32> views;
    const auto count = table.count(8);
    for (quint64 j = 0; j < count; ++j) {
        views.insert(table.read<quint32>());
        table.skip(4); // POINT2D_IDX gets reassigned by the exporter.
    }
    return views;
}

QVector<Vec> controlPoints(const QDir &original, const QDir &exported) {
    BinaryTable source(original.filePath("points3D.bin")), back(exported.filePath("points3D.bin"));
    const auto n = source.count(51);
    check(n && n == back.count(51), "Sparse point count changed in MVS");
    QVector<Vec> result;
    result.reserve(qsizetype(n));
    for (quint64 i = 0; i < n; ++i) {
        source.skip(8); // InterfaceCOLMAP 2.4.0 remaps original IDs to their input record ordinal.
        check(back.read<quint64>() == i, "Unrecognized OpenMVS point ordering");
        Vec xyz;
        for (auto &value : xyz) {
            value = source.read<double>();
            check(std::isfinite(value) && double(float(value)) == back.read<double>(),
                  "Sparse point coordinate changed in MVS");
        }
        check(readTrack(source) == readTrack(back), "Point visibility changed in MVS");
        result.append(xyz);
    }
    source.finish();
    back.finish();
    return result;
}

// Work with the source images' encoded dimensions; EXIF display rotation is irrelevant here.
QSize encodedSize(const QString &path) {
    QFile file(path);
    check(file.open(QIODevice::ReadOnly), "Missing undistorted image: " + path);
    const auto header = file.peek(24);
    if (header.startsWith(QByteArray::fromHex("89504e470d0a1a0a")) &&
        header.size() == 24 && header.mid(12,4) == "IHDR")
        return {int(qFromBigEndian<quint32>(header.constData()+16)),int(qFromBigEndian<quint32>(header.constData()+20))};
    QDataStream stream(&file);
    quint16 signature{};
    stream >> signature;
    check(signature == 0xffd8, "Expected JPEG/PNG image: " + path);
    while (!file.atEnd()) {
        quint8 prefix{}, marker{};
        stream >> prefix >> marker;
        check(prefix == 0xff, "Invalid JPEG marker: " + path);
        while (marker == 0xff && stream.status() == QDataStream::Ok) stream >> marker;
        quint16 size{};
        stream >> size;
        check(size >= 2 && size-2 <= file.bytesAvailable(), "Invalid JPEG segment: " + path);
        if (marker >= 0xc0 && marker <= 0xcf && marker != 0xc4 && marker != 0xc8 && marker != 0xcc) {
            quint8 precision{}; quint16 height{}, width{};
            stream >> precision >> height >> width;
            check(stream.status() == QDataStream::Ok && width && height, "Invalid JPEG dimensions");
            return {width,height};
        }
        check(marker != 0xda && file.seek(file.pos()+size-2), "JPEG has no frame header");
    }
    throw std::runtime_error("JPEG has no frame header");
}

Vec cross(const Vec &u, const Vec &v) {
    return {u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]};
}
Vec cameraPosition(const Image &image, const Vec &world) {
    const Vec axis{image.q[1], image.q[2], image.q[3]};
    const auto a = cross(axis, world), b = cross(axis, a);
    Vec position;
    for (int i=0; i<3; ++i)
        position[i] = world[i] + 2*(image.q[0]*a[i] + b[i]) + image.t[i];
    return position;
}
} // namespace

QJsonObject compareProjections(const QDir &original, const QDir &exported, const QDir &photoDir) {
    const auto sourceCams = cameras(original), backCams = cameras(exported);
    const auto sourceImages = images(original,false), backImages = images(exported,true);
    const auto points = controlPoints(original,exported);
    check(sourceImages.size() && sourceImages.size() == backImages.size(), "MVS image count mismatch");
    QJsonArray views;
    qint64 samples = 0, outside = 0;
    double maximum = 0, sumSquared = 0;
    QList<quint32> ids = sourceImages.keys();
    std::sort(ids.begin(), ids.end());
    for (auto id : ids) {
        const auto &src = sourceImages.find(id).value();
        const auto found = backImages.find(id);
        check(found != backImages.end() && sourceCams.contains(src.camera), "Missing source camera or image ID");
        const auto &back = found.value();
        check(back.name == src.name && backCams.contains(back.camera), "Image name or camera assignment changed: " + src.name);
        check(QFileInfo(src.name).isRelative() && !QStringList(src.name.split('/')).contains(".."),
              "Invalid undistorted image name");
        const auto path = QFileInfo(photoDir.filePath(src.name)).canonicalFilePath();
        const auto root = photoDir.canonicalPath() + "/";
        check(!path.isEmpty() && path.startsWith(root), "Image outside undistorted workspace");
        const auto &cam = sourceCams.find(src.camera).value(), &backCam = backCams.find(back.camera).value();
        check(cam.size == backCam.size && cam.size == encodedSize(path), "Image dimensions changed: " + src.name);
        check(std::abs(cam.fx - backCam.fx) < tolerancePx && std::abs(cam.fy - backCam.fy) < tolerancePx &&
              std::abs(cam.cx - backCam.cx) < tolerancePx && std::abs(cam.cy - backCam.cy) < tolerancePx,
              "Pinhole intrinsics changed: " + src.name);
        qint64 inside = 0;
        double worst = 0;
        for (const auto &observed : back.projected) {
            check(observed.point < quint64(points.size()) && std::isfinite(observed.x) && std::isfinite(observed.y),
                  "Invalid MVS projection");
            const auto position = cameraPosition(src, points[qsizetype(observed.point)]);
            check(std::isfinite(position[2]), "Invalid reference pose");
            if (position[2] <= 0) { ++outside; continue; }
            const double x = cam.fx*position[0]/position[2] + cam.cx, y = cam.fy*position[1]/position[2] + cam.cy;
            check(std::isfinite(x) && std::isfinite(y), "Invalid reference projection");
            if (x < 0 || y < 0 || x >= cam.size.width() || y >= cam.size.height()) { ++outside; continue; }
            const auto delta = std::hypot(x-observed.x, y-observed.y);
            check(delta <= tolerancePx, QString("Projection mismatch %1 px on %2, exported point %3")
                  .arg(delta,0,'g',8).arg(src.name).arg(observed.point));
            ++inside;
            sumSquared += delta*delta;
            worst = std::max(worst, delta);
        }
        check(inside > 0, "No in-frame control projections: " + src.name);
        samples += inside;
        maximum = std::max(maximum, worst);
        views.append(QJsonObject{{"id",qint64(id)},{"name",src.name},{"in_frame",inside},{"max_error_px",worst}});
    }
    return {{"status","passed"},{"source","COLMAP undistorted world points vs InterfaceCOLMAP reprojection of scene.mvs"},
            {"images",views},{"control_points",points.size()},{"projections",samples},{"outside_or_behind",outside},
            {"max_error_px",maximum},{"rms_error_px",std::sqrt(sumSquared/samples)},{"tolerance_px",tolerancePx}};
}

QJsonObject verifyProjections(Run &run, const QDir &undistorted, const QString &scenePath) {
    try {
        const auto imported = run.dir.absoluteFilePath(scenePath);
        const auto folder = run.dir.filePath("projection-roundtrip");
        check(run.dir.mkpath("projection-roundtrip"), "Cannot create projection output directory");
        run.execute("roundtrip-export","InterfaceCOLMAP",{"--input-file",imported,"--output-file",folder,
                    "--image-folder",undistorted.absoluteFilePath("images"),"--working-folder",QFileInfo(imported).absolutePath(),
                    "--binary","1","--force-points","1"});
        return compareProjections(QDir(undistorted.filePath("sparse")),QDir(QDir(folder).filePath("sparse")),
                                  QDir(undistorted.filePath("images")));
    } catch (const std::exception &error) {
        run.report["projections"] = QJsonObject{{"status","failed"},{"error",QString::fromUtf8(error.what())}};
        run.save();
        throw;
    }
}
