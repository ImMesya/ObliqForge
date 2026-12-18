#include "viewer.h"
#include <QtConcurrent>
#include <QImageReader>
#include <QVector2D>
#include <QtEndian>
#include <algorithm>
#include <cmath>
#include <limits>
#include <cstring>
#include <atomic>
#ifdef Q_OS_WIN
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#endif

namespace {
void require(bool ok,const QString &message){if(!ok)throw std::runtime_error(message.toStdString());}
QByteArray digest(const QString &path){
    QFile f(path); require(f.open(QIODevice::ReadOnly),"Cannot read artifact file");
    QCryptographicHash h(QCryptographicHash::Sha256);
    require(h.addData(&f),"Cannot hash artifact file"); return h.result().toHex();
}
void rejectReparse(QString path){
    path=QDir::cleanPath(QFileInfo(path).absoluteFilePath());
    while(!path.isEmpty()){
#ifdef Q_OS_WIN
        auto a=GetFileAttributesW(reinterpret_cast<LPCWSTR>(QDir::toNativeSeparators(path).utf16()));
        require(a!=INVALID_FILE_ATTRIBUTES && !(a&FILE_ATTRIBUTE_REPARSE_POINT),"Reparse points are not accepted in artifact paths");
#else
        const QFileInfo entry(path);
        require(entry.exists() && !entry.isSymLink(), "Artifact path is missing or linked");
#endif
        const auto parent=QFileInfo(path).dir().absolutePath();
        if(parent==path)break;
        path=parent;
    }
}
QString safeFile(const QString &root,const QString &relative){
    require(!relative.isEmpty() && !QDir::isAbsolutePath(relative) && !relative.contains(':') && !relative.contains('\\'),"Invalid artifact-relative path");
    for(const auto &part:relative.split('/'))require(!part.isEmpty() && part!="." && part!="..","Artifact path traversal");
    const auto path=QDir(root).absoluteFilePath(relative);
    rejectReparse(path);
    const auto actual=QFileInfo(path).canonicalFilePath();
#ifdef Q_OS_WIN
    require(actual.startsWith(root+"/",Qt::CaseInsensitive),"Artifact escaped its directory");
#else
    require(actual.startsWith(root+"/"), "Artifact escaped its directory");
#endif
    return actual;
}
QString siblingReference(const QString &owner,const QString &reference){
    require(!reference.isEmpty()&&!QDir::isAbsolutePath(reference)&&!reference.contains(':')&&!reference.contains('\\'),"Invalid relative material reference");
    for(const auto &part:reference.split('/'))require(!part.isEmpty()&&part!="."&&part!="..","Material reference traversal");
    const auto parent=QFileInfo(owner).path();return parent=="."?reference:parent+"/"+reference;
}
float number(const QByteArray &value){bool ok=false; const float n=value.toFloat(&ok);require(ok && std::isfinite(n),"Non-finite OBJ data");return n;}
int index(const QByteArray &value,qsizetype size){bool ok=false; int n=value.toInt(&ok);require(ok && n!=0,"Invalid OBJ index");if(n<0)n=int(size)+n+1;require(n>0 && n<=size,"OBJ index out of bounds");return n-1;}
QVector3D vector(const QJsonValue &value,QVector3D fallback){const auto a=value.toArray();if(a.size()!=3)return fallback;QVector3D v(float(a[0].toDouble()),float(a[1].toDouble()),float(a[2].toDouble()));return v.lengthSquared()>0.00001f?v.normalized():fallback;}
struct Material {QString name,map;float opacity=1;QColor diffuse{Qt::white};};
struct Face {int p[3],uv[3],normal[3],material;};
// Opt-in observation only: normal production objects retain their original classes.
template<class Base> class ObservedResource final : public Base {
public:
    std::atomic<quint64> updates{0};
    std::atomic<quintptr> backendNode{0};
protected:
    QSSGRenderGraphObject *updateSpatialNode(QSSGRenderGraphObject *node) override {
        auto *result=Base::updateSpatialNode(node);backendNode.store(reinterpret_cast<quintptr>(result));++updates;return result;
    }
};
QString byteHash(QByteArrayView bytes){return QString::fromLatin1(QCryptographicHash::hash(bytes,QCryptographicHash::Sha256).toHex());}
QString objectIdentity(const void *object){return QString::number(reinterpret_cast<quintptr>(object),16);}
// Reference masters have a single exported base-color material. Older receipts
// register the GLB and atlas but do not duplicate the PBR factors in the receipt.
QJsonObject referencePbr(const QString &path) {
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) return {};
    const auto header=file.read(20);
    if (header.size()!=20 || !header.startsWith("glTF") || qFromLittleEndian<quint32>(header.constData()+4)!=2 ||
        qFromLittleEndian<quint32>(header.constData()+8)!=file.size() || header.mid(16,4)!="JSON") return {};
    const auto length=qFromLittleEndian<quint32>(header.constData()+12);
    if (length>8*1024*1024 || length>file.size()-20) return {};
    const auto materials=QJsonDocument::fromJson(file.read(length)).object()["materials"].toArray();
    if (materials.size()!=1) return {};
    const auto material=materials[0].toObject(), pbr=material["pbrMetallicRoughness"].toObject();
    if (!pbr["baseColorTexture"].isObject() || pbr.contains("metallicRoughnessTexture") ||
        material.contains("normalTexture") || material.contains("occlusionTexture") || material.contains("emissiveTexture")) return {};
    const auto factor=pbr["baseColorFactor"];
    if (!factor.isUndefined() && factor.toArray()!=QJsonArray{1,1,1,1}) return {};
    return {{"roughness",pbr["roughnessFactor"].toDouble(1)},{"metallic",pbr["metallicFactor"].toDouble(1)}};
}
QString manifestIdentity(const QJsonObject &manifest){
    if(!manifest.contains("identity_scope"))return manifest["artifact_id"].toString();
    require(manifest["kind"]=="fbx_asset"&&manifest["identity_scope"]=="portable_viewer_descriptor_not_project_artifact"&&!manifest.contains("artifact_id"),"Unsupported viewer descriptor identity scope");
    const auto identity=manifest["descriptor_id"].toString();
    require(!QUuid(identity).isNull()&&!QUuid(manifest["source_artifact_id"].toString()).isNull()&&QRegularExpression("^[0-9a-f]{64}$").match(manifest["source_manifest_sha256"].toString()).hasMatch(),"Portable FBX viewer descriptor has no bounded identity/source proof");
    return identity;
}
}

