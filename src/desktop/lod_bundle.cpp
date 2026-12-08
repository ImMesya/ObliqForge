#include "lod_bundle.h"
#include "viewer.h"
#include <QImageReader>
#include <algorithm>
#include <cmath>
#include <limits>
#ifdef Q_OS_WIN
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#endif

namespace {
void require(bool okay,const QString &message){if(!okay)throw std::runtime_error(message.toStdString());}
void rejectReparse(QString path){
    path=QDir::cleanPath(QFileInfo(path).absoluteFilePath());
    while(!path.isEmpty()){
#ifdef Q_OS_WIN
        const auto flags=GetFileAttributesW(reinterpret_cast<LPCWSTR>(QDir::toNativeSeparators(path).utf16()));
        require(flags!=INVALID_FILE_ATTRIBUTES&&!(flags&FILE_ATTRIBUTE_REPARSE_POINT),"LOD path is unavailable or contains a reparse point");
#else
        const QFileInfo entry(path);
        require(entry.exists() && !entry.isSymLink(), "LOD path is unavailable or linked");
#endif
        const auto parent=QFileInfo(path).dir().absolutePath();if(parent==path)break;path=parent;
    }
}
QString file(const QString &root,const QString &relative){
    require(!relative.isEmpty()&&!QDir::isAbsolutePath(relative)&&!relative.contains(':')&&!relative.contains('\\'),"Invalid LOD-relative path");
    for(const auto &part:relative.split('/'))require(!part.isEmpty()&&part!="."&&part!="..","LOD path traversal");
    const auto path=QDir(root).absoluteFilePath(relative);rejectReparse(path);
    const auto actual=QFileInfo(path).canonicalFilePath();
#ifdef Q_OS_WIN
    const bool contained=actual.startsWith(root+"/", Qt::CaseInsensitive);
#else
    const bool contained=actual.startsWith(root+"/");
#endif
    require(QFileInfo(actual).isFile() && contained, "LOD member escaped its directory");
    return actual;
}
QString digest(const QString &path){QFile f(path);require(f.open(QIODevice::ReadOnly),"Cannot read LOD member");QCryptographicHash h(QCryptographicHash::Sha256);require(h.addData(&f),"Cannot hash LOD member");return QString::fromLatin1(h.result().toHex());}
QJsonObject object(const QString &path){QFile f(path);require(f.open(QIODevice::ReadOnly)&&f.size()<=8*1024*1024,"Invalid or excessive LOD metadata");QJsonParseError error;const auto d=QJsonDocument::fromJson(f.readAll(),&error);require(error.error==QJsonParseError::NoError&&d.isObject(),"Invalid LOD JSON object");return d.object();}
qint64 integer(const QJsonValue &v,qint64 low,qint64 high,const QString &label){const auto n=v.toInteger(-1);require(v.isDouble()&&v.toDouble()==double(n)&&n>=low&&n<=high,"Invalid LOD "+label);return n;}
QVector3D point(const QJsonValue &v){const auto a=v.toArray();require(a.size()==3,"Invalid common LOD bounds");QVector3D p;for(int i=0;i<3;++i){const auto n=a[i].toDouble(std::numeric_limits<double>::quiet_NaN());require(std::isfinite(n)&&std::abs(n)<1e15,"Nonfinite or excessive common LOD bounds");p[i]=float(n);}return p;}
}

