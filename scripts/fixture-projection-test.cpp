#include "projections.h"
#include <cmath>
#include <cstdio>
#include <optional>

int main(int argc, char **argv) {
    QCoreApplication app(argc,argv);
    std::optional<Run> recording;
    try {
        const auto args = app.arguments();
        check(args.size() == 3, "Expected test directory and qualified profile");
        const QDir root(args[1]), model(root.filePath("model")), sparse(model.filePath("sparse"));
        check(root.mkpath("model/sparse") && root.mkpath("model/images"), "Cannot create test workspace");
        const auto output = [&](QString name, const auto &write) {
            QFile file(sparse.filePath(name));
            check(file.open(QIODevice::WriteOnly | QIODevice::NewOnly), "Cannot create " + name);
            QDataStream stream(&file);
            stream.setByteOrder(QDataStream::LittleEndian);
            write(stream);
            check(stream.status() == QDataStream::Ok, "Cannot write " + name);
        };
        output("cameras.bin", [](QDataStream &out) {
            out << quint64(1) << quint32(17) << qint32(1) << quint64(128) << quint64(96)
                << 106.0 << 111.0 << 62.0 << 49.0;
        });
        output("images.bin", [&](QDataStream &out) {
            out << quint64(2);
            for (quint32 id : {7u,42u}) {
                const auto name = QString("photo-%1.png").arg(id);
                check(QFile::copy(root.filePath("pattern.png"), model.filePath("images/"+name)), "Cannot copy test PNG");
                const double angle = id == 7 ? 0.31 : -0.22;
                out << id << std::cos(angle) << 0.0 << 0.0 << std::sin(angle)
                    << (id == 7 ? 0.08 : -0.14) << 0.16 << -0.25 << quint32(17);
                const auto bytes = name.toUtf8();
                out.writeRawData(bytes.constData(),int(bytes.size()+1));
                out << quint64(3);
                for (quint64 point : {5u,21u,107u}) out << 60.0 << 48.0 << point;
            }
        });
        output("points3D.bin", [](QDataStream &out) {
            out << quint64(3);
            quint32 i = 0;
            for (quint64 id : {5u,21u,107u}) {
                out << id << 0.1*double(i) << -0.5+double(i)*0.4 << 3.1+0.2*double(i)
                    << quint8(255) << quint8(127) << quint8(64) << 0.1 << quint64(2)
                    << quint32(7) << i << quint32(42) << i;
                ++i;
            }
        });
        Run &run = recording.emplace(root.absolutePath(),args[2],"projection_smoke");
        run.execute("synthetic-import","InterfaceCOLMAP",{"-i",model.absolutePath(),
                    "--image-folder",model.filePath("images"),"-o",root.filePath("scene.mvs")});
        run.report["projections"] = verifyProjections(run,model,root.filePath("scene.mvs"));
        check(run.report["projections"].toObject()["projections"].toInt() == 6, "Missing synthetic projections");
        const QDir intact(root.filePath("projection-roundtrip/sparse")), back(root.filePath("shifted-pixel"));
        check(root.mkdir("shifted-pixel"), "Cannot create negative test directory");
        for (QString name : {"cameras.bin","images.bin","points3D.bin"})
            check(QFile::copy(intact.filePath(name),back.filePath(name)), "Cannot copy negative fixture");
        QFile pixels(back.filePath("images.bin"));
        check(pixels.open(QIODevice::ReadWrite), "Cannot inject test error");
        // Header + first ID, quaternion, translation, camera ID, null-terminated name, count.
        const int offset = 8+4+32+24+4+int(QByteArray("photo-7.png").size())+1+8;
        QDataStream data(&pixels);
        data.setByteOrder(QDataStream::LittleEndian);
        check(pixels.seek(offset),"Missing exported image");
        double x{};
        data >> x;
        check(pixels.seek(offset),"Cannot modify control point");
        data << x+0.5;
        pixels.close();
        bool rejected = false;
        try {
            compareProjections(sparse,back,QDir(model.filePath("images")));
        } catch (const std::exception &err) {
            const auto message = QString::fromUtf8(err.what());
            rejected = message.startsWith("Projection mismatch");
            run.report["injected_shift_failure"] = message;
        }
        check(rejected,"Failed to detect a half-pixel reprojection shift");
        run.finish("completed");
    } catch (const std::exception &err) {
        if (recording) recording->finish("failed",QString::fromUtf8(err.what()));
        std::fprintf(stderr,"%s\n",err.what());
        return 1;
    }
}