QJsonObject viewerArtifactHashes(const QJsonObject &artifact){
    QJsonObject hashes;
    try{
        const auto suppliedRoot=artifact["directory"].toString();require(QDir::isAbsolutePath(suppliedRoot),"Missing artifact directory");rejectReparse(suppliedRoot);
        const auto root=QFileInfo(suppliedRoot).canonicalFilePath(),path=artifact["manifest_path"].toString();
        require(QFileInfo(path).dir().canonicalPath()==root,"Manifest is outside artifact directory");rejectReparse(path);
        const auto manifestHash=digest(path);require(manifestHash==artifact["manifest_sha256"].toString().toLatin1(),"Manifest changed");
        QFile file(path);require(file.open(QIODevice::ReadOnly)&&file.size()<8*1024*1024,"Invalid manifest");
        const auto manifest=QJsonDocument::fromJson(file.readAll()).object(),files=manifest["files"].toObject();
        require(manifestIdentity(manifest)==artifact["artifact_id"].toString()&&!files.isEmpty()&&files.size()<=2048,"Invalid artifact inventory");
        hashes["manifest.json"]=QString::fromLatin1(manifestHash);
        for(auto it=files.begin();it!=files.end();++it){const auto actual=digest(safeFile(root,it.key()));require(actual==it.value().toString().toLatin1(),"Artifact content changed");hashes[it.key()]=QString::fromLatin1(actual);}
    }catch(const std::exception &e){return {{"error",QString::fromUtf8(e.what())}};}
    return hashes;
}
ViewerSceneData loadViewerScene(const QJsonObject &artifact){
    ViewerSceneData result;
    try {
        const auto suppliedRoot=artifact["directory"].toString();
        require(QDir::isAbsolutePath(suppliedRoot),"Worker returned no absolute artifact directory");
        rejectReparse(suppliedRoot);
        const auto root=QFileInfo(suppliedRoot).canonicalFilePath();
        const auto manifestPath=artifact["manifest_path"].toString();
        require(QFileInfo(manifestPath).dir().canonicalPath()==root,"Manifest is outside artifact directory");
        rejectReparse(manifestPath);
        require(digest(manifestPath)==artifact["manifest_sha256"].toString().toLatin1(),"Artifact manifest hash mismatch");
        QFile mf(manifestPath);require(mf.open(QIODevice::ReadOnly) && mf.size()<8*1024*1024,"Invalid manifest");
        const auto doc=QJsonDocument::fromJson(mf.readAll());require(doc.isObject(),"Invalid artifact manifest JSON");
        const auto manifest=doc.object(), files=manifest["files"].toObject();
        require(manifest["schema_version"].toInt()==1 && manifestIdentity(manifest)==artifact["artifact_id"].toString(),"Artifact identity mismatch");
        result.artifactId=manifestIdentity(manifest);result.identityScope=manifest["identity_scope"].toString();
        result.kind=manifest["kind"].toString("master");
        const QSet<QString> kinds{"master","mesh_analysis","prepared_mesh","optimized_mesh","quad_mesh","uv_mesh","baked_mesh","asset_export","fbx_asset"};
        require(kinds.contains(result.kind),"Unsupported artifact kind");
        const auto display=manifest["display"].toObject();
        const auto material=display.contains("material")?display["material"].toObject():manifest["material"].toObject();
        result.qualityStatus=manifest["quality_status"].toString(manifest["processing"].toObject()["quality_status"].toString());
        const bool fbx=result.kind=="fbx_asset";
        if(fbx){
            const auto parameters=manifest["parameters"].toObject(),units=parameters["units"].toObject();
            const auto mode=units["mode"].toString();const double meters=units["meters_per_source_unit"].toDouble(std::numeric_limits<double>::quiet_NaN());
            if(mode=="source_units_unknown")result.unitDescription="source units unknown; arbitrary export convention; physical scale not measured";
            else if(mode=="user_declared_units"&&std::isfinite(meters)&&meters>0)result.unitDescription=QString("user-declared %1 m/source unit; physical scale not measured").arg(meters,0,'g',12);
            else result.unitDescription="FBX unit provenance unavailable; physical scale not measured";
            const double multiplier=parameters["uniform_scale"].toDouble(std::numeric_limits<double>::quiet_NaN());
            if(std::isfinite(multiplier)&&multiplier>0)result.unitDescription+=QString("; uniform export multiplier %1").arg(multiplier,0,'g',12);
        }
        const bool baked=result.kind=="baked_mesh"||result.kind=="asset_export"||fbx;
        QHash<QString,QJsonObject> slotBindings;
        if(display.contains("materials")){
            require(fbx&&display["materials"].isArray(),"Per-slot materials require an FBX-import viewer descriptor");
            const auto entries=display["materials"].toArray();require(!entries.isEmpty()&&entries.size()<=128,"Invalid FBX material count");
            for(const auto &value:entries){
                require(value.isObject(),"Invalid FBX material binding");const auto entry=value.toObject();const auto name=entry["name"].toString();
                require(!name.isEmpty()&&!slotBindings.contains(name),"Duplicate or empty FBX material name");
                require(!entry["color"].toString().isEmpty()&&entry["color_interpretation"]=="captured_appearance","Missing FBX captured-color binding");
                if(!entry["normal"].toString().isEmpty())require(entry["normal_convention"]=="OpenGL","FBX viewer requires canonical OpenGL normal maps");
                slotBindings.insert(name,entry);
            }
        }
        const auto normalName=material["normal"].toString(),aoName=material["ao"].toString();
        require(baked||(normalName.isEmpty()&&aoName.isEmpty()&&!material.contains("orm")),"Map material is not supported for this artifact kind");
        if(!normalName.isEmpty())require(material["normal_convention"]=="OpenGL","Unsupported tangent-normal convention");
        if(baked&&slotBindings.isEmpty())require(material["color_interpretation"]=="captured_appearance","Unsupported captured-color interpretation");
        bool needsTangents=!normalName.isEmpty();for(const auto &binding:slotBindings)needsTangents|=!binding["normal"].toString().isEmpty();
        require(!files.isEmpty() && files.size()<=2048,"Invalid artifact file inventory");
        for(auto it=files.begin();it!=files.end();++it)require(digest(safeFile(root,it.key()))==it.value().toString().toLatin1(),"Artifact content hash mismatch: "+it.key());
        QJsonObject referenceMaterial;
        if(result.kind=="master" && manifest["method"].toString().startsWith("reference_silhouettes_") && files.contains("model.glb"))
            referenceMaterial=referencePbr(safeFile(root,"model.glb"));
        result.hasFinalMaterial=baked || !referenceMaterial.isEmpty();
        const auto wire=display["native_wire"].toObject();
        result.nativeTopology=manifest["native_topology"].toObject();if(result.nativeTopology.isEmpty())result.nativeTopology=manifest["processing"].toObject()["native_topology"].toObject();
        if(!wire.isEmpty()){
            require(result.kind!="master"&&wire["format"]=="float32le xyzxyz per native undirected polygon edge"&&wire["space"]=="display coordinates","Unsupported native wire format/frame");
            const auto count=wire["edge_count"].toInteger(-1);require(count>0&&count<=4000000,"Invalid native edge count");
            for(const auto &key:{"geometry_vertices","faces","quads","triangles","ngons","render_triangles"}){
                const auto v=result.nativeTopology[key];const auto n=v.toInteger(-1);require(v.isDouble()&&n>=0&&n<=1000000000&&v.toDouble()==double(n),"Invalid native topology counts");
            }
            require(result.nativeTopology["quads"].toInteger()>0&&result.nativeTopology["faces"].toInteger()==result.nativeTopology["quads"].toInteger()+result.nativeTopology["triangles"].toInteger()+result.nativeTopology["ngons"].toInteger(),"Native wire is not bound to quad topology");
            const auto name=wire["path"].toString();require(files.contains(name),"Native edge data is not registered");QFile edges(safeFile(root,name));
            require(edges.open(QIODevice::ReadOnly)&&edges.size()==count*6*qint64(sizeof(float)),"Native edge data length mismatch");result.nativeEdges=edges.readAll();
            for(qint64 i=0;i<count;++i){float e[6];std::memcpy(e,result.nativeEdges.constData()+i*6*sizeof(float),sizeof e);
                require(std::all_of(std::begin(e),std::end(e),[](float f){return std::isfinite(f);}),"Nonfinite native edge data");
                require(e[0]!=e[3]||e[1]!=e[4]||e[2]!=e[5],"Zero-length native edge");}
        }
        if(result.kind=="quad_mesh")require(!result.nativeEdges.isEmpty(),"Quad mesh has no registered native edge display");
        const auto uvPreview=manifest["processing"].toObject()["uv"].toObject()["preview"].toString();
        if(!uvPreview.isEmpty()){
            require(result.kind!="master"&&files.contains(uvPreview),"UV preview is not registered in derivative manifest");
            const auto path=safeFile(root,uvPreview);QImageReader reader(path);const auto size=reader.size();
            require(reader.format()=="png"&&size.width()>0&&size.height()>0&&size.width()<=4096&&size.height()<=4096,"Invalid or excessive UV preview");
            require(!reader.read().isNull(),"UV preview cannot be decoded");result.uvPreview=QUrl::fromLocalFile(path);
        }
        const auto objName=QDir(root).relativeFilePath(artifact["obj_path"].toString());
        require(files.contains(objName),"OBJ is not registered in manifest");
        QFile obj(safeFile(root,objName));require(obj.open(QIODevice::ReadOnly) && obj.size()<=1024ll*1024*1024,"Cannot open OBJ or OBJ exceeds 1 GiB viewer limit");
        QVector<QVector3D> positions,normals,averaged;
        QVector<QVector2D> uv;
        QList<Material> materials;
        QHash<QString,int> materialIds;
        QVector<Face> faces;
        int current=-1;
        auto loadMtl=[&](const QString &name){
            require(files.contains(name),"Unregistered MTL");
            QFile mtl(safeFile(root,name));require(mtl.open(QIODevice::ReadOnly) && mtl.size()<8*1024*1024,"Invalid MTL");
            int material=-1;
            while(!mtl.atEnd()){
                const auto raw=mtl.readLine(16384);require(raw.endsWith('\n')||mtl.atEnd(),"MTL line exceeds viewer limit");
                const auto line=raw.trimmed();
                const auto fields=line.simplified().split(' ');
                if(fields[0]=="newmtl"){
                    const auto label=QString::fromUtf8(line.mid(7).trimmed());
                    require(!label.isEmpty() && !materialIds.contains(label) && materials.size()<128,"Invalid or duplicate material");
                    material=materials.size();materialIds[label]=material;materials.append({label,{},1});
                }else if(fields[0]=="map_Kd"){
                    require(material>=0 && fields.size()==2 && !fields[1].startsWith('-'),"Unsupported texture map syntax");
                    const auto map=siblingReference(name,QString::fromUtf8(fields[1]));require(files.contains(map),"Unregistered texture map");
                    safeFile(root,map);materials[material].map=map;
                }else if(fields[0]=="d" || fields[0]=="Tr"){
                    require(material>=0 && fields.size()==2,"Invalid material opacity");
                    materials[material].opacity=fields[0]=="Tr"?1-number(fields[1]):number(fields[1]);
                    require(std::abs(materials[material].opacity-1)<0.0001f,"Viewer profile requires an opaque master");
                }else if(fields[0]=="Kd"){
                    require(material>=0 && fields.size()==4,"Invalid diffuse material color");
                    const auto r=number(fields[1]),g=number(fields[2]),b=number(fields[3]);
                    require(r>=0 && r<=1 && g>=0 && g<=1 && b>=0 && b<=1,"Unsupported diffuse material range");
                    materials[material].diffuse=QColor::fromRgbF(r,g,b);
                }else if(fields[0].startsWith("map_")||fields[0]=="bump"||fields[0]=="norm"){
                    require(baked&&material>=0&&fields.size()==2,"Unsupported material map");
                    const auto map=siblingReference(name,QString::fromUtf8(fields[1]));
                    const bool normal=fields[0]=="norm"||fields[0]=="map_Bump"||fields[0]=="bump";
                    const bool ao=fields[0]=="map_AO";
                    const auto binding=slotBindings.value(materials[material].name);const auto boundNormal=slotBindings.isEmpty()?normalName:binding["normal"].toString(),boundAo=slotBindings.isEmpty()?aoName:binding["ao"].toString();
                    require((normal&&!boundNormal.isEmpty()&&map==boundNormal)||(ao&&!boundAo.isEmpty()&&map==boundAo),"Unrecognized derivative map binding");
                    require(files.contains(map),"Unregistered derivative map");safeFile(root,map);
                }
            }
        };
        while(!obj.atEnd()){
            const auto raw=obj.readLine(16384);require(raw.endsWith('\n')||obj.atEnd(),"OBJ line exceeds viewer limit");
            const auto line=raw.trimmed();
            const auto f=line.simplified().split(' ');
            if(f[0]=="v"){
                require(f.size()>=4 && positions.size()<10000000,"Invalid or excessive vertex data");
                positions.append(QVector3D(number(f[1]),number(f[2]),number(f[3])));
            }else if(f[0]=="vt"){
                require(f.size()>=3 && uv.size()<30000000,"Invalid or excessive UV data");uv.append(QVector2D(number(f[1]),number(f[2])));
            }else if(f[0]=="vn"){
                require(f.size()>=4 && normals.size()<30000000,"Invalid normal data");normals.append(QVector3D(number(f[1]),number(f[2]),number(f[3])));
            }else if(f[0]=="mtllib"){
                require(f.size()==2,"Unsupported MTL declaration");loadMtl(siblingReference(objName,QString::fromUtf8(f[1])));
            }else if(f[0]=="usemtl"){
                const auto name=QString::fromUtf8(line.mid(7).trimmed());require(materialIds.contains(name),"Undefined OBJ material");current=materialIds[name];
            }else if(f[0]=="f"){
                require(f.size()==4 && current>=0 && faces.size()<10000000,"Viewer requires validated triangular faces with materials");
                Face face{};face.material=current;
                for(int corner=0;corner<3;++corner){
                    const auto ids=f[corner+1].split('/');require(ids.size()>=2 && !ids[1].isEmpty(),"Missing OBJ UV");
                    face.p[corner]=index(ids[0],positions.size());face.uv[corner]=index(ids[1],uv.size());
                    face.normal[corner]=ids.size()>=3 && !ids[2].isEmpty()?index(ids[2],normals.size()):-1;
                }
                faces.append(face);
            }
        }
        require(!positions.isEmpty() && !faces.isEmpty(),"Empty master");
        QByteArray tangentBytes;
        if(needsTangents){
            const auto tangentName=display["tangents"].toString();
            require(!tangentName.isEmpty()&&files.contains(tangentName),"Missing registered MikkTSpace tangents");
            require(display["tangent_format"]=="float32le xyzw per OBJ face corner; w=bitangent_sign","Unsupported tangent sidecar format");
            QFile tangents(safeFile(root,tangentName));require(tangents.open(QIODevice::ReadOnly)&&tangents.size()==qint64(faces.size())*3*4*sizeof(float),"Tangent sidecar count mismatch");
            tangentBytes=tangents.readAll();
        }
        result.vertices=positions.size();result.triangles=faces.size();
        result.minimum=result.maximum=positions[0];averaged.resize(positions.size());
        for(const auto &p:positions)for(int a=0;a<3;++a){result.minimum[a]=std::min(result.minimum[a],p[a]);result.maximum[a]=std::max(result.maximum[a],p[a]);}
        const auto diagonal=(result.maximum-result.minimum).length();
        require(std::isfinite(diagonal) && diagonal>0.000001f,"Zero-size master or geometry exceeds float display range");
        for(const auto &face:faces){const auto n=QVector3D::crossProduct(positions[face.p[1]]-positions[face.p[0]],positions[face.p[2]]-positions[face.p[0]]);for(int a=0;a<3;++a)averaged[face.p[a]]+=n;}
        for(auto &n:averaged)n.normalize();
        QVector<int> counts(materials.size());for(const auto &face:faces)++counts[face.material];
        QVector<int> remap(materials.size(),-1);
        auto readMap=[&](const QString &name){
            require(files.contains(name),"Unregistered material image");QImageReader reader(safeFile(root,name));reader.setAutoTransform(false);
            require(reader.canRead(),"Texture header cannot be decoded");
            require(reader.size().width()>0&&reader.size().height()>0&&qint64(reader.size().width())*reader.size().height()<=64ll*1024*1024,"Texture exceeds viewer limit");
            auto image=reader.read();require(!image.isNull(),"Texture decode failed");return image.convertToFormat(QImage::Format_RGBA8888).mirrored(false,true);
        };
        const auto normalImage=normalName.isEmpty()?QImage():readMap(normalName),aoImage=aoName.isEmpty()?QImage():readMap(aoName);
        for(auto it=slotBindings.begin();it!=slotBindings.end();++it)require(materialIds.contains(it.key()),"FBX material binding has no OBJ slot");
        for(int m=0;m<materials.size();++m){
            if(!counts[m])continue;
            require(slotBindings.isEmpty()||slotBindings.contains(materials[m].name),"Used FBX slot has no material binding");
            const auto binding=slotBindings.isEmpty()?material:slotBindings.value(materials[m].name);
            require(!materials[m].map.isEmpty(),"Used material has no texture");
            auto image=readMap(materials[m].map);
            if(baked){
                const auto declared=binding["color"].toString();
                require(files.contains(declared)&&files.value(materials[m].map)==files.value(declared),"Captured-color binding mismatch");
            }
            ViewerPartData part;part.name=materials[m].name;part.texture=image;part.diffuse=materials[m].diffuse;part.minimum=result.minimum;part.maximum=result.maximum;
            part.normalMap=slotBindings.isEmpty()?normalImage:binding["normal"].toString().isEmpty()?QImage():readMap(binding["normal"].toString());
            part.aoMap=slotBindings.isEmpty()?aoImage:binding["ao"].toString().isEmpty()?QImage():readMap(binding["ao"].toString());
            if(binding.contains("orm")) {
                // One linear texture serves all three channels without allocating
                // a second GPU copy for the greyscale AO compatibility map.
                auto packed=readMap(binding["orm"].toString());
                require(packed.size()==image.size()&&packed.size()==part.aoMap.size(),"ORM map size mismatch");
                part.aoMap=packed;
                part.packedOrm=true;
            }
            const auto factors=referenceMaterial.isEmpty()?binding:referenceMaterial;
            part.roughness=float(factors["roughness"].toDouble(0.8));part.metallic=float(factors["metallic"].toDouble(0));
            require(std::isfinite(part.roughness)&&part.roughness>=0&&part.roughness<=1&&std::isfinite(part.metallic)&&part.metallic>=0&&part.metallic<=1,"Invalid material scalar");
            part.vertices.reserve(qsizetype(counts[m])*3*(part.normalMap.isNull()?8:14)*sizeof(float));remap[m]=result.parts.size();result.parts.append(part);
        }
        qsizetype faceIndex=0;
        for(const auto &face:faces){
            auto &part=result.parts[remap[face.material]];
            for(int c=0;c<3;++c){const auto p=positions[face.p[c]],n=face.normal[c]<0?averaged[face.p[c]]:normals[face.normal[c]].normalized();const auto t=uv[face.uv[c]];
                QVector3D tangent,bitangent;
                if(!tangentBytes.isEmpty()){
                    float values[4];std::memcpy(values,tangentBytes.constData()+((faceIndex*3+c)*4*sizeof(float)),sizeof values);
                    require(std::all_of(std::begin(values),std::end(values),[](float v){return std::isfinite(v);}),"Nonfinite tangent data");
                    tangent={values[0],values[1],values[2]};require(std::abs(tangent.length()-1)<0.02f&&std::abs(std::abs(values[3])-1)<0.001f&&std::abs(QVector3D::dotProduct(tangent,n))<0.03f,"Invalid tangent basis");
                    bitangent=QVector3D::crossProduct(n,tangent)*values[3];
                }
                const float vertex[]{p.x(),p.y(),p.z(),n.x(),n.y(),n.z(),t.x(),t.y(),tangent.x(),tangent.y(),tangent.z(),bitangent.x(),bitangent.y(),bitangent.z()};part.vertices.append(reinterpret_cast<const char*>(vertex),(part.normalMap.isNull()?8:14)*sizeof(float));}
            ++faceIndex;
        }
        const auto validation=manifest["validation"].toObject();
        const bool importedSource=manifest["method"]=="external_mesh"||manifest["lineage"].toObject().contains("master_artifact_id");
        result.up=vector(validation["preview_orientation"].toObject()["world_up"],importedSource?QVector3D(0,0,1):QVector3D(0,1,0));
        const auto defaultView=importedSource?QVector3D(1,-1,.65f).normalized():QVector3D(0,0,1);
        const auto previews=validation["previews"].toArray();
        result.direction=previews.isEmpty()?defaultView:vector(previews[0].toObject()["view_direction"],defaultView);
    }catch(const std::exception &e){result.parts.clear();result.error=QString::fromUtf8(e.what());}
    return result;
}

