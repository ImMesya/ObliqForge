#include "lod_bundle.h"
#include <QGuiApplication>

namespace {
void require(bool okay,const QString &message){if(!okay)throw std::runtime_error(message.toStdString());}
void write(const QString &path,const QByteArray &bytes){QFile f(path);require(f.open(QIODevice::WriteOnly)&&f.write(bytes)==bytes.size(),"Fixture write failed");}
QString sha(const QString &path){QFile f(path);require(f.open(QIODevice::ReadOnly),"Fixture read failed");QCryptographicHash h(QCryptographicHash::Sha256);require(h.addData(&f),"Fixture hash failed");return QString::fromLatin1(h.result().toHex());}
QJsonObject object(const QString &path){QFile f(path);require(f.open(QIODevice::ReadOnly),"Cannot read fixture metadata");return QJsonDocument::fromJson(f.readAll()).object();}
QJsonObject asset(const QString &dir,const QString &fault,int triangles=2){
    require(QDir().mkpath(dir),"Cannot create fixture");
    QByteArray mesh="mtllib model.mtl\nv 0 0 0\nv 2 0 0\nv 0 3 0\n";
    const bool indexed=fault=="valid-indexed-geometry";
    if(triangles==2)mesh+=indexed?"v 0 0 1\n":"v 0 0 1\nv 1 0 1\nv 0 1 1\n";
    mesh+="vt 0 0\nvt 1 0\nvt 0 1\nvn 0 0 1\nusemtl black_slot\nf 1/1/1 2/2/1 3/3/1\n";
    if(triangles==2)mesh+=indexed?"usemtl second_slot\nf 1/1/1 2/2/1 4/3/1\n":"usemtl second_slot\nf 4/1/1 5/2/1 6/3/1\n";
    write(dir+"/model.obj",mesh);QByteArray mtl;QJsonArray bindings;QJsonObject files;
    for(int i=0;i<triangles;++i){
        const auto name=i?QString("second_slot"):QString("black_slot"),prefix=QString::number(i);
        mtl+=("newmtl "+name+"\nKd 1 1 1\nd 1\nmap_Kd "+prefix+"color.png\nnorm "+prefix+"normal.png\nmap_AO "+prefix+"ao.png\n").toUtf8();
        for(const auto &map:{"color","normal","ao"}){
            QImage image(256,256,QImage::Format_RGBA8888);image.fill(QString(map)=="normal"?QColor(160,180,240):QString(map)=="ao"?QColor(180,180,180):i?QColor(Qt::red):QColor(Qt::black));
            const auto file=prefix+map+".png";require(image.save(dir+"/"+file),"Cannot save fixture texture");files[file]=sha(dir+"/"+file);
        }
        bindings.append(QJsonObject{{"name",name},{"color",prefix+"color.png"},{"normal",prefix+"normal.png"},{"ao",prefix+"ao.png"},{"normal_convention","OpenGL"},{"color_interpretation","captured_appearance"},{"roughness",0.8},{"metallic",0}});
    }
    write(dir+"/model.mtl",mtl);
    QByteArray tangentBytes;float tangent[]{1,0,0,1};if(fault=="bad-tangent")tangent[0]=2;for(int i=0;i<triangles*3;++i)tangentBytes.append(reinterpret_cast<const char*>(tangent),sizeof tangent);
    write(dir+"/tangents.bin",tangentBytes);
    write(dir+"/asset.fbx","Parser-only bounded fixture. Actual FBX format/import is qualified by a separate managed Blender test.\n");
    for(const auto &name:{"model.obj","model.mtl","tangents.bin","asset.fbx"})files[name]=sha(dir+"/"+name);
    auto first=bindings[0].toObject();
    if(fault=="wrong-convention")first["normal_convention"]="DirectX";
    if(fault=="unregistered-map")first["normal"]="missing.png";
    if(fault=="path-escape")first["color"]="../color.png";
    if(fault=="wrong-color")first["color"]="1color.png";
    if(fault=="unknown-slot")first["name"]="not_in_obj";
    bindings[0]=first;
    if(fault=="missing-binding")bindings.removeLast();
    if(fault=="duplicate-binding")bindings.append(first);
    QJsonObject display{{"obj","model.obj"},{"materials",bindings},{"tangents","tangents.bin"},{"tangent_format","float32le xyzw per OBJ face corner; w=bitangent_sign"}};
    if(fault=="valid-single-shorthand"){display.remove("materials");display["material"]=first;}
    const auto id=QUuid::createUuid().toString(QUuid::WithoutBraces);
    QJsonObject manifest{{"schema_version",1},{"artifact_id",id},{"kind",fault=="legacy-array-rejected"?"asset_export":"fbx_asset"},{"files",files},{"display",display},{"quality_status","quality_limited"}};
    const QJsonObject units=fault=="valid-user-declared"?QJsonObject{{"mode","user_declared_units"},{"meters_per_source_unit",0.01}}:QJsonObject{{"mode","source_units_unknown"},{"acknowledge",true}};
    manifest["parameters"]=QJsonObject{{"format","fbx"},{"export_profile","fbx-static-interchange-v1"},{"units",units},{"uniform_scale",1.25},{"source_axes","z_up_y_forward"}};manifest["physical_scale_known"]=false;
    if(fault=="valid-unit-provenance-missing")manifest.remove("parameters");
    if(fault=="valid-portable-descriptor"||fault=="descriptor-wrong-scope"||fault=="descriptor-fake-artifact"){
        manifest.remove("artifact_id");manifest["descriptor_id"]=id;manifest["source_artifact_id"]=QUuid::createUuid().toString(QUuid::WithoutBraces);manifest["source_manifest_sha256"]=QString(64,'a');manifest["identity_scope"]=fault=="descriptor-wrong-scope"?"registered_artifact":"portable_viewer_descriptor_not_project_artifact";
        if(fault=="descriptor-fake-artifact")manifest["artifact_id"]=id;
    }
    write(dir+"/viewer-manifest.json",QJsonDocument(manifest).toJson());
    if(fault=="corrupt-map")write(dir+"/0color.png","corrupt");
    return {{"artifact_id",id},{"directory",dir},{"manifest_path",dir+"/viewer-manifest.json"},{"manifest_sha256",sha(dir+"/viewer-manifest.json")},{"obj_path",dir+"/model.obj"}};
}
QString bundle(const QString &dir,const QString &fault){
    QJsonArray levels;QJsonObject all;
    for(int i=0;i<2;++i){
        const bool indexed=!i&&(fault=="valid-indexed-bundle"||fault=="bad-geometry-count");
        const auto prefix=QString("LOD%1/").arg(i),levelDir=dir+"/"+prefix;const auto info=asset(levelDir,indexed?"valid-indexed-geometry":"valid",i?1:2);auto manifest=object(info["manifest_path"].toString());
        manifest.remove("artifact_id");manifest["descriptor_id"]=QUuid::createUuid().toString(QUuid::WithoutBraces);manifest["identity_scope"]="portable_viewer_descriptor_not_project_artifact";manifest["source_artifact_id"]=QUuid::createUuid().toString(QUuid::WithoutBraces);manifest["source_manifest_sha256"]=QString(64,'a');
        if(i&&fault=="impersonated-artifact")manifest["artifact_id"]=info["artifact_id"];
        write(info["manifest_path"].toString(),QJsonDocument(manifest).toJson());
        auto files=manifest["files"].toObject();files["viewer-manifest.json"]=sha(info["manifest_path"].toString());QJsonArray members;
        for(auto it=files.begin();it!=files.end();++it){all[prefix+it.key()]=it.value();members.append(QJsonObject{{"path",prefix+it.key()},{"sha256",it.value()},{"bytes",QFileInfo(levelDir+it.key()).size()}});}
        auto display=manifest["display"].toObject();display["obj"]=prefix+display["obj"].toString();display["tangents"]=prefix+display["tangents"].toString();QJsonArray materialBindings;
        for(const auto &value:display["materials"].toArray()){auto slot=value.toObject();for(const auto &key:{"color","normal","ao"})slot[key]=prefix+slot[key].toString();materialBindings.append(slot);}display["materials"]=materialBindings;
        if(i&&fault=="null-native-wire")display["native_wire"]=QJsonValue::Null;
        QJsonObject level{{"index",i},{"original_index",i},{"artifact_id",info["artifact_id"]},{"source_artifact_id",manifest["source_artifact_id"]},{"source_manifest_sha256",manifest["source_manifest_sha256"]},{"actual_triangles",i?1:2},{"geometry_vertices",i?3:6},{"render_vertices",i?3:6},{"texture_resolution",256},{"paths",QJsonObject{{"fbx",prefix+"asset.fbx"}}},{"viewer_manifest",prefix+"viewer-manifest.json"},{"viewer_manifest_sha256",files["viewer-manifest.json"]},{"files",members},{"display",display},{"quality_status","quality_limited"}};
        if(i&&fault=="reindexed")level["original_index"]=3;
        if(i&&fault=="missing-source-sha")level.remove("source_manifest_sha256");
        if(i&&fault=="missing-fbx")level["paths"]=QJsonObject{{"glb",prefix+"asset.fbx"}};
        if(i&&fault=="bad-render-count")level["render_vertices"]=4;
        if(i&&fault=="descriptor-source-mismatch")level["source_manifest_sha256"]=QString(64,'b');
        if(indexed)level["geometry_vertices"]=fault=="bad-geometry-count"?5:4;
        levels.append(level);
    }
    QJsonObject metadata{{"schema_version",1},{"kind","obliqforge_fbx_lod_set"},{"strategy",fault=="legacy-strategy"?"independent_rebake":"export_existing_levels"},{"levels",levels},
        {"common_frame",QJsonObject{{"bounds_min",QJsonArray{0,0,0}},{"bounds_max",QJsonArray{2,3,1}},{"physical_scale_known",false}}},
        {"switching",QJsonObject{{"metric","source_bbox_projected_height"},{"thresholds",QJsonArray{0.5,0.25,0.1}},{"hysteresis",0.05}}}};
    write(dir+"/fbxlods.json",QJsonDocument(metadata).toJson());all["fbxlods.json"]=sha(dir+"/fbxlods.json");write(dir+"/SHA256SUMS.json",QJsonDocument(QJsonObject{{"schema_version",1},{"files",all}}).toJson());
    return dir+"/fbxlods.json";
}
}
int main(int argc,char **argv){
    QGuiApplication app(argc,argv);QJsonArray cases;QString output;
    try{
        require(argc==2,"Pass a new output directory");output=QFileInfo(QString::fromLocal8Bit(argv[1])).absoluteFilePath();require(!QFileInfo::exists(output)&&QDir().mkpath(output),"Output must be new");
        for(const auto &fault:QStringList{"valid-two-material","valid-single-shorthand","valid-user-declared","valid-unit-provenance-missing","valid-portable-descriptor","descriptor-wrong-scope","descriptor-fake-artifact","duplicate-binding","missing-binding","unknown-slot","wrong-convention","unregistered-map","path-escape","wrong-color","bad-tangent","corrupt-map","legacy-array-rejected"}){
            const auto descriptor=asset(output+"/"+fault,fault,fault=="valid-single-shorthand"?1:2);const auto scene=loadViewerScene(descriptor);const bool valid=fault.startsWith("valid-");require(scene.error.isEmpty()==valid,fault+": "+scene.error);
            if(valid){require(scene.parts.size()==(fault=="valid-single-shorthand"?1:2),"Material slot count changed");require(scene.parts[0].texture.pixelColor(0,0)==QColor(Qt::black),"True black was discarded");require(scene.parts[0].normalMap.pixelColor(0,0)==QColor(160,180,240),"Non-neutral normal bytes changed");require(scene.parts[0].vertices.size()==3*14*sizeof(float),"Tangent layout changed");if(scene.parts.size()==2)require(scene.parts[1].texture.pixelColor(0,0)==QColor(Qt::red),"Second material lost");}
            if(fault=="valid-user-declared")require(scene.unitDescription.contains("user-declared 0.01 m/source unit")&&scene.unitDescription.contains("not measured"),"Declared units were reported as measured or unknown");
            if(fault=="valid-two-material")require(scene.unitDescription.contains("source units unknown")&&scene.unitDescription.contains("not measured"),"Unknown units were promoted to a measurement");
            if(fault=="valid-unit-provenance-missing")require(scene.unitDescription.contains("provenance unavailable"),"Missing unit provenance was invented");
            if(fault=="valid-portable-descriptor")require(scene.identityScope=="portable_viewer_descriptor_not_project_artifact","Portable descriptor impersonated a registered artifact");
            cases.append(QJsonObject{{"case",fault},{"passed",true},{"error",scene.error}});
        }
        for(const auto &fault:QStringList{"valid-bundle","valid-indexed-bundle","reindexed","missing-source-sha","missing-fbx","bad-render-count","bad-geometry-count","legacy-strategy","impersonated-artifact","descriptor-source-mismatch","null-native-wire"}){
            const auto scene=loadLodBundle(bundle(output+"/"+fault,fault));require(scene.error.isEmpty()==fault.startsWith("valid-"),fault+": "+scene.error);cases.append(QJsonObject{{"case",fault},{"passed",true},{"error",scene.error}});
        }
        write(output+"/report.json",QJsonDocument(QJsonObject{{"state","passed"},{"cases",cases},{"scope","CPU strict viewer/portable metadata fixtures; not actual FBX export/import qualification"},{"executable_sha256",sha(QCoreApplication::applicationFilePath())}}).toJson());return 0;
    }catch(const std::exception &error){if(!output.isEmpty())write(output+"/report.json",QJsonDocument(QJsonObject{{"state","failed"},{"error",QString::fromUtf8(error.what())},{"cases",cases}}).toJson());return 1;}
}
