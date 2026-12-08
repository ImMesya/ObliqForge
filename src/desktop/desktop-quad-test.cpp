#include "viewer.h"
#include "logging.h"
#include <QGuiApplication>
#include <limits>
#include <stdexcept>

namespace {
void check(bool value,const char *message){if(!value)throw std::runtime_error(message);}
void write(const QString &path,const QByteArray &bytes){QFile f(path);check(f.open(QIODevice::WriteOnly)&&f.write(bytes)==bytes.size(),"Cannot write fixture");}
QString sha(const QString &path){QFile f(path);check(f.open(QIODevice::ReadOnly),"Cannot read fixture");QCryptographicHash h(QCryptographicHash::Sha256);check(h.addData(&f),"Cannot hash fixture");return QString::fromLatin1(h.result().toHex());}
QJsonObject fixture(const QString &dir,const QString &fault){
    check(QDir().mkpath(dir),"Cannot create fixture");
    write(dir+"/model.obj","mtllib model.mtl\nv 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nvn 0 0 1\nusemtl surface\nf 1/1/1 2/2/1 3/3/1\nf 1/1/1 3/3/1 4/4/1\n");
    write(dir+"/model.mtl","newmtl surface\nKd 1 1 1\nd 1\nmap_Kd color.png\n");
    QImage image(2,2,QImage::Format_RGBA8888);image.fill(Qt::gray);check(image.save(dir+"/color.png"),"Cannot save texture");
    float edges[]{0,0,0,1,0,0, 1,0,0,1,1,0, 1,1,0,0,1,0, 0,1,0,0,0,0};
    if(fault=="nonfinite")edges[0]=std::numeric_limits<float>::quiet_NaN();
    if(fault=="zero-edge")edges[3]=0;
    QString wirePath="native-edges.bin";if(fault=="valid-nested"){check(QDir().mkdir(dir+"/roundtrip"),"Cannot create nested wire fixture");wirePath="roundtrip/native-edges.bin";}
    write(dir+"/"+wirePath,QByteArray(reinterpret_cast<const char*>(edges),fault=="short"?sizeof(edges)-4:sizeof(edges)));
    QJsonObject files;for(const auto &name:QStringList{"model.obj","model.mtl","color.png",wirePath})files[name]=sha(dir+"/"+name);
    if(fault=="unregistered")files.remove(wirePath);
    QJsonObject wire{{"path",fault=="traversal"?"../native-edges.bin":wirePath},{"format",fault=="format"?"triangles":"float32le xyzxyz per native undirected polygon edge"},{"edge_count",fault=="count"?5:4},{"space",fault=="frame"?"source before scale":"display coordinates"}};
    QJsonObject topology{{"geometry_vertices",4},{"faces",1},{"quads",fault=="no-quads"?0:1},{"triangles",0},{"ngons",0},{"render_triangles",2},{"render_vertices",QJsonValue::Null}};
    const auto id=QUuid::createUuid().toString(QUuid::WithoutBraces);QJsonObject display{{"obj","model.obj"}};if(fault!="missing")display["native_wire"]=wire;
    QJsonObject manifest{{"schema_version",1},{"artifact_id",id},{"kind",fault=="master-wire"?"master":"quad_mesh"},{"files",files},{"display",display},{"native_topology",topology}};
    write(dir+"/manifest.json",QJsonDocument(manifest).toJson());
    if(fault=="damaged-hash")write(dir+"/"+wirePath,"broken after inventory");
    return {{"artifact_id",id},{"directory",dir},{"obj_path",dir+"/model.obj"},{"manifest_path",dir+"/manifest.json"},{"manifest_sha256",sha(dir+"/manifest.json")}};
}
}
int main(int argc,char **argv)try{
    useDesktopUtf8Diagnostics();QGuiApplication app(argc,argv);check(app.arguments().size()==2,"Usage: obliqforge-quad-viewer-test NEW_TEST_PARENT");
    const auto root=QDir(app.arguments()[1]).absoluteFilePath("desktop-quad-parser-"+QUuid::createUuid().toString(QUuid::WithoutBraces));QJsonArray results;
    for(const auto &name:QStringList{"valid","valid-nested","nonfinite","zero-edge","short","unregistered","traversal","format","count","frame","no-quads","missing","master-wire","damaged-hash"}){
        const auto artifact=fixture(root+"/"+name,name);const auto scene=loadViewerScene(artifact);const bool valid=name.startsWith("valid");
        check(valid?scene.error.isEmpty():!scene.error.isEmpty(),qPrintable("Unexpected native wire parser result: "+name+" "+scene.error));
        if(valid){check(scene.triangles==2&&scene.nativeTopology["quads"].toInt()==1&&scene.nativeEdges.size()==96,"Native/render counts were conflated");
            const auto *v=reinterpret_cast<const float*>(scene.nativeEdges.constData());
            for(int i=0;i<4;++i)check(v[i*6]==v[i*6+3]||v[i*6+1]==v[i*6+4],"Triangulation diagonal leaked into native wire");}
        results.append(QJsonObject{{"case",name},{"passed",true},{"error",scene.error}});
    }
    Viewer viewer;QEventLoop loop;QTimer timer;timer.setSingleShot(true);QObject::connect(&viewer,&Viewer::loaded,&loop,&QEventLoop::quit);QObject::connect(&timer,&QTimer::timeout,&loop,&QEventLoop::quit);
    auto artifact=fixture(root+"/lifecycle","valid");timer.start(5000);viewer.load(artifact);loop.exec();
    check(viewer.nativeWireGeometry()&&viewer.nativeEdgeCount()==4&&viewer.nativeWireGeometry()->primitiveType()==QQuick3DGeometry::PrimitiveType::Lines,"Native lines did not reach QML geometry");
    viewer.clear();check(!viewer.nativeWireGeometry()&&viewer.nativeEdgeCount()==0&&viewer.parts().isEmpty(),"Old native wire survived artifact switch");
    results.append(QJsonObject{{"case","native-line-geometry-and-clear"},{"passed",true}});
    write(root+"/report.json",QJsonDocument(QJsonObject{{"schema_version",1},{"state","passed"},{"cases",results}}).toJson());qInfo().noquote()<<root+"/report.json";return 0;
}catch(const std::exception &e){qCritical()<<e.what();return 1;}