Viewer::Viewer(QObject *parent):QObject(parent){updateCamera();}
void Viewer::clear(){
    ++generation_;loading_=false;hasNormalMap_=false;hasAoMap_=false;hasFinalMaterial_=false;error_.clear();statistics_.clear();
    if(diagnosticsEnabled_)emit diagnosticLoadEvent({{"state","cleared"},{"current_generation",qint64(generation_)}});
    uvPreview_.clear();
    appliedGeneration_=0;loadedArtifactId_.clear();
    nativeWireGeometry_=nullptr;nativeEdgeCount_=0;
    parts_.clear();for(auto *o:objects_)o->deleteLater();objects_.clear();
    emit changed();
}
void Viewer::load(const QJsonObject &artifact){
    const auto generation=++generation_;loading_=true;hasNormalMap_=false;hasAoMap_=false;hasFinalMaterial_=false;error_.clear();statistics_.clear();
    if(diagnosticsEnabled_)emit diagnosticLoadEvent({{"state","requested"},{"request_generation",qint64(generation)},{"artifact_id",artifact["artifact_id"]}});
    uvPreview_.clear();
    appliedGeneration_=0;loadedArtifactId_.clear();
    nativeWireGeometry_=nullptr;nativeEdgeCount_=0;
    parts_.clear();for(auto *o:objects_)o->deleteLater();objects_.clear();emit changed();
    auto watcher=new QFutureWatcher<ViewerSceneData>(this);
    connect(watcher,&QFutureWatcher<ViewerSceneData>::finished,this,[this,watcher,generation]{
        const auto scene=watcher->result();watcher->deleteLater();if(generation!=generation_){if(diagnosticsEnabled_)emit diagnosticLoadEvent({{"state","discarded"},{"request_generation",qint64(generation)},{"current_generation",qint64(generation_)},{"artifact_id",scene.artifactId}});emit staleLoadDiscarded();return;}
        applyScene(scene,generation);
    });
    watcher->setFuture(QtConcurrent::run([artifact]{return loadViewerScene(artifact);}));
}
void Viewer::applyScene(const ViewerSceneData &scene,quint64 generation){
        loading_=false;error_=scene.error;
        if(error_.isEmpty()){
            hasFinalMaterial_=scene.hasFinalMaterial;
            parts_.clear();for(auto *o:objects_)o->deleteLater();objects_.clear();
            QStringList textures;
            for(const auto &p:scene.parts){
                auto geometry=diagnosticsEnabled_?static_cast<QQuick3DGeometry*>(new ObservedResource<QQuick3DGeometry>):new QQuick3DGeometry;geometry->setParent(this);objects_<<geometry;
                geometry->setStride((p.normalMap.isNull()?8:14)*sizeof(float));geometry->setPrimitiveType(QQuick3DGeometry::PrimitiveType::Triangles);
                geometry->addAttribute(QQuick3DGeometry::Attribute::PositionSemantic,0,QQuick3DGeometry::Attribute::F32Type);
                geometry->addAttribute(QQuick3DGeometry::Attribute::NormalSemantic,3*sizeof(float),QQuick3DGeometry::Attribute::F32Type);
                geometry->addAttribute(QQuick3DGeometry::Attribute::TexCoordSemantic,6*sizeof(float),QQuick3DGeometry::Attribute::F32Type);
                if(!p.normalMap.isNull()){
                    geometry->addAttribute(QQuick3DGeometry::Attribute::TangentSemantic,8*sizeof(float),QQuick3DGeometry::Attribute::F32Type);
                    geometry->addAttribute(QQuick3DGeometry::Attribute::BinormalSemantic,11*sizeof(float),QQuick3DGeometry::Attribute::F32Type);
                }
                geometry->setVertexData(p.vertices);geometry->setBounds(p.minimum,p.maximum);
                auto texture=diagnosticsEnabled_?static_cast<QQuick3DTextureData*>(new ObservedResource<QQuick3DTextureData>):new QQuick3DTextureData;texture->setParent(this);objects_<<texture;
                texture->setSize(p.texture.size());texture->setFormat(QQuick3DTextureData::RGBA8);texture->setHasTransparency(false);
                texture->setTextureData(QByteArray(reinterpret_cast<const char*>(p.texture.constBits()),p.texture.sizeInBytes()));
                auto dataMap=[&](const QImage &image)->QQuick3DTextureData*{
                    if(image.isNull())return nullptr;auto *data=diagnosticsEnabled_?static_cast<QQuick3DTextureData*>(new ObservedResource<QQuick3DTextureData>):new QQuick3DTextureData;data->setParent(this);objects_<<data;
                    data->setSize(image.size());data->setFormat(QQuick3DTextureData::RGBA8);data->setHasTransparency(false);
                    data->setTextureData(QByteArray(reinterpret_cast<const char*>(image.constBits()),image.sizeInBytes()));return data;
                };
                hasNormalMap_|=!p.normalMap.isNull();hasAoMap_|=!p.aoMap.isNull();
                parts_<<QVariantMap{{"geometry",QVariant::fromValue(geometry)},{"textureData",QVariant::fromValue(texture)},
                    {"normalData",QVariant::fromValue(dataMap(p.normalMap))},{"aoData",QVariant::fromValue(dataMap(p.aoMap))},
                    {"packedOrm",p.packedOrm},{"roughness",p.roughness},{"metallic",p.metallic},{"name",p.name},{"diffuseColor",p.diffuse}};
                textures<<QString("%1 × %2").arg(p.texture.width()).arg(p.texture.height());
            }
            minimum_=scene.minimum;maximum_=scene.maximum;
            center_=(scene.minimum+scene.maximum)*0.5f;uvPreview_=scene.uvPreview;
            if(!scene.nativeEdges.isEmpty()){
                auto *wire=diagnosticsEnabled_?static_cast<QQuick3DGeometry*>(new ObservedResource<QQuick3DGeometry>):new QQuick3DGeometry;wire->setParent(this);objects_<<wire;wire->setStride(3*sizeof(float));wire->setPrimitiveType(QQuick3DGeometry::PrimitiveType::Lines);
                wire->addAttribute(QQuick3DGeometry::Attribute::PositionSemantic,0,QQuick3DGeometry::Attribute::F32Type);wire->setVertexData(scene.nativeEdges);wire->setBounds(scene.minimum,scene.maximum);
                nativeWireGeometry_=wire;nativeEdgeCount_=scene.nativeEdges.size()/(6*sizeof(float));
            }
            statistics_=QString("%1 %2 · %3 loaded OBJ positions · %4 triangles · %5 render corners (viewer buffer) · %6 · %7 · %8").arg(scene.identityScope.isEmpty()?scene.kind:"FBX import descriptor",scene.artifactId.left(8)).arg(scene.vertices).arg(scene.triangles).arg(scene.triangles*3).arg(textures.join(", "),scene.qualityStatus,scene.unitDescription);
            if(!scene.nativeTopology.isEmpty())statistics_.prepend(QString("Native %1 faces (%2 quads, %3 triangles, %4 n-gons) · ").arg(scene.nativeTopology["faces"].toInteger()).arg(scene.nativeTopology["quads"].toInteger()).arg(scene.nativeTopology["triangles"].toInteger()).arg(scene.nativeTopology["ngons"].toInteger()));
            if(!holdCamera_||!cameraInitialized_){
                radius_=std::max(0.001f,(scene.maximum-scene.minimum).length()*0.5f);
                up_=scene.up.normalized();initialPitch_=qRadiansToDegrees(std::asin(std::clamp(QVector3D::dotProduct(scene.direction,up_),-0.99f,0.99f)));
                front_=(scene.direction-up_*QVector3D::dotProduct(scene.direction,up_)).normalized();if(front_.lengthSquared()<0.1f)front_={0,0,1};
                fit();cameraInitialized_=true;
            }
            appliedGeneration_=generation;loadedArtifactId_=scene.artifactId;
        }
        if(diagnosticsEnabled_)emit diagnosticLoadEvent({{"state",error_.isEmpty()?"cpu_applied":"failed"},{"request_generation",qint64(generation)},{"current_generation",qint64(generation_)},{"artifact_id",scene.artifactId}});
        emit changed();if(error_.isEmpty())emit loaded();
}
void Viewer::setPreparedScene(const ViewerSceneData &scene){clear();applyScene(scene,generation_);}
void Viewer::initializeSharedCamera(const ViewerSceneData &scene){
    minimum_=scene.minimum;maximum_=scene.maximum;center_=(minimum_+maximum_)*0.5f;
    radius_=std::max(0.0000001f,(maximum_-minimum_).length()*0.5f);
    up_=scene.up.normalized();initialPitch_=qRadiansToDegrees(std::asin(std::clamp(QVector3D::dotProduct(scene.direction,up_),-0.99f,0.99f)));
    front_=(scene.direction-up_*QVector3D::dotProduct(scene.direction,up_)).normalized();if(front_.lengthSquared()<0.1f)front_={0,0,1};
    cameraInitialized_=true;fit();
}
qint64 Viewer::residentBytes() const{
    qint64 bytes=0;for(auto *object:objects_){if(auto *geometry=qobject_cast<QQuick3DGeometry*>(object))bytes+=geometry->vertexData().size()+geometry->indexData().size();else if(auto *texture=qobject_cast<QQuick3DTextureData*>(object))bytes+=texture->textureData().size();}return bytes;
}
void Viewer::setOrthographic(bool enabled){if(orthographic_==enabled)return;orthographic_=enabled;orthographicHeight_=distance_*2*std::tan(qDegreesToRadians(22.5f));emit cameraChanged();}
QVector3D Viewer::gridCenter() const {
    const auto halfExtent=(maximum_-minimum_)*0.5f;
    const QVector3D absoluteUp(std::abs(up_.x()),std::abs(up_.y()),std::abs(up_.z()));
    const auto belowCenter=QVector3D::dotProduct(halfExtent,absoluteUp);
    return center_-up_*(belowCenter+radius_*0.01f);
}