LodBundleData loadLodBundle(const QString &suppliedPath,const QJsonObject &registered){
    LodBundleData result;
    try{
        const auto local=QUrl(suppliedPath).isLocalFile()?QUrl(suppliedPath).toLocalFile():suppliedPath;
        require(QDir::isAbsolutePath(local),"Choose an absolute local lods.json path");rejectReparse(local);
        const auto path=QFileInfo(local).canonicalFilePath(),manifestName=QFileInfo(path).fileName();const bool fbx=manifestName=="fbxlods.json";
        require(fbx||manifestName=="lods.json","Choose lods.json or fbxlods.json from an extracted portable set");
        const auto root=QFileInfo(path).dir().canonicalPath();result.directory=root;
        if(!registered.isEmpty()){
            const auto anchored=viewerArtifactHashes(registered);require(!anchored.contains("error"),anchored["error"].toString());
            require(QFileInfo(registered["directory"].toString()).canonicalFilePath()==root,"Registered LOD directory mismatch");
            require(registered["manifest"].toObject()["kind"]==(fbx?"fbx_lod_set":"lod_set")&&anchored[manifestName]==digest(path),"Registered LOD manifest binding mismatch");
        }
        const auto inventory=object(file(root,"SHA256SUMS.json"));require(inventory["schema_version"].toInt()==1,"Unsupported LOD checksum schema");
        const auto hashes=inventory["files"].toObject();require(hashes.size()>3&&hashes.size()<=2048&&!hashes.contains("SHA256SUMS.json")&&hashes.contains(manifestName),"Invalid LOD checksum inventory");
        QSet<QString> folded;const QRegularExpression sha("^[0-9a-f]{64}$");
        for(auto it=hashes.begin();it!=hashes.end();++it){
            require(!folded.contains(it.key().toCaseFolded()),"Duplicate case-insensitive LOD path");folded.insert(it.key().toCaseFolded());
            require(it.value().isString()&&sha.match(it.value().toString()).hasMatch(),"Invalid LOD SHA256");
            require(digest(file(root,it.key()))==it.value().toString(),"LOD member integrity failed: "+it.key());
        }
        const auto metadata=object(path);require(metadata["schema_version"].toInt()==1&&metadata["kind"]==(fbx?"obliqforge_fbx_lod_set":"obliqforge_lod_set")&&metadata["strategy"]==(fbx?"export_existing_levels":"independent_rebake"),"Unsupported portable LOD set");
        const auto frame=metadata["common_frame"].toObject();result.minimum=point(frame["bounds_min"]);result.maximum=point(frame["bounds_max"]);
        double diagonal=0;for(int a=0;a<3;++a){require(result.maximum[a]>=result.minimum[a],"Inverted common LOD bounds");diagonal=std::hypot(diagonal,double(result.maximum[a])-result.minimum[a]);}require(diagonal>1e-6&&std::isfinite(diagonal),"Empty common LOD bounds");
        const auto switching=metadata["switching"].toObject();require(switching["metric"]=="source_bbox_projected_height","Unsupported LOD switching metric");
        const auto levels=metadata["levels"].toArray(),thresholds=switching["thresholds"].toArray();require(levels.size()>=2&&levels.size()<=4&&thresholds.size()>=levels.size()-1&&thresholds.size()<=3,"Invalid LOD count/thresholds");
        double previous=2;for(const auto &v:thresholds){const auto t=v.toDouble(-1);require(std::isfinite(t)&&t>0&&t<=1&&t<previous,"LOD thresholds must strictly descend in (0,1]");previous=t;}
        const double hysteresis=switching["hysteresis"].toDouble(-1);require(std::isfinite(hysteresis)&&hysteresis>=0&&hysteresis<=0.25,"Invalid LOD hysteresis");
        qint64 previousBudget=std::numeric_limits<qint64>::max();
        for(int index=0;index<levels.size();++index){
            const auto level=levels[index].toObject();require(integer(level["index"],0,3,"index")==index,"LOD indices must be ordered and contiguous");
            const auto triangles=integer(level["actual_triangles"],1,10000000,"triangle count");
            const auto requested=fbx?triangles:index?integer(level["requested_triangles"],1,10000000,"triangle budget"):triangles;
            if(fbx){
                require(integer(level["original_index"],0,3,"original index")==index,"FBX levels must preserve original LOD indices");
                require(!QUuid(level["source_artifact_id"].toString()).isNull()&&QRegularExpression("^[0-9a-f]{64}$").match(level["source_manifest_sha256"].toString()).hasMatch(),"FBX level lacks source identity/hash");
            }else require(index||level["requested_triangles"].isNull(),"LOD0 must reuse source without a new budget");
            require(requested<previousBudget,"LOD counts/budgets must strictly descend");previousBudget=requested;
            const auto geometryVertices=integer(level["geometry_vertices"],1,30000000,"geometry vertex count"),renderVertices=integer(level["render_vertices"],1,30000000,"render vertex count");
            const auto objVertices=fbx?geometryVertices:renderVertices;
            if(fbx)require(renderVertices==triangles*3&&geometryVertices<=renderVertices,"FBX geometry/render representation counts differ");
            const auto resolution=integer(level["texture_resolution"],256,4096,"texture resolution");require((resolution&(resolution-1))==0,"Unsupported LOD texture resolution");
            const auto id=level["artifact_id"].toString();require(!QUuid(id).isNull(),"Invalid LOD artifact identity");
            const auto prefix=QString("LOD%1/").arg(index),viewerName=level["viewer_manifest"].toString();require(viewerName==prefix+"viewer-manifest.json","Invalid generated LOD viewer descriptor path");
            const auto descriptorSha=level["viewer_manifest_sha256"].toString();require(hashes[viewerName]==descriptorSha,"LOD viewer descriptor is not anchored");
            QJsonObject levelFiles;
            for(const auto &value:level["files"].toArray()){
                const auto member=value.toObject();const auto name=member["path"].toString();require(name.startsWith(prefix)&&!levelFiles.contains(name),"Invalid or duplicate LOD level member");
                require(hashes.contains(name)&&hashes[name]==member["sha256"],"LOD level checksum binding mismatch");
                const auto size=integer(member["bytes"],0,4ll*1024*1024*1024,"member size");require(QFileInfo(file(root,name)).size()==size,"LOD member length changed");levelFiles[name]=member["sha256"];
            }
            require(levelFiles.contains(viewerName),"LOD viewer descriptor missing from level inventory");
            const auto viewerPath=file(root,viewerName);const auto manifest=object(viewerPath),payload=manifest["files"].toObject();
            require(manifest["schema_version"].toInt()==1&&manifest["kind"]==(fbx?"fbx_asset":"asset_export")&&!payload.isEmpty(),"Invalid generated LOD viewer descriptor");
            QString viewerIdentity=id;
            if(fbx){
                viewerIdentity=manifest["descriptor_id"].toString();
                require(manifest["identity_scope"]=="portable_viewer_descriptor_not_project_artifact"&&!manifest.contains("artifact_id")&&!QUuid(viewerIdentity).isNull(),"FBX portable descriptor cannot impersonate a registered project artifact");
                require(manifest["source_artifact_id"]==level["source_artifact_id"]&&manifest["source_manifest_sha256"]==level["source_manifest_sha256"],"FBX descriptor source proof differs from its level");
            }else require(manifest["artifact_id"]==id,"Invalid generated LOD artifact identity");
            for(auto it=payload.begin();it!=payload.end();++it)require(levelFiles.contains(prefix+it.key())&&levelFiles[prefix+it.key()]==it.value(),"Unanchored LOD display dependency");
            const auto display=manifest["display"].toObject();const auto objName=display["obj"].toString();require(payload.contains(objName),"LOD display OBJ missing");
            const auto portableDisplay=level["display"].toObject();
            if(fbx){
                require(portableDisplay["obj"]==prefix+objName&&portableDisplay["tangents"]==prefix+display["tangents"].toString(),"FBX portable geometry references differ from its imported viewer descriptor");
                auto prefixedMaterial=[&prefix](QJsonObject material){for(const auto &key:{"color","normal","ao"})if(material.contains(key))material[key]=prefix+material[key].toString();return material;};
                if(display.contains("materials")){
                    QJsonArray expected;for(const auto &entry:display["materials"].toArray())expected.append(prefixedMaterial(entry.toObject()));
                    require(portableDisplay["materials"].isArray()&&portableDisplay["materials"].toArray()==expected,"FBX portable material slots differ from the imported viewer descriptor");
                }else require(portableDisplay["material"].toObject()==prefixedMaterial(display["material"].toObject()),"FBX portable material differs from the imported viewer descriptor");
            }
            require(display.contains("native_wire")==portableDisplay.contains("native_wire"),"LOD native-wire presence differs between portable and viewer descriptors");
            if(display.contains("native_wire")){
                const auto wireValue=display["native_wire"],portableWire=portableDisplay["native_wire"];
                require(wireValue.isObject()&&portableWire.isObject()&&!wireValue.toObject().isEmpty(),"Invalid LOD native-wire metadata");
                const auto wire=wireValue.toObject();const auto wirePath=wire["path"].toString();
                require(!wirePath.isEmpty()&&payload.contains(wirePath)&&levelFiles.contains(prefix+wirePath)&&hashes.contains(prefix+wirePath),"LOD native-wire dependency is not inventoried");
                auto expected=wire;expected["path"]=prefix+wirePath;
                require(portableWire.toObject()==expected,"LOD native-wire metadata differs from the prefixed viewer descriptor");
            }
            QJsonArray mapBindings;if(fbx&&display.contains("materials"))mapBindings=display["materials"].toArray();else mapBindings.append(display["material"].toObject());
            require(!mapBindings.isEmpty()&&mapBindings.size()<=128,"Invalid LOD material bindings");
            for(const auto &binding:mapBindings)for(const auto &key:{"color","normal","ao"})require(payload.contains(binding.toObject()[key].toString()),"LOD display needs all three bound maps");
            require(result.plannedResidentBytes+triangles*3*14*sizeof(float)+3*resolution*resolution*4<=LodResidentLimit,"LOD viewer resident limit exceeded before decoding");
            for(const auto &binding:mapBindings)for(const auto &key:{"color","normal","ao"}){QImageReader reader(file(root,prefix+binding.toObject()[key].toString()));require(reader.size()==QSize(int(resolution),int(resolution)),"LOD map header differs from declared bounded resolution");}
            QFile obj(file(root,prefix+objName));require(obj.open(QIODevice::ReadOnly)&&obj.size()<=triangles*1024+1024*1024,"LOD OBJ exceeds its declared geometry storage bound");
            qint64 faceCount=0,vertexCount=0,uvCount=0,normalCount=0;QSet<QByteArray> usedMaterials;
            while(!obj.atEnd()){
                const auto line=obj.readLine(16384).trimmed();require(line.size()<16383,"Excessive LOD OBJ line");
                if(line.startsWith("f "))require(++faceCount<=triangles,"LOD OBJ has undeclared faces");
                else if(line.startsWith("v "))require(++vertexCount<=objVertices,"LOD OBJ has undeclared vertices");
                else if(line.startsWith("vt "))require(++uvCount<=triangles*3+1024,"LOD OBJ has excessive UV attributes");
                else if(line.startsWith("vn "))require(++normalCount<=triangles*3+1024,"LOD OBJ has excessive normals");
                else if(line.startsWith("usemtl ")){usedMaterials.insert(line.mid(7));require(usedMaterials.size()<=128,"LOD OBJ has excessive materials");}
            }
            require(faceCount==triangles&&vertexCount==objVertices&&!usedMaterials.isEmpty(),"LOD displayed geometry/count preflight mismatch");
            const auto publicAsset=level["paths"].toObject()[fbx?"fbx":"glb"].toString();require(publicAsset==prefix+(fbx?"asset.fbx":"asset.glb")&&levelFiles.contains(publicAsset),"LOD public asset is missing");
            result.descriptors.append({{"artifact_id",viewerIdentity},{"directory",QFileInfo(viewerPath).dir().canonicalPath()},{"manifest_path",viewerPath},{"manifest_sha256",descriptorSha},{"manifest",manifest},{"obj_path",file(root,prefix+objName)}});
            result.plannedResidentBytes+=triangles*3*14*sizeof(float)+3*resolution*resolution*4*usedMaterials.size();
            const auto nativeWire=display["native_wire"].toObject();if(!nativeWire.isEmpty())result.plannedResidentBytes+=QFileInfo(file(root,prefix+nativeWire["path"].toString())).size();
            require(result.plannedResidentBytes<=LodResidentLimit,"LOD viewer resident limit exceeded: 512 MiB decoded textures and geometry; no partial set loaded");
        }
        qint64 actualBytes=0;
        for(int i=0;i<result.descriptors.size();++i){
            auto scene=loadViewerScene(result.descriptors[i]);require(scene.error.isEmpty(),scene.error);
            const auto level=levels[i].toObject();require(scene.triangles==level["actual_triangles"].toInteger()&&scene.vertices==level[fbx?"geometry_vertices":"render_vertices"].toInteger(),"LOD displayed geometry/count binding mismatch");
            if(fbx){qint64 renderedCorners=0;for(const auto &part:scene.parts){const qint64 stride=(part.normalMap.isNull()?8:14)*sizeof(float);require(part.vertices.size()%stride==0,"FBX render buffer stride mismatch");renderedCorners+=part.vertices.size()/stride;}require(renderedCorners==level["render_vertices"].toInteger(),"FBX actual render buffer count mismatch");}
            for(const auto &part:scene.parts){require(part.texture.width()==level["texture_resolution"].toInt()&&part.texture.height()==part.texture.width()&&part.normalMap.size()==part.texture.size()&&part.aoMap.size()==part.texture.size(),"LOD map dimensions/binding mismatch");actualBytes+=part.vertices.size()+part.texture.sizeInBytes()+part.normalMap.sizeInBytes()+part.aoMap.sizeInBytes();}
            actualBytes+=scene.nativeEdges.size();require(actualBytes<=LodResidentLimit,"LOD decoded resources exceed 512 MiB limit");result.scenes.append(std::move(scene));
        }
        const double tolerance=diagonal*1e-5;for(int a=0;a<3;++a)require(std::abs(double(result.scenes[0].minimum[a])-result.minimum[a])<=tolerance&&std::abs(double(result.scenes[0].maximum[a])-result.maximum[a])<=tolerance,"Common LOD bounds do not match the displayed LOD0 source");
        require(digest(path)==hashes[manifestName].toString(),"LOD metadata changed while loading");result.metadata=metadata;result.hashes=hashes;result.manifestHash=hashes[manifestName].toString();
    }catch(const std::exception &e){result.descriptors.clear();result.scenes.clear();result.error=QString::fromUtf8(e.what());}
    return result;
}

