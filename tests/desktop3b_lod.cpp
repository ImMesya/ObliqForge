#include "lod_bundle.h"
#include <QGuiApplication>
#include <cmath>

namespace {
void require(bool okay,const QString &message){if(!okay)throw std::runtime_error(message.toStdString());}
void write(const QString &path,const QByteArray &bytes){QFile f(path);require(f.open(QIODevice::WriteOnly)&&f.write(bytes)==bytes.size(),"Fixture write failed");}
QString sha(const QString &path){QFile f(path);require(f.open(QIODevice::ReadOnly),"Fixture read failed");QCryptographicHash h(QCryptographicHash::Sha256);require(h.addData(&f),"Fixture hash failed");return QString::fromLatin1(h.result().toHex());}
QString fixture(const QString &root,const QString &fault){
    require(QDir().mkpath(root),"Cannot create fixture");QJsonArray levels;QJsonObject all;
    for(int i=0;i<2;++i){
        const QString prefix=QString("LOD%1/").arg(i),dir=root+"/"+prefix;require(QDir().mkpath(dir),"Cannot create level");
        QByteArray obj="mtllib model.mtl\nv 0 0 0\nv 1 0 0\nv 1 1 0\n";if(!i)obj+="v 0 1 0\n";obj+="vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nvn 0 0 1\nusemtl surface\nf 1/1/1 2/2/1 3/3/1\n";if(!i)obj+="f 1/1/1 3/3/1 4/4/1\n";write(dir+"viewer.obj",obj);
        write(dir+"model.mtl","newmtl surface\nKd 1 1 1\nd 1\nmap_Kd color.png\n");
        for(const auto &name:{"color","normal","ao"}){QImage image(256,256,QImage::Format_RGBA8888);image.fill(QString(name)=="normal"?QColor(128,128,255):Qt::white);require(image.save(dir+name+".png"),"Fixture PNG failed");}
        QByteArray tangents;const float tangent[]{1,0,0,1};for(int c=0;c<(i?3:6);++c)tangents.append(reinterpret_cast<const char*>(tangent),sizeof tangent);write(dir+"tangents.bin",tangents);
        write(dir+"asset.glb","Parser fixture only; GLB import qualification is a separate engine test.\n");
        QJsonObject payload;for(const auto &name:{"viewer.obj","model.mtl","color.png","normal.png","ao.png","tangents.bin","asset.glb"})payload[name]=sha(dir+name);
        QJsonObject material{{"color","color.png"},{"normal","normal.png"},{"ao","ao.png"},{"normal_convention",fault=="normal-convention"&&i?"DirectX":"OpenGL"},{"color_interpretation","captured_appearance"},{"roughness",0.8},{"metallic",0}};
        QJsonObject display{{"obj","viewer.obj"},{"material",material},{"tangents","tangents.bin"},{"tangent_format","float32le xyzw per OBJ face corner; w=bitangent_sign"}};
        const bool nativeWire=!i&&(fault=="valid-wire"||fault=="missing-portable-wire"||fault=="wire-mismatch"||fault=="unregistered-wire");
        if(nativeWire){
            const float edges[]{0,0,0,1,0,0,1,0,0,1,1,0,1,1,0,0,1,0,0,1,0,0,0,0};
            write(dir+"native-edges.bin",QByteArray(reinterpret_cast<const char*>(edges),sizeof edges));
            if(fault!="unregistered-wire")payload["native-edges.bin"]=sha(dir+"native-edges.bin");
            display["native_wire"]=QJsonObject{{"path","native-edges.bin"},{"format","float32le xyzxyz per native undirected polygon edge"},{"space","display coordinates"},{"edge_count",4}};
        }
        if(fault=="null-wire"&&i)display["native_wire"]=QJsonValue::Null;
        const auto id=QUuid::createUuid().toString(QUuid::WithoutBraces);
        if(fault=="unregistered-map"&&i)payload.remove("normal.png");
        QJsonObject manifest{{"schema_version",1},{"artifact_id",id},{"kind","asset_export"},{"files",payload},{"display",display},{"quality_status","quality_limited"}};
        if(nativeWire)manifest["native_topology"]=QJsonObject{{"geometry_vertices",4},{"faces",1},{"quads",1},{"triangles",0},{"ngons",0},{"render_triangles",2}};
        write(dir+"viewer-manifest.json",QJsonDocument(manifest).toJson());payload["viewer-manifest.json"]=sha(dir+"viewer-manifest.json");
        QJsonArray members;for(auto it=payload.begin();it!=payload.end();++it){all[prefix+it.key()]=it.value();members.append(QJsonObject{{"path",prefix+it.key()},{"sha256",it.value()},{"bytes",QFileInfo(dir+it.key()).size()}});}
        QJsonObject level{{"index",i},{"requested_triangles",i?QJsonValue(1):QJsonValue(QJsonValue::Null)},{"actual_triangles",i?1:2},{"geometry_vertices",i?3:4},{"render_vertices",i?3:4},{"texture_resolution",256},{"artifact_id",id},{"quality_status","quality_limited"},{"quality",QJsonObject{}},{"display",display},{"paths",QJsonObject{{"glb",prefix+"asset.glb"}}},{"viewer_manifest",prefix+"viewer-manifest.json"},{"viewer_manifest_sha256",payload["viewer-manifest.json"]},{"files",members}};
        auto portableDisplay=display;
        if(nativeWire){
            auto wire=display.value("native_wire").toObject();wire["path"]=prefix+(fault=="wire-mismatch"?"color.png":"native-edges.bin");portableDisplay["native_wire"]=wire;
            if(fault=="missing-portable-wire")portableDisplay.remove("native_wire");
        }
        if(fault=="phantom-wire"&&i)portableDisplay["native_wire"]=QJsonObject{{"path",prefix}};
        level["display"]=portableDisplay;
        if(i){
            if(fault=="duplicate-index")level["index"]=0;
            if(fault=="budget-order")level["requested_triangles"]=2;
            if(fault=="render-count")level["render_vertices"]=5;
            if(fault=="triangle-count")level["actual_triangles"]=2;
            if(fault=="resolution")level["texture_resolution"]=512;
            if(fault=="manifest-hash")level["viewer_manifest_sha256"]=QString(64,'0');
            if(fault=="viewer-traversal")level["viewer_manifest"]="../viewer-manifest.json";
        }else{
            if(fault=="lod0-budget")level["requested_triangles"]=2;
            if(fault=="resident-limit")level["actual_triangles"]=10000000;
        }
        levels.append(level);
    }
    QJsonObject frame{{"bounds_min",QJsonArray{0,0,0}},{"bounds_max",QJsonArray{1,1,0}},{"physical_scale_known",false},{"export_transform",QJsonObject{{"scale",1}}}};
    if(fault=="bounds-binding")frame["bounds_max"]=QJsonArray{2,1,0};
    if(fault=="inverted-bounds")frame["bounds_min"]=QJsonArray{2,0,0};
    QJsonObject switching{{"metric","source_bbox_projected_height"},{"thresholds",fault=="threshold-order"?QJsonArray{0.1,0.5,0.25}:QJsonArray{0.5,0.25,0.1}},{"hysteresis",fault=="hysteresis"?0.3:0.05}};
    QJsonObject lods{{"schema_version",fault=="schema"?2:1},{"kind","obliqforge_lod_set"},{"strategy","independent_rebake"},{"common_frame",frame},{"switching",switching},{"levels",levels}};
    write(root+"/lods.json",QJsonDocument(lods).toJson());all["lods.json"]=sha(root+"/lods.json");
    if(fault=="unsafe-member")all["../outside.txt"]=QString(64,'0');
    if(fault=="case-alias")all["LOD0/COLOR.png"]=all["LOD0/color.png"];
    write(root+"/SHA256SUMS.json",QJsonDocument(QJsonObject{{"schema_version",1},{"files",all}}).toJson());
    if(fault=="missing-map")QFile::remove(root+"/LOD1/color.png");
    if(fault=="corrupt-map")write(root+"/LOD1/color.png","changed");
    return root+"/lods.json";
}
}