QJsonObject Viewer::diagnosticResourceSync() const {
    QJsonArray resources;bool ready=diagnosticsEnabled_&&!loading_&&!parts_.isEmpty()&&appliedGeneration_==generation_;
    for(auto *object:objects_){
        quint64 updates=0;quintptr node=0;QString kind;
        if(auto *geometry=dynamic_cast<ObservedResource<QQuick3DGeometry>*>(object)){updates=geometry->updates.load();node=geometry->backendNode.load();kind="geometry";}
        else if(auto *texture=dynamic_cast<ObservedResource<QQuick3DTextureData>*>(object)){updates=texture->updates.load();node=texture->backendNode.load();kind="texture";}
        else {ready=false;continue;}
        ready&=updates>0&&node!=0;resources.append(QJsonObject{{"frontend",objectIdentity(object)},{"backend",QString::number(node,16)},{"kind",kind},{"spatial_updates",qint64(updates)}});
    }
    return {{"generation",qint64(generation_)},{"applied_generation",qint64(appliedGeneration_)},{"artifact_id",loadedArtifactId_},{"all_spatial_nodes_synchronized",ready},{"resources",resources}};
}
QJsonObject Viewer::diagnosticSnapshot() const {
    QJsonArray parts;
    for(const auto &value:parts_){
        const auto part=value.toMap();auto *geometry=part["geometry"].value<QQuick3DGeometry*>();if(!geometry)continue;
        const auto data=geometry->vertexData();QJsonObject fields;
        for(const auto &field:QList<QPair<QString,int>>{{"positions",0},{"normals",3},{"uv",6},{"tangents",8},{"bitangents",11}}){
            const int width=field.first=="uv"?2:3;if((field.second+width)*int(sizeof(float))>geometry->stride())continue;
            QCryptographicHash hash(QCryptographicHash::Sha256);
            for(qsizetype i=0;i+geometry->stride()<=data.size();i+=geometry->stride())hash.addData(QByteArrayView(data.constData()+i+field.second*sizeof(float),width*sizeof(float)));
            fields[field.first]=QString::fromLatin1(hash.result().toHex());
        }
        QJsonObject textures;
        for(const QString role:{"textureData","normalData","aoData"}){
            auto *texture=part[role].value<QQuick3DTextureData*>();if(!texture){textures[role]=QJsonValue::Null;continue;}
            const auto bytes=texture->textureData();textures[role]=QJsonObject{{"decoded_rgba_sha256",byteHash(bytes)},{"bytes",qint64(bytes.size())},{"width",texture->size().width()},{"height",texture->size().height()},{"format",int(texture->format())},{"has_transparency",texture->hasTransparency()},{"frontend",objectIdentity(texture)}};
        }
        parts.append(QJsonObject{{"name",part["name"].toString()},{"frontend",objectIdentity(geometry)},{"vertices_sha256",byteHash(data)},{"vertex_bytes",qint64(data.size())},{"index_sha256",byteHash(geometry->indexData())},{"index_bytes",qint64(geometry->indexData().size())},{"primitive",int(geometry->primitiveType())},{"stride",geometry->stride()},{"semantic_sha256",fields},{"textures",textures},{"roughness",part["roughness"].toDouble()},{"metallic",part["metallic"].toDouble()},{"diffuse",part["diffuseColor"].value<QColor>().name(QColor::HexArgb)}});
    }
    return {{"sync",diagnosticResourceSync()},{"parts",parts},{"native_wire_sha256",byteHash(nativeWireGeometry_?nativeWireGeometry_->vertexData():QByteArray())},{"native_edge_count",nativeEdgeCount_},{"index_scope","Non-indexed OBJ corner buffers; empty index data is explicitly hashed"},{"texture_scope","Actual uploaded frontend bytes: decoded RGBA8888, vertical mirror, no auto orientation"}};
}
void Viewer::fit(){
    target_=center_;yaw_=0;pitch_=initialPitch_;updateCamera();
    const auto right=cameraRotation_.rotatedVector({1,0,0}),up=cameraRotation_.rotatedVector({0,1,0}),back=cameraRotation_.rotatedVector({0,0,1});
    const float tangent=std::tan(qDegreesToRadians(22.5f));distance_=0;
    for(int i=0;i<8;++i){
        const QVector3D point(i&1?maximum_.x():minimum_.x(),i&2?maximum_.y():minimum_.y(),i&4?maximum_.z():minimum_.z());
        const auto delta=point-center_;const float depth=QVector3D::dotProduct(delta,back);
        distance_=std::max(distance_,depth+std::abs(QVector3D::dotProduct(delta,up))/tangent);
        distance_=std::max(distance_,depth+std::abs(QVector3D::dotProduct(delta,right))/(tangent*aspect_));
    }
    distance_+=radius_*0.15f;orthographicHeight_=distance_*2*std::tan(qDegreesToRadians(22.5f));updateCamera();
}
void Viewer::orbit(float dx,float dy){yaw_-=dx*0.3f;pitch_=std::clamp(pitch_+dy*0.3f,-85.0f,85.0f);updateCamera();}
void Viewer::pan(float dx,float dy,float height){const auto right=cameraRotation_.rotatedVector({1,0,0}),up=cameraRotation_.rotatedVector({0,1,0});target_+=(-right*dx+up*dy)*(distance_/std::max(height,100.0f));updateCamera();}
void Viewer::zoom(float delta){const auto factor=std::exp(-delta*0.001f);distance_=std::clamp(distance_*factor,radius_*0.03f,radius_*1000);if(orthographic_)orthographicHeight_=std::clamp(orthographicHeight_*factor,radius_*0.001f,radius_*2000);updateCamera();}
void Viewer::updateCamera(){
    const auto horizontal=QQuaternion::fromAxisAndAngle(up_,yaw_).rotatedVector(front_);
    const auto direction=(horizontal*std::cos(qDegreesToRadians(pitch_))+up_*std::sin(qDegreesToRadians(pitch_))).normalized();
    const auto right=QVector3D::crossProduct(up_,direction).normalized(),cameraUp=QVector3D::crossProduct(direction,right).normalized();
    QMatrix3x3 basis;for(int r=0;r<3;++r){basis(r,0)=right[r];basis(r,1)=cameraUp[r];basis(r,2)=direction[r];}
    cameraRotation_=QQuaternion::fromRotationMatrix(basis);cameraPosition_=target_+direction*distance_;emit cameraChanged();
}
