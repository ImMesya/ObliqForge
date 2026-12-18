#define NOMINMAX
#include "asset_job.h"
#include "export_job.h"
#include "artifact_integrity.h"
#include <QStorageInfo>
#include <cmath>
#include <limits>
#ifdef Q_OS_WIN
#include <windows.h>
#endif

QStringList assetOperations() {
    return {"analyze_mesh","prepare_mesh","optimize_mesh","remesh_quad","unwrap_uv","bake_textures","export_asset"};
}
bool isAssetOperation(const QString &operation) { return assetOperations().contains(operation); }
QStringList bakeDevicePolicies() {
    return {"cpu_only","gpu_required","gpu_preferred","cuda_required","hip_required"};
}
namespace {
void verifyBakeBackend(const QJsonObject &parameters,const QJsonObject &bake,const QString &log) {
    const auto device=bake["device"].toObject();
    const auto policy=parameters["device_policy"].toString(),effective=device["effective"].toString();
    const bool cpu=effective=="CPU",preferred=policy=="gpu_preferred";
    const bool allowed=cpu?(policy=="cpu_only"||(preferred&&parameters["allow_cpu_fallback"].toBool()))
        :((effective=="CUDA"||effective=="HIP")&&(preferred||policy=="gpu_required"||policy==effective.toLower()+"_required"));
    check(allowed&&device["requested"]==policy&&device["fallback"].toBool()==(cpu&&preferred),
        "BAKE_DEVICE_MISMATCH: reported backend does not satisfy the requested policy");
    if(!cpu) {
        const auto devices=device["devices"].toArray();
        check(!devices.isEmpty()&&device["cpu_devices_enabled"]==false,"BAKE_DEVICE_MISMATCH: GPU isolation");
        for(const auto &entry:devices)
            check(entry.toObject()["type"]==effective,"BAKE_DEVICE_MISMATCH: mixed GPU backends");
    }
    QSet<QString> fresh;
    const auto maps=bake["maps"].toObject();
    for(const QString name:{"mask","color","normal","ao"}) {
        const auto map=maps[name].toObject();
        check(map["device"].toObject()["effective"]==effective&&map["key_data"].toObject()["device"]==effective,
            "BAKE_DEVICE_MISMATCH: "+name);
        if(!map["reused"].toBool())fresh.insert(name);
    }
    if(cpu||fresh.isEmpty())return;
    // Final previews use the CPU. Only consider the native log through the
    // last newly baked map, excluding later preview rendering.
    QFile file(log);
    check(file.open(QIODevice::ReadOnly),"Cannot verify Cycles bake log");
    bool native=false;
    const auto tag="("+effective.toLatin1()+")";
    const QByteArray marker="OBLIQFORGE_BAKE_COMPLETE ";
    while(!fresh.isEmpty()&&!file.atEnd()) {
        const auto line=file.readLine(16384);
        if(line.contains("Path tracing on")) {
            native=line.contains(tag)||(effective=="HIP"&&line.contains("(HIPRT)"));
            check(native&&!line.contains("(CPU)"),"BAKE_DEVICE_MISMATCH: unexpected Cycles device during "+effective+" bake");
        }
        const auto pos=line.indexOf(marker);
        if(pos>=0) {
            const auto record=QJsonDocument::fromJson(line.mid(pos+marker.size())).object();
            const auto name=record["map"].toString();
            const auto hash=maps[name].toObject()["map"].toObject()["sha256"].toString();
            check(native&&fresh.remove(name)&&record["device"]==effective&&!hash.isEmpty()&&record["sha256"]==hash,
                "BAKE_DEVICE_EVIDENCE_MISSING: invalid completion record for "+name+" in "+log);
            if(name=="ao"&&maps[name].toObject().contains("orm")) {
                const auto packed=maps[name].toObject()["orm"].toObject()["sha256"].toString();
                check(!packed.isEmpty()&&record["orm_sha256"]==packed,
                    "BAKE_DEVICE_EVIDENCE_MISSING: missing packed ORM from AO projection");
            }
            native=false;
        }
    }
    check(fresh.isEmpty(),"BAKE_DEVICE_EVIDENCE_MISSING: incomplete native "+effective+" bake in "+log);
}
quint64 availableMemory() {
#ifdef Q_OS_WIN
    MEMORYSTATUSEX memory{};
    memory.dwLength = sizeof(memory);
    check(GlobalMemoryStatusEx(&memory), "Cannot determine available processing memory");
    return memory.ullAvailPhys;
#else
    QFile file(QStringLiteral("/proc/meminfo"));
    check(file.open(QIODevice::ReadOnly), "Cannot read available processing memory");
    while (!file.atEnd()) {
        const auto line = file.readLine();
        if (!line.startsWith("MemAvailable:")) continue;
        const auto fields = line.simplified().split(' ');
        bool okay = false;
        const auto kibibytes = fields.value(1).toULongLong(&okay);
        if (okay && fields.value(2) == "kB" && kibibytes <= std::numeric_limits<quint64>::max() / 1024)
            return kibibytes * 1024;
        break;
    }
    throw std::runtime_error("Cannot determine available processing memory");
#endif
}
void keys(const QJsonObject &o,const QStringList &allowed) {
    for(auto it=o.begin();it!=o.end();++it) check(allowed.contains(it.key()),"Unknown processing parameter: "+it.key());
}
double number(const QJsonObject &o,const QString &key,double fallback,double low,double high,bool integer=false) {
    if(!o.contains(key))return fallback;
    check(o[key].isDouble(),"Expected number: "+key);
    const double v=o[key].toDouble();
    check(std::isfinite(v)&&v>=low&&v<=high&&(!integer||std::floor(v)==v),"Invalid processing range: "+key);
    return v;
}
bool booleanValue(const QJsonObject &o,const QString &key,bool fallback) {
    if(!o.contains(key))return fallback;
    check(o[key].isBool(),"Expected boolean: "+key);return o[key].toBool();
}
QString choice(const QJsonObject &o,const QString &key,const QString &fallback,const QStringList &choices) {
    if(!o.contains(key))return fallback;
    check(o[key].isString()&&choices.contains(o[key].toString()),"Unsupported processing value: "+key);
    return o[key].toString();
}
QJsonObject recipe(const QJsonValue &value) {
    check(value.isObject(),"An explicit cleanup recipe object is required");
    const auto o=value.toObject();keys(o,{"keep_components","remove_components","planes"});
    QJsonObject result;
    for(const QString key:{"keep_components","remove_components"}) if(o.contains(key)) {
        check(o[key].isArray()&&o[key].toArray().size()<=4096,"Component selection must be a bounded ID list");
        QSet<QString> ids;QJsonArray values;
        for(const auto &id:o[key].toArray()) {
            check(id.isString()&&!id.toString().isEmpty()&&id.toString().size()<=128&&!ids.contains(id.toString()),"Invalid or duplicate component ID");
            ids.insert(id.toString());values.append(id);
        }
        result[key]=values;
    }
    const auto planes=o["planes"].toArray();
    check(!o.contains("planes")||o["planes"].isArray(),"planes must be an array");
    check(planes.size()<=12,"At most twelve explicit planes");
    QJsonArray normalized;
    for(const auto &v:planes) {
        check(v.isObject(),"Expected clipping plane object");const auto p=v.toObject();keys(p,{"normal","offset","keep"});
        check(p["normal"].isArray()&&p["normal"].toArray().size()==3&&p.contains("offset"),"Plane requires a normal and offset");
        double length=0;
        for(const auto &axis:p["normal"].toArray()) {
            check(axis.isDouble()&&std::isfinite(axis.toDouble())&&std::abs(axis.toDouble())<=1e6,"Invalid plane normal");
            length+=axis.toDouble()*axis.toDouble();
        }
        check(length>1e-16,"Plane normal must be nonzero");
        normalized.append(QJsonObject{{"normal",p["normal"]},{"offset",number(p,"offset",0,-1e9,1e9)},
            {"keep",choice(p,"keep","positive",{"positive","negative"})}});
    }
    result["planes"]=normalized;return result;
}
int resolution(const QJsonObject &p,bool lodStage) {
    const int r=int(number(p,"resolution",2048,lodStage?256:2048,lodStage?4096:8192,true));
    check((lodStage?QList<int>{256,512,1024,2048,4096}:QList<int>{2048,4096,8192}).contains(r),"Unsupported texture resolution");return r;
}
void freeSpace(const QString &path,const QJsonObject &config) {
    QStorageInfo disk(path);check(disk.isValid()&&disk.isReady(),"Processing storage unavailable");
    check(disk.bytesAvailable()>=qint64(config["minimum_free_bytes"].toDouble(2147483648.0)),"Insufficient free disk reserve");
}
QJsonObject textureEstimate(int resolution) {
    const qint64 pixels=qint64(resolution)*resolution;
    return {{"resolution",resolution},{"four_rgba8_maps_bytes",double(pixels*16)},
        {"planning_image_working_set_bytes",double(pixels*320)},
        {"planning_disk_bytes",double(pixels*48)},
        {"scope","Conservative texture-buffer planning estimate updated after measured 8K memory pressure; source geometry, atlases and driver add memory. Not a measured peak or guarantee."}};
}
QString expectedKind(const QString &operation) {
    const QMap<QString,QString> kinds{{"analyze_mesh","mesh_analysis"},{"prepare_mesh","prepared_mesh"},
        {"optimize_mesh","optimized_mesh"},{"lod_optimize","optimized_mesh"},{"remesh_quad","quad_mesh"},{"unwrap_uv","uv_mesh"},{"bake_textures","baked_mesh"},{"export_asset","asset_export"}};
    return kinds.value(operation);
}
}

