#include "viewer.h"
#include "logging.h"
#include <QGuiApplication>
#include <stdexcept>

namespace {
void ensure(bool ok,const char *message){if(!ok)throw std::runtime_error(message);}
void write(const QString &path,const QByteArray &bytes){QFile f(path);ensure(f.open(QIODevice::WriteOnly),"Cannot write fixture");ensure(f.write(bytes)==bytes.size(),"Short write");}
QString hash(const QString &path){QFile f(path);ensure(f.open(QIODevice::ReadOnly),"Cannot hash fixture");QCryptographicHash h(QCryptographicHash::Sha256);ensure(h.addData(&f),"Hash failed");return QString::fromLatin1(h.result().toHex());}
QJsonObject derivative(const QString &dir,const QString &fault){
    QByteArray mesh="mtllib model.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nvn 0 0 1\nusemtl final\nf 1/1/1 2/2/1 3/3/1\n";
    if(fault=="valid-rotated-uv")mesh.replace("vt 0 0\nvt 1 0\nvt 0 1", "vt 1 0\nvt 1 1\nvt 0 0");
    if(fault=="valid-mirrored-uv")mesh.replace("vt 0 0\nvt 1 0\nvt 0 1", "vt 1 0\nvt 0 0\nvt 1 1");
    QByteArray material="newmtl final\nKd 1 1 1\nd 1\nmap_Kd color.png\nnorm normal.png\nmap_AO ao.png\n";
    if(fault=="valid-color-alias"||fault=="wrong-color-alias")material.replace("map_Kd color.png","map_Kd alias.png");
    if(fault=="unknown-map")material+="map_Ke color.png\n";
    write(dir+"/model.obj",mesh);write(dir+"/model.mtl",material);
    QImage color(2,2,QImage::Format_RGBA8888);color.fill(Qt::red);ensure(color.save(dir+"/color.png"),"Cannot save color");
    QImage normal(2,2,QImage::Format_RGBA8888);normal.fill(QColor(128,128,255));normal.setPixelColor(0,1,QColor(150,128,250));ensure(normal.save(dir+"/normal.png"),"Cannot save normal");
    QImage ao(2,2,QImage::Format_RGBA8888);ao.fill(QColor(200,200,200));ensure(ao.save(dir+"/ao.png"),"Cannot save AO");
    float tangents[12]{1,0,0,1,1,0,0,1,1,0,0,1};if(fault=="bad-tangent")tangents[0]=2;
    if(fault=="bad-handedness")tangents[3]=0.5f;
    for(int i=0;i<3;++i){
        if(fault=="valid-rotated-uv"){tangents[i*4]=0;tangents[i*4+1]=-1;}
        if(fault=="valid-mirrored-uv"){tangents[i*4]=-1;tangents[i*4+3]=-1;}
    }
    write(dir+"/viewer-tangents.bin",QByteArray(reinterpret_cast<const char*>(tangents),fault=="short-tangent"?4:sizeof tangents));
    if(fault=="damaged-normal")write(dir+"/normal.png","broken");
    QJsonObject files;for(const auto &name:{"model.obj","model.mtl","color.png","normal.png","ao.png","viewer-tangents.bin"})files[name]=hash(dir+"/"+name);
    if(fault=="valid-color-alias"||fault=="wrong-color-alias"){
        if(fault=="wrong-color-alias"){color.fill(Qt::blue);ensure(color.save(dir+"/alias.png"),"Cannot save mismatching color alias");}
        else ensure(QFile::copy(dir+"/color.png",dir+"/alias.png"),"Cannot copy matching color alias");
        files["alias.png"]=hash(dir+"/alias.png");
    }
    if(fault=="unregistered-tangent")files.remove("viewer-tangents.bin");
    const auto id=QUuid::createUuid().toString(QUuid::WithoutBraces);
    QJsonObject m{{"schema_version",1},{"artifact_id",id},{"kind",fault=="master-map"?"master":"baked_mesh"},{"units","unknown"},{"files",files},
        {"display",QJsonObject{{"obj","model.obj"},{"tangents","viewer-tangents.bin"},{"tangent_format","float32le xyzw per OBJ face corner; w=bitangent_sign"},
            {"material",QJsonObject{{"color","color.png"},{"normal","normal.png"},{"ao","ao.png"},{"normal_convention",fault=="wrong-convention"?"DirectX":"OpenGL"},{"color_interpretation","captured_appearance"},{"roughness",0.8},{"metallic",0}}}}}};
    write(dir+"/manifest.json",QJsonDocument(m).toJson());
    return {{"artifact_id",id},{"directory",QDir::fromNativeSeparators(dir)},{"obj_path",dir+"/model.obj"},{"manifest_path",dir+"/manifest.json"},{"manifest_sha256",hash(dir+"/manifest.json")}};
}
QJsonObject manifest(const QString &dir){
    QJsonObject files;for(const auto &name:{"master.obj","master.mtl","atlas.png"})files[name]=hash(dir+"/"+name);
    const auto id=QUuid::createUuid().toString(QUuid::WithoutBraces);
    QJsonObject m{{"schema_version",1},{"artifact_id",id},{"units","unknown"},{"files",files}};
    write(dir+"/manifest.json",QJsonDocument(m).toJson());
    return {{"artifact_id",id},{"directory",QDir::fromNativeSeparators(dir)},{"obj_path",dir+"/master.obj"},{"manifest_path",dir+"/manifest.json"},{"manifest_sha256",hash(dir+"/manifest.json")}};
}
}
int main(int argc,char **argv)try{
    useDesktopUtf8Diagnostics();
    qputenv("QT_FORCE_STDERR_LOGGING","1");
    QGuiApplication app(argc,argv);ensure(app.arguments().size()==2,"Usage: obliqforge-viewer-test NEW_TEST_PARENT");
    const auto root=QDir(app.arguments()[1]).absoluteFilePath("desktop-parser-"+QUuid::createUuid().toString(QUuid::WithoutBraces));ensure(QDir().mkpath(root),"Cannot make test directory");
    const QByteArray obj="mtllib master.mtl\nv 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nusemtl first\nf 1/1 2/2 3/3\nusemtl second\nf 1/1 3/3 4/4\n";
    const QByteArray mtl="newmtl first\nKd 1 1 1\nd 1\nmap_Kd atlas.png\nnewmtl second\nKd 0.5 1 1\nd 1\nmap_Kd atlas.png\n";
    QJsonArray results;
    for(const auto &name:QStringList{"valid","bad-index","missing-uv","nan","material","opacity","missing-atlas","damaged-atlas","content-hash","traversal"}){
        const auto dir=root+"/"+name;ensure(QDir().mkdir(dir),"Cannot make fixture");QByteArray mesh=obj,material=mtl;
        if(name=="bad-index")mesh.replace("f 1/1","f 99/1");
        if(name=="missing-uv")mesh.replace("f 1/1","f 1");
        if(name=="nan")mesh.replace("v 1 0 0","v NaN 0 0");
        if(name=="material")mesh.replace("usemtl first","usemtl absent");
        if(name=="opacity")material.replace("d 1","Tr 1");
        if(name=="missing-atlas")material.replace("atlas.png","unregistered.png");
        if(name=="traversal")material.replace("atlas.png","../atlas.png");
        write(dir+"/master.obj",mesh);write(dir+"/master.mtl",material);
        QImage image(2,2,QImage::Format_RGBA8888);image.fill(Qt::red);image.setPixelColor(0,1,Qt::green);ensure(image.save(dir+"/atlas.png"),"Cannot save fixture atlas");
        if(name=="damaged-atlas")write(dir+"/atlas.png","invalid");
        const auto artifact=manifest(dir);
        if(name=="content-hash")write(dir+"/master.obj",mesh+"# changed\n");
        const auto loaded=loadViewerScene(artifact);
        const bool passed=name=="valid"?loaded.error.isEmpty():!loaded.error.isEmpty();
        ensure(passed,"Unexpected parser result");
        if(name=="valid"){
            ensure(loaded.vertices==4 && loaded.triangles==2 && loaded.parts.size()==2,"Geometry/material counts changed");
            ensure(loaded.parts[0].vertices.size()==3*8*sizeof(float),"Unexpected vertex buffer");
            ensure(loaded.parts[0].texture.pixelColor(0,0)==QColor(Qt::green),"Texture row convention mismatch");
            const float *v=reinterpret_cast<const float*>(loaded.parts[0].vertices.constData());
            ensure(v[0]==0 && v[8]==1 && v[16]==1 && v[17]==1 && v[22]==1 && v[23]==1,"Positions or UVs changed");
        }
        results.append(QJsonObject{{"case",name},{"passed",passed},{"error",loaded.error}});
    }
    for(const auto &name:QStringList{"valid-derivative","valid-nested-derivative","valid-color-alias","valid-rotated-uv","valid-mirrored-uv","wrong-color-alias","unknown-map","bad-tangent","bad-handedness","short-tangent","unregistered-tangent","damaged-normal","wrong-convention","master-map"}){
        const auto dir=root+"/"+name;ensure(QDir().mkdir(dir),"Cannot make derivative fixture");QJsonObject artifact;
        if(name=="valid-nested-derivative"){
            ensure(QDir().mkdir(dir+"/roundtrip"),"Cannot make nested fixture");artifact=derivative(dir+"/roundtrip",name);
            QFile f(dir+"/roundtrip/manifest.json");ensure(f.open(QIODevice::ReadOnly),"Cannot read nested manifest");auto m=QJsonDocument::fromJson(f.readAll()).object();f.close();
            QJsonObject files;const auto old=m["files"].toObject();for(auto it=old.begin();it!=old.end();++it)files["roundtrip/"+it.key()]=it.value();m["files"]=files;
            auto display=m["display"].toObject(),material=display["material"].toObject();for(const auto &k:{"color","normal","ao"})material[k]="roundtrip/"+material[k].toString();
            display["material"]=material;display["obj"]="roundtrip/model.obj";display["tangents"]="roundtrip/viewer-tangents.bin";m["display"]=display;
            write(dir+"/manifest.json",QJsonDocument(m).toJson());artifact["directory"]=dir;artifact["manifest_path"]=dir+"/manifest.json";artifact["manifest_sha256"]=hash(dir+"/manifest.json");
        }else artifact=derivative(dir,name);
        const auto loaded=loadViewerScene(artifact);
        const bool passed=name.startsWith("valid-")?loaded.error.isEmpty():!loaded.error.isEmpty();ensure(passed,qPrintable("Unexpected derivative result: "+name+" "+loaded.error));
        if(name.startsWith("valid-")){
            ensure(loaded.parts.size()==1&&loaded.parts[0].vertices.size()==3*14*sizeof(float),"Derivative tangent stride mismatch");
            const auto &part=loaded.parts[0];const auto *v=reinterpret_cast<const float*>(part.vertices.constData());
            if(name=="valid-rotated-uv")ensure(v[8]==0&&v[9]==-1&&v[10]==0&&v[11]==1&&v[12]==0&&v[13]==0,"Rotated UV tangent basis changed");
            else if(name=="valid-mirrored-uv")ensure(v[8]==-1&&v[9]==0&&v[10]==0&&v[11]==0&&v[12]==1&&v[13]==0,"Mirrored UV tangent sign changed");
            else ensure(v[8]==1&&v[9]==0&&v[10]==0&&v[11]==0&&v[12]==1&&v[13]==0,"Mikk tangent/bitangent was not preserved");
            ensure(part.normalMap.pixelColor(0,0)==QColor(150,128,250)&&part.aoMap.pixelColor(0,0)==QColor(200,200,200),"Data-map row or byte convention changed");
        }
        results.append(QJsonObject{{"case",name},{"passed",passed},{"error",loaded.error}});
    }
    for(const auto &name:QStringList{"valid-uv-preview","unregistered-uv-preview","damaged-uv-preview","traversal-uv-preview"}){
        const auto dir=root+"/"+name;ensure(QDir().mkdir(dir),"Cannot make UV preview fixture");auto artifact=derivative(dir,name);
        QFile file(dir+"/manifest.json");ensure(file.open(QIODevice::ReadOnly),"Cannot read UV fixture manifest");auto m=QJsonDocument::fromJson(file.readAll()).object();file.close();
        ensure(QDir().mkdir(dir+"/previews")&&QFile::copy(dir+"/color.png",dir+"/previews/uv.png"),"Cannot create UV preview");
        if(name=="damaged-uv-preview")write(dir+"/previews/uv.png","invalid image");
        auto files=m["files"].toObject();if(name!="unregistered-uv-preview")files["previews/uv.png"]=hash(dir+"/previews/uv.png");m["files"]=files;
        m["processing"]=QJsonObject{{"uv",QJsonObject{{"preview",name=="traversal-uv-preview"?"../color.png":"previews/uv.png"}}}};
        write(dir+"/manifest.json",QJsonDocument(m).toJson());artifact["manifest_sha256"]=hash(dir+"/manifest.json");const auto loaded=loadViewerScene(artifact);
        const bool passed=name.startsWith("valid-")?(loaded.error.isEmpty()&&loaded.uvPreview.isLocalFile()):!loaded.error.isEmpty();ensure(passed,"UV preview validation failed");
        results.append(QJsonObject{{"case",name},{"passed",passed},{"error",loaded.error}});
    }
    {
        Viewer viewer;
        const auto artifact=manifest(root+"/valid");
        viewer.load(artifact);viewer.clear();
        ensure(QThreadPool::globalInstance()->waitForDone(5000),"Viewer loader did not finish");
        QCoreApplication::processEvents();
        ensure(viewer.parts().isEmpty() && !viewer.loading() && viewer.statistics().isEmpty(),"Old project load repopulated cleared viewer");
        QEventLoop loop;QTimer timer;timer.setSingleShot(true);
        QObject::connect(&viewer,&Viewer::loaded,&loop,&QEventLoop::quit);
        QObject::connect(&timer,&QTimer::timeout,&loop,&QEventLoop::quit);
        timer.start(5000);viewer.load(artifact);loop.exec();
        ensure(!viewer.loading() && viewer.error().isEmpty() && viewer.parts().size()==2,"Viewer did not reopen after clear");
        viewer.clear();
        ensure(viewer.parts().isEmpty() && viewer.statistics().isEmpty(),"Old project mesh survived clear");
        results.append(QJsonObject{{"case","project-switch-invalidation-and-reopen"},{"passed",true}});
        timer.start(5000);viewer.load(artifact);viewer.load(derivative(root+"/valid-derivative","valid-derivative"));loop.exec();
        ensure(!viewer.loading()&&viewer.error().isEmpty()&&viewer.hasNormalMap()&&viewer.hasAoMap()&&viewer.parts().size()==1,"Latest artifact selection did not win async load race");
        results.append(QJsonObject{{"case","artifact-switch-latest-wins-with-data-maps"},{"passed",true}});
        viewer.orbit(31,7);viewer.pan(12,16,600);viewer.zoom(81);viewer.setHoldCamera(true);
        const auto position=viewer.cameraPosition();const auto rotation=viewer.cameraRotation();const float radius=viewer.radius();
        viewer.clear();timer.start(5000);viewer.load(artifact);loop.exec();
        ensure(!viewer.loading()&&viewer.error().isEmpty()&&viewer.cameraPosition()==position&&viewer.cameraRotation()==rotation&&viewer.radius()==radius,"Comparison did not preserve camera and clipping");
        viewer.resetProject();ensure(!viewer.holdCamera()&&viewer.uvPreview().isEmpty()&&viewer.parts().isEmpty(),"Project switch retained comparison state");
        results.append(QJsonObject{{"case","same-camera-comparison-and-project-reset"},{"passed",true}});
    }
    write(root+"/report.json",QJsonDocument(QJsonObject{{"schema_version",1},{"state","passed"},{"test_root",root},{"cases",results}}).toJson());qInfo().noquote()<<root+"/report.json";return 0;
}catch(const std::exception &e){qCritical()<<e.what();return 1;}