int main(int argc,char **argv){
    QGuiApplication app(argc,argv);QJsonArray cases;QString root;
    try{
        if(argc==4&&QString::fromLocal8Bit(argv[1])=="--inspect"){
            const auto path=QFileInfo(QString::fromLocal8Bit(argv[2])).absoluteFilePath();root=QFileInfo(QString::fromLocal8Bit(argv[3])).absoluteFilePath();require(!QFileInfo::exists(root)&&QDir().mkpath(root),"Output must be new");
            const auto bundle=loadLodBundle(path);QJsonArray levels;qint64 bytes=0;
            for(int i=0;i<bundle.scenes.size();++i){const auto &scene=bundle.scenes[i];qint64 levelBytes=scene.nativeEdges.size();for(const auto &part:scene.parts)levelBytes+=part.vertices.size()+part.texture.sizeInBytes()+part.normalMap.sizeInBytes()+part.aoMap.sizeInBytes();bytes+=levelBytes;levels.append(QJsonObject{{"index",i},{"triangles",scene.triangles},{"loaded_obj_positions",scene.vertices},{"decoded_resource_bytes",levelBytes}});}
            write(root+"/report.json",QJsonDocument(QJsonObject{{"state",bundle.error.isEmpty()?"passed":"failed"},{"error",bundle.error},{"scope","Read-only actual portable bundle CPU parser/decode, no GUI/GPU/worker job"},{"manifest",path},{"manifest_sha256",bundle.manifestHash},{"levels",levels},{"decoded_resource_bytes",bytes},{"inventory",bundle.hashes},{"executable_sha256",sha(QCoreApplication::applicationFilePath())}}).toJson());return bundle.error.isEmpty()?0:1;
        }
        require(argc==2,"Pass a new output directory");root=QFileInfo(QString::fromLocal8Bit(argv[1])).absoluteFilePath();require(!QFileInfo::exists(root)&&QDir().mkpath(root),"Output must be new");
        auto record=[&](const QString &name,bool okay){require(okay,name);cases.append(QJsonObject{{"case",name},{"passed",true}});};
        const QVector3D low{-1,-1,-1},high{1,1,1},camera{0,0,10};const QQuaternion rotation;
        const auto perspective=projectedSourceHeight(low,high,camera,rotation,0.001,false,8);
        record("perspective-corner-projection",perspective.valid&&std::abs(perspective.height-1/(9*std::tan(qDegreesToRadians(22.5))))<1e-7);
        const auto ortho=projectedSourceHeight(low,high,camera,rotation,0.001,true,8);record("orthographic-height",ortho.valid&&ortho.height==0.25);
        for(float scale:{1e-9f,1e-6f,1.0f,1e6f,1e9f}){const auto p=projectedSourceHeight(low*scale,high*scale,camera*scale,rotation,0.001*scale,false,8*scale);record(QString("scale-invariance-%1").arg(scale),p.valid&&std::abs(p.height-perspective.height)<1e-7);}
        const auto near=projectedSourceHeight(low,high,{0,0,1},rotation,0.001,false,8);record("near-crossing-conservative-lod0",near.valid&&near.nearIntersection&&near.height==1);
        const auto behind=projectedSourceHeight(low,high,{0,0,-5},rotation,0.001,false,8);record("behind-camera-finite",behind.valid&&behind.behind&&behind.height==0);
        record("invalid-orthographic-height",!projectedSourceHeight(low,high,camera,rotation,0.001,true,0).valid);
        const QList<double> thresholds{0.5,0.25,0.1};int a=0,b=1;for(int i=0;i<100;++i){const double h=i%2?0.49:0.51;a=selectLod(h,thresholds,0.05,a);b=selectLod(h,thresholds,0.05,b);}record("hysteresis-100-jitter-samples",a==0&&b==1);
        record("hysteresis-departure",selectLod(0.474,thresholds,0.05,0)==1&&selectLod(0.526,thresholds,0.05,1)==0);
        record("far-level-never-hidden",selectLod(0,thresholds,0.05,0)==3&&selectLod(1e-9,thresholds,0.05,3)==3);
        for(const auto &name:QStringList{"valid","schema","duplicate-index","budget-order","lod0-budget","render-count","triangle-count","resolution","manifest-hash","viewer-traversal","bounds-binding","inverted-bounds","threshold-order","hysteresis","normal-convention","unregistered-map","resident-limit","unsafe-member","case-alias","missing-map","corrupt-map","valid-wire","phantom-wire","missing-portable-wire","wire-mismatch","unregistered-wire","null-wire"}){
            const auto bundle=loadLodBundle(fixture(root+"/"+name,name));const bool good=name=="valid"||name=="valid-wire";require(good?bundle.error.isEmpty()&&!bundle.scenes.isEmpty():!bundle.error.isEmpty(),"bundle-"+name+": "+bundle.error);
            if(name=="valid-wire")require(bundle.scenes[0].nativeEdges.size()==4*24&&bundle.scenes[1].nativeEdges.isEmpty(),"Valid portable native wire did not preserve four polygon edges");
            if(!good&&name.contains("wire"))require(bundle.error.contains("native-wire"),"Native-wire regression rejected for an unrelated reason: "+bundle.error);
            record("bundle-"+name,true);
            auto entry=cases.last().toObject();entry["error"]=bundle.error;cases[cases.size()-1]=entry;
        }
        write(root+"/report.json",QJsonDocument(QJsonObject{{"state","passed"},{"scope","CPU projection and portable display parser; synthetic GLB payload is not an import qualification"},{"cases",cases},{"executable_sha256",sha(QCoreApplication::applicationFilePath())}}).toJson());qInfo().noquote()<<root+"/report.json";return 0;
    }catch(const std::exception &e){if(!root.isEmpty())write(root+"/report.json",QJsonDocument(QJsonObject{{"state","failed"},{"error",QString::fromUtf8(e.what())},{"cases",cases}}).toJson());qCritical()<<e.what();return 1;}
}