QJsonObject normalizeAssetParameters(const QString &op,const QJsonObject &p,bool lodStage) {
    check(isAssetOperation(op),"Unsupported processing operation");
    if(isFbxExport(op,p))return normalizeFbxParameters(p);
    if(op=="analyze_mesh") {
        keys(p,{"recipe"});QJsonObject r;if(p.contains("recipe"))r["recipe"]=recipe(p["recipe"]);return r;
    }
    if(op=="prepare_mesh") {keys(p,{"recipe"});return {{"recipe",recipe(p["recipe"])}};}
    if(op=="optimize_mesh") {
        keys(p,{"triangle_budget"});check(p.contains("triangle_budget"),"triangle_budget required");
        return {{"triangle_budget",number(p,"triangle_budget",10000,1,10000000,true)}};
    }
    if(op=="remesh_quad") {
        keys(p,{"target_faces","seed","preserve_boundary","preserve_sharp","symmetry","shading_policy"});
        check(p.contains("target_faces"),"target_faces required");
        return {{"target_faces",number(p,"target_faces",10000,16,1000000,true)},
            {"seed",number(p,"seed",17,0,2147483647,true)},
            {"preserve_boundary",booleanValue(p,"preserve_boundary",true)},
            {"preserve_sharp",booleanValue(p,"preserve_sharp",false)},
            {"symmetry",booleanValue(p,"symmetry",false)},
            {"shading_policy",choice(p,"shading_policy","smooth",{"smooth","flat"})}};
    }
    if(op=="unwrap_uv") {
        keys(p,{"resolution","padding_px","uv_profile","shading_policy","required_padding_px","bake_dilation_px","packing_guard_px"});
        QStringList profiles{"legacy-smart66-v1","smart89-concave-v2","angle-seams-v2","smart66-concave-v2","smart66-clearance-v1"};
        if(lodStage)profiles.append({"scan-smart32-v1","scan-split-overlap-v1"});
        const auto profile=choice(p,"uv_profile","legacy-smart66-v1",profiles);
        const bool clearance=profile=="smart66-clearance-v1";
        if(!clearance)for(const QString field:{"required_padding_px","bake_dilation_px","packing_guard_px"})
            check(!p.contains(field),"UV_CLEARANCE_PROFILE_REQUIRED: "+field);
        const auto padding=number(p,"padding_px",16,2,128,true);
        const auto required=clearance?number(p,"required_padding_px",padding,2,128,true):padding;
        check(!p.contains("padding_px")||!p.contains("required_padding_px")||padding==required,"UV_PADDING_ALIAS_CONFLICT");
        const auto shading=choice(p,"shading_policy","preserve",{"preserve","smooth"});
        QJsonObject result{{"resolution",resolution(p,lodStage)},{"padding_px",required},{"uv_profile",profile},{"shading_policy",shading}};
        if(clearance) {
            check(shading=="preserve","UV_CLEARANCE_REQUIRES_PRESERVED_NORMALS");
            check(result["resolution"].toInt()<=4096,"UV_CLEARANCE_8K_UNQUALIFIED");
            result["required_padding_px"]=required;
            result["bake_dilation_px"]=number(p,"bake_dilation_px",required,0,required,true);
            result["packing_guard_px"]=number(p,"packing_guard_px",1,0,16,true);
        }
        return result;
    }
    if(op=="bake_textures") {
        keys(p,{"resolution","padding_px","maps","device_policy","allow_cpu_fallback","ray_distance_ratio",
            "cage_extrusion_ratio","ao_distance_ratio","samples","seed"});
        QJsonArray maps=p.contains("maps")?p["maps"].toArray():QJsonArray{"color","normal","ao"};
        check((!p.contains("maps")||p["maps"].isArray())&&!maps.isEmpty()&&maps.size()<=3,"Expected one to three bake map types");
        QSet<QString> unique;QStringList sorted;
        for(const auto &map:maps) {
            check(map.isString()&&QStringList{"color","normal","ao"}.contains(map.toString())&&!unique.contains(map.toString()),"Invalid bake map");
            unique.insert(map.toString());sorted<<map.toString();
        }
        sorted.sort();
        return {{"resolution",resolution(p,lodStage)},{"padding_px",number(p,"padding_px",16,0,128,true)},
            {"maps",QJsonArray::fromStringList(sorted)},{"device_policy",choice(p,"device_policy","gpu_required",bakeDevicePolicies())},
            {"allow_cpu_fallback",booleanValue(p,"allow_cpu_fallback",false)},
            {"ray_distance_ratio",number(p,"ray_distance_ratio",.01,0,.25)},
            {"cage_extrusion_ratio",number(p,"cage_extrusion_ratio",.005,0,.1)},
            {"ao_distance_ratio",number(p,"ao_distance_ratio",.05,.000001,1)},
            {"samples",number(p,"samples",32,1,512,true)},{"seed",number(p,"seed",17,0,2147483647,true)}};
    }
    keys(p,{"format","allow_unknown_scale","scale","roughness","metallic"});
    check(p.contains("allow_unknown_scale")&&booleanValue(p,"allow_unknown_scale",false),"Explicit allow_unknown_scale=true is required for unscaled scans");
    return {{"format",choice(p,"format","both",{"glb","obj","both","blend","all"})},{"allow_unknown_scale",true},
        {"scale",number(p,"scale",1,.000001,1000000)},{"roughness",number(p,"roughness",.8,0,1)},
        {"metallic",number(p,"metallic",0,0,1)}};
}
QJsonObject processingCapabilities() {
    return {{"adapter","blender-assets/1"},{"operations",QJsonArray::fromStringList(assetOperations())},
        {"triangle_presets",QJsonArray{10000,25000,50000,100000,250000,500000}},
        {"quad_face_presets",QJsonArray{10000,25000}},
        {"remesh_backend","Blender QuadriFlow CPU; approximate target_faces, no implicit cleanup or fallback"},
        {"quad_shading_policies",QJsonArray{"smooth","flat"}},
        {"quad_symmetry","false: disabled; true: explicit X axis only"},
        {"export_formats",QJsonArray{"glb","obj","both","blend","all"}},
        {"resolutions",QJsonArray{2048,4096,8192}},{"maps",QJsonArray{"color","normal","ao"}},
        {"device_policies",QJsonArray::fromStringList(bakeDevicePolicies())},
        {"cycles_gpu_order",QJsonArray{"CUDA","HIP"}},
        {"uv_profiles",QJsonArray{"legacy-smart66-v1","smart89-concave-v2","angle-seams-v2","smart66-concave-v2","smart66-clearance-v1"}},
        {"uv_clearance_scope","smart66-clearance-v1: existing native LOD triangles, preserved normals; required padding, bake dilation and packing guard are distinct"},
        {"shading_policies",QJsonArray{"preserve","smooth"}},
        {"gpu_baking_qualification","CUDA/HIP selection depends on the pinned Cycles package. Qualification requires completed maps and a native device log."},
        {"resolution_8192_qualification","separate bounded test required"},
        {"texture_resource_estimates",QJsonArray{textureEstimate(2048),textureEstimate(4096),textureEstimate(8192)}},
        {"coordinate_system","source artifact numeric coordinates; planes use dot(normal,position)>=offset"},
        {"quality_scope","Sampled processing error relative to explicitly prepared source, not absolute reconstruction accuracy"}};
}
void verifyProcessingBinding(const QJsonObject &b) {
    check(b["adapter"]=="blender-assets/1","Unsupported processing adapter");
    check(!b.contains("quad_tangent_policy") || b["quad_tangent_policy"]=="serial-native-mikk-v1",
        "Unsupported quad tangent execution policy");
    const auto blender=b["blender"].toObject();
    check(QDir::isAbsolutePath(blender["path"].toString())&&sha256(blender["path"].toString())==blender["sha256"].toString(),"Pinned Blender changed");
    const auto scripts=b["script_sha256"].toObject();check(scripts.contains("engine.py"),"Processing entry script is not pinned");
    const auto root=b["scripts_root"].toString();
    for(auto it=scripts.begin();it!=scripts.end();++it) {
        const auto path=canonicalAllowed(QDir(root).filePath(it.key()),{root});
        check(sha256(path)==it.value().toString(),"Pinned processing script changed: "+it.key());
    }
}
QJsonObject registeredArtifact(const QString &project,const QString &id) {
    return verifiedArtifactDescriptor(project,id,"processing_source_or_cache");
}