LodProjection projectedSourceHeight(const QVector3D &minimum,const QVector3D &maximum,const QVector3D &camera,const QQuaternion &rotation,double nearPlane,bool orthographic,double orthoHeight,double fov){
    LodProjection result;const auto right=rotation.rotatedVector({1,0,0}),up=rotation.rotatedVector({0,1,0}),back=rotation.rotatedVector({0,0,1});
    if(!std::isfinite(nearPlane)||nearPlane<=0||!std::isfinite(fov)||fov<=0||fov>=179||(orthographic&&(!std::isfinite(orthoHeight)||orthoHeight<=0)))return result;
    double low=std::numeric_limits<double>::infinity(),high=-low,depthLow=low,depthHigh=high;
    for(int i=0;i<8;++i){double y=0,z=0;for(int a=0;a<3;++a){const double value=(i&(1<<a)?maximum[a]:minimum[a])-double(camera[a]);if(!std::isfinite(value)||minimum[a]>maximum[a])return result;y+=value*up[a];z-=value*back[a];}depthLow=std::min(depthLow,z);depthHigh=std::max(depthHigh,z);const double projected=orthographic?y/orthoHeight:y/(2*std::tan(qDegreesToRadians(fov/2))*std::max(z,nearPlane));low=std::min(low,projected);high=std::max(high,projected);}
    result.valid=std::isfinite(low)&&std::isfinite(high);if(!result.valid)return result;
    if(depthHigh<nearPlane){result.behind=true;result.height=0;}
    else if(depthLow<=nearPlane){result.nearIntersection=true;result.height=1;}
    else result.height=std::max(0.0,high-low);
    return result;
}
int selectLod(double height,const QList<double> &thresholds,double hysteresis,int current){
    if(!std::isfinite(height)||height<0||thresholds.isEmpty()||hysteresis<0||hysteresis>0.25)return std::clamp(current,0,int(thresholds.size()));
    if(current<0||current>thresholds.size()){current=0;while(current<thresholds.size()&&height<thresholds[current])++current;return current;}
    while(current>0&&height>thresholds[current-1]*(1+hysteresis))--current;
    while(current<thresholds.size()&&height<thresholds[current]*(1-hysteresis))++current;
    return current;
}