void performAssetJob(const QString &project,const QJsonObject &job,const QJsonObject &config,
    const QString &work,const std::shared_ptr<ProcessTree> &tree,JobOutcome &outcome) {
    const auto op=job["type"].toString(),id=job["job_id"].toString();
    const auto jobDir=project+"/jobs/"+id;
    const auto params=job["params"].toObject();
    const auto parameters=params["parameters"].toObject();
    const auto binding=job["processing_binding"].toObject();
    verifyProcessingBinding(binding);
    const auto source=registeredArtifact(project,params["source_artifact_id"].toString());
    check(source["manifest_sha256"]==params["source_manifest_sha256"],"Source version changed after submission");
    const auto manifest=source["manifest"].toObject();
    const auto kind=manifest["kind"].toString();
    const bool serialQuadTangents=(manifest["native_topology"].isObject()||manifest["lod_metadata"].isObject()||op=="lod_optimize") &&
        QStringList{"bake_textures","export_asset","lod_optimize"}.contains(op) &&
        binding["quad_tangent_policy"]=="serial-native-mikk-v1";
    // Parallel native Mikk accumulation can vary between the bake, reload and
    // FBX export. Keep the exact tangent contract on imported game models too.
    const auto previous=manifest["parameters"].toObject();
    const bool serialGameTangents=(op=="unwrap_uv"&&previous["game_tangent_guard"].toBool())
        ||(op=="bake_textures"&&parameters["game_sparse_transfer"].toBool())
        ||(op=="export_asset"&&previous["game_sparse_transfer"].toBool());
    const bool serialTangents=serialQuadTangents||serialGameTangents;
    const int nativeTaskThreads=serialTangents?1:6;
    const QJsonObject executionPolicy{{"quad_tangent_policy",serialTangents?
        "serial-native-mikk-v1":"legacy-native-task-policy"},{"native_task_threads",nativeTaskThreads}};
    const QMap<QString,QStringList> allowed{
        {"analyze_mesh",{"master","prepared_mesh","optimized_mesh","quad_mesh","uv_mesh","baked_mesh","asset_export"}},
        {"prepare_mesh",{"master","prepared_mesh"}},{"optimize_mesh",{"prepared_mesh"}},{"lod_optimize",{"asset_export"}},{"remesh_quad",{"prepared_mesh"}},
        {"unwrap_uv",{"optimized_mesh","quad_mesh"}},{"bake_textures",{"uv_mesh","baked_mesh"}},
        {"export_asset",{"baked_mesh"}}};
    check(allowed.value(op).contains(kind),"Invalid source kind for "+op+": "+kind);
    if(op=="unwrap_uv"&&parameters["uv_profile"]=="smart66-clearance-v1")
        check(kind=="optimized_mesh"&&!manifest["lod_metadata"].toObject().isEmpty(),"UV_CLEARANCE_LOD_GEOMETRY_REQUIRED");
    auto lineage=manifest["lineage"].toObject();
    if(kind=="master"&&manifest["method"]=="external_mesh")lineage["master_artifact_id"]=source["artifact_id"];
    if(op=="lod_optimize") {
        lineage.remove("quad_artifact_id");lineage.remove("optimized_artifact_id");lineage.remove("uv_artifact_id");
        lineage["lod0_artifact_id"]=source["artifact_id"];
    }
    if(kind=="prepared_mesh")lineage["prepared_artifact_id"]=source["artifact_id"];
    if(kind=="optimized_mesh")lineage["optimized_artifact_id"]=source["artifact_id"];
    if(kind=="quad_mesh")lineage["quad_artifact_id"]=source["artifact_id"];
    if(kind=="uv_mesh")lineage["uv_artifact_id"]=source["artifact_id"];
    QJsonObject input=source;
    if(op=="bake_textures"&&kind=="baked_mesh")input=registeredArtifact(project,lineage["uv_artifact_id"].toString());
    const bool needsHigh=QStringList{"optimize_mesh","lod_optimize","remesh_quad","unwrap_uv","bake_textures","export_asset"}.contains(op);
    QJsonObject resolvedHigh;
    if(needsHigh) {
        check(!lineage["prepared_artifact_id"].toString().isEmpty(),"Missing prepared high-poly ancestry");
        resolvedHigh=registeredArtifact(project,lineage["prepared_artifact_id"].toString());
    }
    const QJsonObject high=resolvedHigh;
    auto attribution=manifest["attribution"].toObject();
    const auto configuredAttribution=config["source_attribution_by_manifest_sha256"].toObject()
        [high["manifest_sha256"].toString()].toObject();
    if(!configuredAttribution.isEmpty())attribution=configuredAttribution;
    QJsonObject identity{{"adapter",binding["adapter"]},{"operation",op},{"parameters",parameters},
        {"source_artifact_id",source["artifact_id"]},{"source_manifest_sha256",source["manifest_sha256"]},
        {"high_manifest_sha256",high["manifest_sha256"]},{"scripts",binding["script_sha256"]},
        {"blender_sha256",binding["blender"].toObject()["sha256"]},{"source_attribution",attribution}};
    if(serialTangents)identity["execution_policy"]=executionPolicy;
    if(op=="export_asset")identity["publication_policy"]=publicationPolicy;
    const auto computationKey=jsonHash(identity);
    durableWriteJson(jobDir+"/processing-provenance.json",identity);
    Database database(project+"/obliqforge.sqlite");
    QJsonObject report{{"schema_version",1},{"operation",op},{"state","running"},{"started_utc",nowUtc()},
        {"parameters",parameters},{"computation_key",computationKey},{"source_artifact_id",source["artifact_id"]},
        {"source_manifest_sha256",source["manifest_sha256"]},{"binding",binding},{"stages",QJsonArray{}}};
    report["execution_policy"]=executionPolicy;
    auto save=[&]{
        if(report["state"]=="running")writeJson(jobDir+"/processing-report.json",report);
        else durableWriteJson(jobDir+"/processing-report.json",report);
    };
    if(op=="remesh_quad") {
        const auto memory=availableMemory();
        const quint64 required=quint64(6)*1024*1024*1024;
        report["resource_preflight"]=QJsonObject{{"available_ram_bytes",double(memory)},
            {"required_ram_with_reserve_bytes",double(required)},
            {"scope","Conservative 4 GiB solver planning floor plus 2 GiB reserve; not measured peak or guarantee"}};
        if(memory<required) {
            report["state"]="failed";report["error_code"]="RESOURCE_MEMORY";
            report["error"]="Insufficient available RAM for QuadriFlow planning floor and reserve; target unchanged";
            report["finished_utc"]=nowUtc();save();
            throw PipelineFailure("RESOURCE_MEMORY",report["error"].toString());
        }
    }
    if(op=="bake_textures") {
        const auto estimate=textureEstimate(parameters["resolution"].toInt());
        report["resource_estimate"]=estimate;
        const auto memory=availableMemory();
        const auto memoryRequired=quint64(estimate["planning_image_working_set_bytes"].toDouble())+quint64(2)*1024*1024*1024;
        report["resource_preflight"]=QJsonObject{{"available_ram_bytes",double(memory)},
            {"required_ram_with_reserve_bytes",double(memoryRequired)}};
        if(memory<memoryRequired) {
            const auto error=QString("Insufficient available RAM for requested %1 atlas planning estimate and 2 GiB reserve; resolution was not reduced").arg(parameters["resolution"].toInt());
            report["state"]="failed";report["error_code"]="RESOURCE_MEMORY";report["error"]=error;report["finished_utc"]=nowUtc();save();
            throw PipelineFailure("RESOURCE_MEMORY",error);
        }
        QStorageInfo disk(work);
        const auto reserve=qint64(config["minimum_free_bytes"].toDouble(2147483648.0));
        check(disk.isValid()&&disk.bytesAvailable()>=reserve+qint64(estimate["planning_disk_bytes"].toDouble()),
            "Insufficient free storage for requested atlas planning reserve");
    }
    save();
    // Prefer exact hits. Only consider partial map reuse on the relevant UV
    // version. Historical receipts may lack that index, so keep their fallback.
    auto candidates=query(database.db,"SELECT id,data FROM artifacts WHERE state='ready' AND ("
        "json_extract(data,'$.computation_key')=? OR (? AND json_extract(data,'$.kind')='baked_mesh' "
        "AND (json_extract(data,'$.uv_artifact_id') IS NULL OR json_extract(data,'$.uv_artifact_id')=?))) "
        "ORDER BY (json_extract(data,'$.computation_key')=?) DESC,rowid DESC",
        {computationKey,op=="bake_textures",lineage["uv_artifact_id"].toString(),computationKey});
    QList<QPair<QString,QJsonObject>> candidateRows;
    while(candidates.next())candidateRows.append({candidates.value(0).toString(),objectText(candidates.value(1).toString())});
    candidates.finish();
    QString reuseDirectory;
    for(const auto &candidateRow:candidateRows) {
        const auto entry=candidateRow.second;
        if(entry["computation_key"]!=computationKey&&!reuseDirectory.isEmpty())break;
        QJsonObject candidate;
        try {candidate=registeredArtifact(project,candidateRow.first);}
        catch(const std::exception &e) {
            event(database.db,"processing.cache_rejected",id,{{"artifact_id",candidateRow.first},{"reason",QString::fromUtf8(e.what())}});
            continue;
        }
            if(entry["computation_key"]==computationKey) {
                const auto artifactId=candidate["artifact_id"].toString();
                query(database.db,"BEGIN IMMEDIATE");
                try {
                    check(!tree->cancelled(),"Job cancelled");
                    auto updated=getJob(database.db,id);check(updated["state"]!="cancel_requested","Job cancelled");
                    outcome.result={{"artifact_id",artifactId},{"cache_hit",true},{"quality_status",candidate["manifest"].toObject()["quality_status"]}};
                    const auto cachedQuality=candidate["manifest"].toObject()["quality"];
                    if(cachedQuality.isObject())outcome.result["quality"]=cachedQuality;
                    updated["state"]="succeeded";updated["artifact_id"]=artifactId;updated["result"]=outcome.result;updated["updated_utc"]=nowUtc();
                    storeJob(database.db,updated);
                    event(database.db,"processing.cache_reused",id,{{"artifact_id",artifactId},{"key",computationKey}});
                    event(database.db,"job.succeeded",id,outcome.result);
                    check(database.db.commit(),"Cannot commit processing cache result");
                }catch(...){database.db.rollback();throw;}
                report["state"]="completed";report["cache_hit"]=true;report["artifact_id"]=artifactId;
                report["finished_utc"]=nowUtc();save();return;
            }
            if(reuseDirectory.isEmpty()&&candidate["manifest"].toObject()["lineage"].toObject()["uv_artifact_id"]==lineage["uv_artifact_id"])
                reuseDirectory=candidate["directory"].toString();
    }
    // A retry may reuse independently hash-verified completed map checkpoints; never a texel-in-flight.
    if(op=="bake_textures"&&!job["resume_from"].toString().isEmpty()) {
        const auto prior=job["resume_from"].toString();
        const auto priorProv=project+"/jobs/"+prior+"/processing-provenance.json";
        if(QFileInfo::exists(priorProv)&&jsonHash(readJson(priorProv))==computationKey) {
            const auto previous=readJson(project+"/jobs/"+prior+"/workspace.json")["path"].toString()+"/output";
            if(QFileInfo::exists(previous))reuseDirectory=canonicalAllowed(previous,{config["staging_root"].toString()});
        }
    }
    const auto scripts=jobDir+"/processing-scripts";
    report["scripts_snapshot_io"]=copyTree(binding["scripts_root"].toString(),scripts,binding["script_sha256"].toObject());save();
    const auto output=work+"/output";check(QDir().mkpath(output),"Cannot create processing output");
    QJsonObject request{{"operation",op},{"source_directory",input["directory"]},{"high_directory",high["directory"]},
        {"output_directory",output},{"params",parameters},{"source_artifact_id",input["artifact_id"]},
        {"source_manifest_sha256",input["manifest_sha256"]},{"prepared_artifact_id",lineage["prepared_artifact_id"]},
        {"high_artifact_id",high["artifact_id"]},{"high_manifest_sha256",high["manifest_sha256"]},
        {"source_attribution",attribution}};
    if(!reuseDirectory.isEmpty())request["reuse_directory"]=reuseDirectory;
    const auto tool=binding["blender"].toObject();
    auto execute=[&](const QString &stage,QJsonObject engineRequest,const QString &script=QStringLiteral("engine.py")) {
        freeSpace(work,config);check(!tree->cancelled(),"Job cancelled");
        const auto requestPath=work+"/"+stage+"-request.json",log=work+"/"+stage+".log";
        engineRequest["native_task_threads"]=nativeTaskThreads;
        engineRequest["execution_policy"]=executionPolicy;
        durableWriteJson(requestPath,engineRequest);
        QStringList args{"--background","--factory-startup","--disable-autoexec","--offline-mode","--debug-cycles","--threads",QString::number(nativeTaskThreads),
            "--python-exit-code","1","--python",scripts+"/"+script,"--","--request",requestPath};
        QJsonObject record{{"stage",stage},{"state","running"},{"tool","blender"},{"executable",tool["path"]},
            {"sha256",tool["sha256"]},{"args",QJsonArray::fromStringList(args)},{"cwd",work},{"log",log},{"started_utc",nowUtc()}};
        auto stages=report["stages"].toArray();stages.append(record);report["stages"]=stages;save();
        event(database.db,"stage.running",id,{{"phase","processing"},{"stage",stage}});
        QElapsedTimer timer;timer.start();
        auto env=QProcessEnvironment::systemEnvironment();env.insert("OPENBLAS_NUM_THREADS","1");env.insert("PYTHONNOUSERSITE","1");
        const auto timeout=stage=="remesh_quad"?qBound(30000,config["processing_remesh_timeout_ms"].toInt(1800000),3600000):14400000;
        record["timeout_ms"]=timeout;
        const auto result=tree->execute(tool["path"].toString(),args,work,env,log,timeout);
        record["exit_code"]=result.exitCode;record["process_identity"]=result.identity;record["elapsed_ms"]=timer.elapsed();
        record["cancelled"]=result.cancelled;record["timed_out"]=result.timedOut;record["finished_utc"]=nowUtc();
        record["state"]=(result.normalExit&&result.exitCode==0&&!result.cancelled&&!result.timedOut)?"completed":"failed";
        stages=report["stages"].toArray();stages.replace(stages.size()-1,record);report["stages"]=stages;save();
        event(database.db,"stage."+record["state"].toString(),id,{{"phase","processing"},{"stage",stage},{"record",record}});
        if(record["state"]!="completed") {
            const auto failurePath=engineRequest["output_directory"].toString()+"/result.json";
            QString code="PROCESSING_FAILED",error="Blender processing failed; see "+log;
            if(QFileInfo::exists(failurePath)) {
                const auto failure=readJson(failurePath);report["engine_failure"]=failure;save();
                if(failure["error_code"].isString())code=failure["error_code"].toString();
                if(failure["error"].isString())error=failure["error"].toString();
            }
            throw PipelineFailure(code,error);
        }
    };
    try {
        // Reject unavailable mandatory devices before uncached mesh processing.
        // The probe never qualifies a bake or affects geometry cache keys.
        const auto parentId=job["parent_job_id"].toString();
        if(op=="prepare_mesh"&&!parentId.isEmpty()&&binding["script_sha256"].toObject().contains("cycles_devices.py")) {
            const auto parent=getJob(database.db,parentId);
            const auto policy=parent["params"].toObject()["bake_device"].toString();
            if(parent["type"]=="optimize_game_asset"&&policy.endsWith("_required")) {
                const auto probe=work+"/device-probe";
                execute("probe",{{"operation","probe"},{"output_directory",probe},{"params",QJsonObject{{"device_policy",policy}}}});
                const auto result=readJson(probe+"/result.json");
                check(result["state"]=="completed"&&result["kind"]=="capability_probe","Invalid Cycles probe result");
                report["device_probe"]=result["device"];
                save();
            }
        }
        execute(op,request);
        auto result=readJson(output+"/result.json");
        check(result["state"]=="completed"&&result["kind"]==expectedKind(op),"Invalid processing result contract");
        if(op=="bake_textures"&&binding["script_sha256"].toObject().contains("cycles_devices.py"))
            verifyBakeBackend(parameters,result["bake"].toObject(),work+"/bake_textures.log");
        if(op=="unwrap_uv"&&lineage.contains("master_artifact_id")&&binding["script_sha256"].toObject().contains("game_uv_check.py")) {
            const auto tangentOutput=work+"/uv-tangents";
            execute("validate_game_uv",{{"source_directory",output},{"output_directory",tangentOutput}},"game_uv_check.py");
            const auto tangents=readJson(tangentOutput+"/result.json");
            check(tangents["status"]=="passed","UV tangent validation did not pass");
            auto uv=result["uv"].toObject();
            uv["tangent_validation"]=tangents;
            result["uv"]=uv;
            writeJson(output+"/result.json",result);
        }
        if(op=="export_asset") {
            const auto verifyOutput=work+"/roundtrip";QDir().mkpath(verifyOutput);
            execute("validate_export",{{"operation","validate_export"},{"source_directory",output},
                {"high_directory",high["directory"]},{"high_artifact_id",high["artifact_id"]},{"high_manifest_sha256",high["manifest_sha256"]},
                {"output_directory",verifyOutput},{"params",parameters}});
            const auto verification=readJson(verifyOutput+"/result.json");
            check(verification["state"]=="completed"&&verification["validation"].toObject()["status"]=="passed","Export roundtrip did not pass");
            if(!verification["files"].toObject().isEmpty())copyTree(verifyOutput,output+"/roundtrip",verification["files"].toObject());
            writeJson(output+"/roundtrip-validation.json",verification);
            result["roundtrip_validation"]=verification;
            if(result["quality"].isObject()) {
                auto quality=result["quality"].toObject();
                quality["export_structure"]=QJsonObject{{"status","passed"},
                    {"scope","Separate-process reimport, portable file inventory, attributes and surface checks"},
                    {"bounds_error_diagonal",verification["validation"].toObject()["bounds_error_diagonal"]}};
                result["quality"]=quality;
            }
            if(verification["validation"].toObject()["representations"].isObject()) {
                auto representations=result["representations"].toObject();
                const auto measured=verification["validation"].toObject()["representations"].toObject();
                for(auto it=measured.begin();it!=measured.end();++it)
                    representations["roundtrip_"+it.key()]=it.value();
                result["representations"]=representations;
            }
            auto display=verification["validation"].toObject()["display"].toObject();
            check(!display["obj"].toString().isEmpty(),"Export validator did not provide reimported viewer geometry");
            for(const auto &key:{"obj","tangents"})
                if(!display[key].toString().isEmpty())display[key]="roundtrip/"+display[key].toString();
            auto nativeWire=display.value("native_wire").toObject();
            if(!nativeWire["path"].toString().isEmpty()) {
                nativeWire["path"]="roundtrip/"+nativeWire["path"].toString();
                display["native_wire"]=nativeWire;
            }
            auto material=display["material"].toObject();
            for(const auto &key:{"color","normal","ao","orm"})
                if(!material.value(key).toString().isEmpty())material[key]="roundtrip/"+material[key].toString();
            display["material"]=material;result["display"]=display;
            result["viewer_source"]="separate-process reimport of exported asset";
            // Persist the verified representation and quality for subsequent readers.
            writeJson(output+"/result.json",result);
        }
        check(result["validation"].toObject()["status"]=="passed","Processing result did not pass structural validation");
        check(!tree->cancelled()&&tree->empty(),"Publication requires stopped owned processes");
        registeredArtifact(project,params["source_artifact_id"].toString());
        if(needsHigh)registeredArtifact(project,high["artifact_id"].toString());
        const auto artifactId=uuid(),kindOut=expectedKind(op);
        if(kindOut=="prepared_mesh")lineage["prepared_artifact_id"]=artifactId;
        if(kindOut=="optimized_mesh")lineage["optimized_artifact_id"]=artifactId;
        if(kindOut=="quad_mesh")lineage["quad_artifact_id"]=artifactId;
        if(kindOut=="uv_mesh")lineage["uv_artifact_id"]=artifactId;
        const auto files=treeHashes(output);
        QJsonObject publicationManifest{{"schema_version",1},{"kind",kindOut},{"artifact_id",artifactId},{"job_id",id},
            {"created_utc",nowUtc()},{"units","unknown"},{"physical_scale_known",false},
            {"coordinate_system","source artifact coordinates; separate explicit export transform"},
            {"source_artifact_id",source["artifact_id"]},{"source_manifest_sha256",source["manifest_sha256"]},
            {"prepared_artifact_id",lineage["prepared_artifact_id"]},{"lineage",lineage},{"parameters",parameters},
            {"processing",result},{"display",result["display"]},{"material",result["display"].toObject()["material"]},
            {"attribution",attribution},
            {"validation",result["validation"]},{"quality_status",result["quality_status"]},{"warnings",result["warnings"]},
            {"files",files},{"computation_key",computationKey},{"tool_binding",binding},{"provenance",identity}};
        for(const QString key:{"quality","representations","native_topology","remesh","triangulation","lod_metadata"})
            if(result[key].isObject())publicationManifest[key]=result[key];
        const auto pending=project+"/artifacts/.pending-"+artifactId,final=project+"/artifacts/"+artifactId;
        freeSpace(project,config);
        const auto copyReceipt=copyTree(output,pending,files,[&](qsizetype done,qsizetype total,const QString &){
            if(done==1&&total>1)publicationFaultPoint(config,project,id,"before_payload_complete");
        });
        report["publication_io"]=QJsonObject{{"payload",copyReceipt}};save();
        publicationFaultPoint(config,project,id,"after_payload_before_manifest");
        auto io=report["publication_io"].toObject();
        io["manifest"]=durableWriteJson(pending+"/manifest.json",publicationManifest);
        verifyTree(pending,files);report["publication_io"]=io;save();
        publicationFaultPoint(config,project,id,"after_manifest_before_publish");
        const auto manifestHash=sha256(pending+"/manifest.json");
        QJsonObject publication{{"artifact_id",artifactId},{"job_id",id},{"pending",pending},{"directory",final},
            {"manifest_sha256",manifestHash},{"inventory",QJsonObject{{"files",files},{"file_sizes",copyReceipt["file_sizes"]}}},{"kind",kindOut},{"created_utc",nowUtc()},
            {"quality_status",result["quality_status"]},{"actual_triangles",result["statistics"].toObject()["triangles"]},
            {"source_artifact_id",source["artifact_id"]},{"computation_key",computationKey}};
        if(kindOut=="baked_mesh")publication["uv_artifact_id"]=lineage["uv_artifact_id"];
        if(result["quality"].isObject())publication["quality"]=result["quality"];
        query(database.db,"INSERT INTO artifacts VALUES(?,?,?)",{artifactId,"publishing",jsonText(publication)});
        check(!tree->cancelled(),"Job cancelled");
        io["rename"]=renameDirectorySameVolume(pending,final);
        report["publication_io"]=io;save();
        publicationFaultPoint(config,project,id,"after_publish_before_ready");
        query(database.db,"BEGIN IMMEDIATE");
        try {
            auto updated=getJob(database.db,id);check(!tree->cancelled()&&updated["state"]!="cancel_requested","Job cancelled");
            query(database.db,"UPDATE artifacts SET state='ready' WHERE id=?",{artifactId});
            outcome.result={{"artifact_id",artifactId},{"kind",kindOut},{"quality_status",result["quality_status"]},{"cache_hit",false}};
            if(result["quality"].isObject())outcome.result["quality"]=result["quality"];
            updated["state"]="succeeded";updated["artifact_id"]=artifactId;updated["result"]=outcome.result;updated["updated_utc"]=nowUtc();
            storeJob(database.db,updated);event(database.db,"artifact.created",id,publication);
            event(database.db,"job.succeeded",id,outcome.result);check(database.db.commit(),"Cannot commit processing publication");
        }catch(...){
            database.db.rollback();
            if(tree->cancelled())query(database.db,"UPDATE artifacts SET state='abandoned' WHERE id=?",{artifactId});
            throw;
        }
        publicationFaultPoint(config,project,id,"after_ready_before_response");
        report["state"]="completed";report["artifact_id"]=artifactId;report["result"]=result;
    }catch(const std::exception &e){report["state"]=tree->cancelled()?"cancelled":"failed";report["error"]=QString::fromUtf8(e.what());report["finished_utc"]=nowUtc();save();throw;}
    report["finished_utc"]=nowUtc();save();
}


