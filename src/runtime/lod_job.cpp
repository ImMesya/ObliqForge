#include "lod_job.h"
#include "asset_job.h"
#include "artifact_integrity.h"
#include <QImageReader>
#include <QRegularExpression>
#include <cmath>

namespace {
void keys(const QJsonObject &o,const QStringList &allowed) {
    for(auto i=o.begin();i!=o.end();++i)check(allowed.contains(i.key()),"Unknown LOD parameter: "+i.key());
}
QJsonObject object(const QJsonObject &o,const QString &name) {
    check(!o.contains(name)||o[name].isObject(),"Expected LOD object: "+name);return o[name].toObject();
}
QJsonObject artifactReference(const QJsonObject &value) {
    keys(value,{"artifact_id","manifest_sha256"});
    check(value["artifact_id"].isString()&&!QUuid(value["artifact_id"].toString()).isNull(),"LOD_REFERENCE_ID_REQUIRED");
    check(value["manifest_sha256"].isString()&&QRegularExpression("^[0-9a-f]{64}$").match(value["manifest_sha256"].toString()).hasMatch(),"LOD_REFERENCE_SHA_REQUIRED");
    return value;
}
double numeric(const QJsonObject &o,const QString &name,double fallback,double lo,double hi,bool integer=false) {
    if(!o.contains(name))return fallback;
    check(o[name].isDouble(),"Expected LOD number: "+name);const double n=o[name].toDouble();
    check(std::isfinite(n)&&n>=lo&&n<=hi&&(!integer||n==std::floor(n)),"Invalid LOD range: "+name);return n;
}
QJsonValue portable(const QJsonValue &v) {
    if(v.isObject()) {QJsonObject r;const auto o=v.toObject();
        for(auto i=o.begin();i!=o.end();++i)r[i.key()]=portable(i.value());return r;}
    if(v.isArray()){QJsonArray a;for(const auto &x:v.toArray())a.append(portable(x));return a;}
    if(v.isString()&&(QDir::isAbsolutePath(v.toString())||v.toString().contains(".local/")||v.toString().contains(".local\\")))return "local path omitted";
    return v;
}
QJsonObject statistics(const QJsonObject &manifest) {return manifest["processing"].toObject()["statistics"].toObject();}
void copyPublic(const QString &sourceRoot,const QString &relative,const QString &target) {
    const auto source=canonicalAllowed(sourceRoot+"/"+relative,{sourceRoot});
    check(QDir().mkpath(QFileInfo(target).absolutePath()),"Cannot create LOD member directory");
    check(!QFileInfo::exists(target)&&QFile::copy(source,target),"Cannot copy new LOD member: "+relative);
    check(sha256(source)==sha256(target),"LOD member copy changed");
}
QJsonObject levelRecord(const QString &bundle,int index,const QJsonObject &descriptor,const QJsonValue &requested,
    int resolution,const QJsonObject &sourceQuality) {
    const auto manifest=descriptor["manifest"].toObject(),stats=statistics(manifest);
    const auto sourceRoot=descriptor["directory"].toString(),prefix=QString("LOD%1").arg(index),folder=bundle+"/"+prefix;
    check(QDir().mkpath(folder),"Cannot create portable LOD folder");
    for(const QString name:{"asset.glb","model.obj","model.mtl","source_material_000.png","color.png","normal.png","ao.png"})
        copyPublic(sourceRoot,name,folder+"/"+name);
    auto display=manifest["display"].toObject();
    copyPublic(sourceRoot,display["obj"].toString(),folder+"/viewer.obj");display["obj"]="viewer.obj";
    if(!display["tangents"].toString().isEmpty()) {
        copyPublic(sourceRoot,display["tangents"].toString(),folder+"/viewer-tangents.bin");display["tangents"]="viewer-tangents.bin";
    }
    auto wire=display.value("native_wire").toObject();
    const auto wirePath=wire.value("path").toString();
    const bool hasNativeWire=!wirePath.isEmpty();
    if(hasNativeWire) {copyPublic(sourceRoot,wirePath,folder+"/native-edges.bin");wire["path"]="native-edges.bin";display["native_wire"]=wire;}
    else display.remove("native_wire");
    auto material=display["material"].toObject();for(const QString name:{"color","normal","ao"})material[name]=name+".png";
    if(material.contains("orm")) {
        copyPublic(sourceRoot,material["orm"].toString(),folder+"/orm.png");
        material["orm"]="orm.png";
    }
    display["material"]=material;
    QJsonObject validation{{"status","passed"},{"scope","Generated portable descriptor of a verified separately reimported export; not an original publication receipt"}};
    const auto originalValidation=manifest["validation"].toObject();
    if(originalValidation["preview_orientation"].isObject())validation["preview_orientation"]=portable(originalValidation["preview_orientation"]);
    QJsonArray directions;
    for(const auto &v:originalValidation["previews"].toArray())if(v.toObject()["view_direction"].isArray())directions.append(QJsonObject{{"view_direction",v.toObject()["view_direction"]}});
    validation["previews"]=directions;
    QJsonObject viewer{{"schema_version",1},{"artifact_id",descriptor["artifact_id"]},{"kind","asset_export"},
        {"portable_view",true},{"files",treeHashes(folder)},{"display",display},{"validation",validation},
        {"quality_status",manifest["quality_status"]},{"quality",portable(manifest["quality"])} };
    if(manifest["native_topology"].isObject())viewer["native_topology"]=portable(manifest["native_topology"]);
    durableWriteJson(folder+"/viewer-manifest.json",viewer);
    QJsonArray files;const auto inventory=treeHashes(folder);
    for(auto i=inventory.begin();i!=inventory.end();++i)files.append(QJsonObject{{"path",prefix+"/"+i.key()},{"sha256",i.value()},{"bytes",QFileInfo(folder+"/"+i.key()).size()}});
    for(const QString name:{"obj","tangents"})if(display[name].isString())display[name]=prefix+"/"+display[name].toString();
    if(hasNativeWire){wire["path"]=prefix+"/native-edges.bin";display["native_wire"]=wire;}
    for(const QString name:{"color","normal","ao","orm"})if(material.contains(name))material[name]=prefix+"/"+material[name].toString();display["material"]=material;
    const auto direct=manifest["representations"].toObject()["direct_glb"].toObject();
    const auto renderVertices=direct["render_vertices"].toInt(direct["vertices"].toInt(stats["vertices"].toInt()));
    return {{"index",index},{"requested_triangles",requested},{"actual_triangles",stats["triangles"]},
        {"geometry_vertices",stats["vertices"]},{"render_vertices",renderVertices},{"texture_resolution",resolution},
        {"quality_status",manifest["quality_status"]},{"quality",portable(manifest["quality"])},{"source_quality",portable(sourceQuality)},
        {"uv_profile",manifest["processing"].toObject()["uv"].toObject()["profile"]},
        {"uv",portable(QJsonObject{{"profile",manifest["processing"].toObject()["uv"].toObject()["profile"]},
            {"clearance",manifest["processing"].toObject()["uv"].toObject()["clearance"]},
            {"serialization",manifest["processing"].toObject()["uv"].toObject()["serialization"]}})},
        {"geometry_analysis",portable(QJsonObject{
            {"statistics",stats},{"optimization",manifest["processing"].toObject()["optimization"]},
            {"lod_metadata",manifest["lod_metadata"]}})},
        {"artifact_id",descriptor["artifact_id"]},{"source_manifest_sha256",descriptor["manifest_sha256"]},
        {"paths",QJsonObject{{"glb",prefix+"/asset.glb"},{"obj",prefix+"/model.obj"}}},{"display",display},
        {"viewer_manifest",prefix+"/viewer-manifest.json"},{"viewer_manifest_sha256",sha256(folder+"/viewer-manifest.json")},{"files",files}};
}
}

QJsonObject normalizeLodParameters(const QJsonObject &p,int sourceTriangles) {
    keys(p,{"strategy","levels","shading_policy","hard_boundary_policy","uv","bake","export","switching"});
    check(!p.contains("strategy")||p["strategy"]=="independent_rebake","Unsupported LOD strategy");
    check(!p.contains("shading_policy")||p["shading_policy"]=="smooth","LOD requires explicit smooth output shading");
    check(!p.contains("hard_boundary_policy")||p["hard_boundary_policy"]=="preserve_marked","Unsupported LOD hard boundary policy");
    check(p["levels"].isArray()&&p["levels"].toArray().size()>=1&&p["levels"].toArray().size()<=3,"LOD requires1..3 new levels");
    QJsonArray levels;int previous=sourceTriangles,index=1;
    for(const auto &v:p["levels"].toArray()) {
        check(v.isObject(),"Expected LOD level object");const auto x=v.toObject();keys(x,{"index","target_triangles","texture_resolution","uv","reuse_export","source_geometry"});
        check(x.contains("index")&&x.contains("target_triangles")&&x.contains("texture_resolution"),"Missing LOD level parameter");
        check(numeric(x,"index",0,1,3,true)==index,"LOD indices must be unique ordered contiguous1..3");
        const int count=int(numeric(x,"target_triangles",0,1,10000000,true)),r=int(numeric(x,"texture_resolution",0,256,4096,true));
        check(count<previous,"LOD budgets must strictly decrease from LOD0");check(QList<int>{256,512,1024,2048,4096}.contains(r),"Unsupported LOD texture resolution");
        QJsonObject level{{"index",index++},{"target_triangles",count},{"texture_resolution",r}};
        check(!(x.contains("reuse_export")&&x.contains("source_geometry")),"LOD_REFERENCE_MODES_EXCLUSIVE");
        check(!x.contains("reuse_export")||!x.contains("uv"),"LOD_REUSED_EXPORT_UV_IMMUTABLE");
        for(const QString field:{"reuse_export","source_geometry"})if(x.contains(field)) {
            check(x[field].isObject(),"LOD_REFERENCE_OBJECT_REQUIRED");level[field]=artifactReference(x[field].toObject());
        }
        if(x.contains("uv")){check(x["uv"].isObject(),"Expected per-level UV object");level["uv"]=x["uv"];}
        levels.append(level);previous=count;
    }
    auto uv=object(p,"uv");keys(uv,{"uv_profile","padding_px","required_padding_px","bake_dilation_px","packing_guard_px"});uv["resolution"]=256;uv["shading_policy"]="preserve";
    if(!uv.contains("uv_profile"))uv["uv_profile"]="smart89-concave-v2";if(!uv.contains("padding_px")&&!uv.contains("required_padding_px"))uv["padding_px"]=8;
    uv=normalizeAssetParameters("unwrap_uv",uv,true);uv.remove("resolution");uv.remove("shading_policy");
    for(int i=0;i<levels.size();++i) {
        auto level=levels[i].toObject();if(!level.contains("uv"))continue;
        const auto overrides=level["uv"].toObject();keys(overrides,{"uv_profile","padding_px","required_padding_px","bake_dilation_px","packing_guard_px"});auto individual=uv;
        if(overrides.contains("required_padding_px")&&!overrides.contains("padding_px"))individual.remove("padding_px");
        if(overrides.contains("padding_px")&&!overrides.contains("required_padding_px"))individual.remove("required_padding_px");
        if(overrides.contains("uv_profile")&&overrides["uv_profile"]!="smart66-clearance-v1")
            for(const QString field:{"required_padding_px","bake_dilation_px","packing_guard_px"})individual.remove(field);
        for(auto it=overrides.begin();it!=overrides.end();++it)individual[it.key()]=it.value();
        individual["resolution"]=level["texture_resolution"];individual["shading_policy"]="preserve";
        individual=normalizeAssetParameters("unwrap_uv",individual,true);individual.remove("resolution");individual.remove("shading_policy");
        if(individual==uv)level.remove("uv");else level["uv"]=individual;
        levels.replace(i,level);
    }
    auto bake=object(p,"bake");keys(bake,{"device_policy","allow_cpu_fallback","ray_distance_ratio","cage_extrusion_ratio","ao_distance_ratio","samples","seed"});
    bake["resolution"]=256;bake["padding_px"]=uv["padding_px"];bake["maps"]=QJsonArray{"color","normal","ao"};
    bake=normalizeAssetParameters("bake_textures",bake,true);bake.remove("resolution");bake.remove("padding_px");bake.remove("maps");
    auto ex=object(p,"export");if(ex.isEmpty())ex={{"allow_unknown_scale",true},{"format","both"}};
    ex=normalizeAssetParameters("export_asset",ex);check(ex["format"]=="both"||ex["format"]=="glb","LOD portable set requires GLB; format is both or glb");
    check(ex["scale"].toDouble()==1,"LOD_SOURCE_TRANSFORM_UNSUPPORTED: only preserved unit export transform is qualified");
    auto sw=object(p,"switching");keys(sw,{"thresholds","hysteresis"});
    const auto thresholds=sw.contains("thresholds")?sw["thresholds"].toArray():QJsonArray{.5,.25,.1};
    check((!sw.contains("thresholds")||sw["thresholds"].isArray())&&thresholds.size()==3,"Three switching thresholds required");
    double prior=1.01;for(const auto &x:thresholds){check(x.isDouble()&&x.toDouble()>0&&x.toDouble()<=1&&x.toDouble()<prior,"Switching thresholds must decrease in(0,1]");prior=x.toDouble();}
    sw={{"metric","source_bbox_projected_height"},{"thresholds",thresholds},{"hysteresis",numeric(sw,"hysteresis",.05,0,.2)}};
    return {{"strategy","independent_rebake"},{"levels",levels},{"shading_policy","smooth"},{"hard_boundary_policy","preserve_marked"},
        {"uv",uv},{"bake",bake},{"export",ex},{"switching",sw}};
}
void validateLodReferences(const QString &project,const QJsonObject &parameters,const QJsonObject &source,const QJsonObject &high) {
    for(const auto &v:parameters["levels"].toArray()) {
        const auto level=v.toObject();const QString mode=level.contains("reuse_export")?"reuse_export":level.contains("source_geometry")?"source_geometry":"";
        if(mode.isEmpty())continue;
        const auto ref=artifactReference(level[mode].toObject()),item=registeredArtifact(project,ref["artifact_id"].toString());
        check(item["manifest_sha256"]==ref["manifest_sha256"],"LOD_REFERENCE_MANIFEST_CHANGED");
        const auto m=item["manifest"].toObject(),meta=m["lod_metadata"].toObject(),processing=m["processing"].toObject();
        check(m["kind"]==(mode=="reuse_export"?"asset_export":"optimized_mesh"),"LOD_REFERENCE_KIND_MISMATCH");
        check(meta["algorithm"]=="independent-native-surface-decimate/1"&&meta["strategy"]=="independent_rebake","LOD_REFERENCE_CONTRACT_UNSUPPORTED");
        check(meta["lod0_artifact_id"]==source["artifact_id"]&&meta["lod0_manifest_sha256"]==source["manifest_sha256"],"LOD_REFERENCE_SOURCE_MISMATCH");
        check(meta["prepared_artifact_id"]==high["artifact_id"]&&meta["prepared_manifest_sha256"]==high["manifest_sha256"],"LOD_REFERENCE_HIGH_MISMATCH");
        check(m["lineage"].toObject()["prepared_artifact_id"]==high["artifact_id"],"LOD_REFERENCE_HIGH_LINEAGE_MISMATCH");
        check(meta["export_transform"].toObject()["scale"].toDouble()==1,"LOD_REFERENCE_FRAME_MISMATCH");
        const auto optimization=processing["optimization"].toObject();
        check(optimization["shading"].toObject()["shading"]==parameters["shading_policy"]&&
            optimization["hard_boundary_policy"].toObject()["name"]==parameters["hard_boundary_policy"],"LOD_REFERENCE_SHADING_MISMATCH");
        const auto target=level["target_triangles"].toDouble(),actual=statistics(m)["triangles"].toDouble();
        check(actual>0&&std::abs(actual-target)/target<=.02,"LOD_REFERENCE_BUDGET_MISMATCH");
        check(m["files"].toObject().contains("state.blend"),"LOD_REFERENCE_NATIVE_STATE_REQUIRED");
        verifyProcessingBinding(m["tool_binding"].toObject());
        if(mode=="reuse_export") {
            for(const QString file:{"asset.glb","model.obj","model.mtl","color.png","normal.png","ao.png"})
                check(m["files"].toObject().contains(file),"LOD_REFERENCE_EXPORT_PAYLOAD_REQUIRED: "+file);
            for(const QString map:{"color","normal","ao"}) {
                QImageReader image(item["directory"].toString()+"/"+map+".png");const auto size=image.size();
                check(size==QSize(level["texture_resolution"].toInt(),level["texture_resolution"].toInt()),"LOD_REFERENCE_MAP_RESOLUTION_MISMATCH");
            }
            for(const QString attribute:{"scale","roughness","metallic"})
                check(std::abs(m["parameters"].toObject()[attribute].toDouble()-parameters["export"].toObject()[attribute].toDouble())<1e-12,"LOD_REFERENCE_EXPORT_PARAMETER_MISMATCH");
            const auto bake=processing["bake"].toObject()["lod_binding"].toObject();
            check(bake["lod0_manifest_sha256"]==source["manifest_sha256"]&&bake["high_manifest_sha256"]==high["manifest_sha256"]&&!bake["render"].toObject().isEmpty(),"LOD_REFERENCE_BAKE_BINDING_MISMATCH");
        }
    }
}
void validateLodSource(const QJsonObject &source) {
    const auto m=source["manifest"].toObject();
    check(m["kind"]=="asset_export","LOD_SOURCE_KIND: a verified exported LOD0 is required");
    check(m["files"].toObject().contains("asset.glb"),"LOD_SOURCE_GLB_REQUIRED");
    check(m["native_topology"].isObject()&&m["files"].toObject().contains("triangulation.npz")&&
        m["files"].toObject().contains("state.blend")&&m["processing"].toObject()["bake"].toObject()["quad_binding"].isObject(),
        "LOD_NATIVE_SOURCE_REQUIRED: verified native topology, fixed mapping and original bake binding required");
    check(!m["lineage"].toObject()["prepared_artifact_id"].toString().isEmpty(),"LOD_HIGH_BINDING_REQUIRED: original prepared high-poly is required");
    check(statistics(m)["triangles"].toInt()>0,"LOD_SOURCE_STATISTICS_REQUIRED");
    check(m["parameters"].toObject()["scale"].toDouble(1)==1,"LOD_SOURCE_TRANSFORM_UNSUPPORTED: only unit export transform is qualified");
}
QJsonObject lodCapabilities() {
    return {{"operation","lod_generate"},{"strategy","independent_rebake"},{"new_levels",3},{"lod0","verified immutable asset_export reference"},
        {"new_map_resolutions",QJsonArray{256,512,1024,2048,4096}},{"small_resolutions_scope","256/512 analytic fixtures; not Buddha qualification"},
        {"geometry_backend","Pinned Blender Decimate COLLAPSE CPU, each level directly from fixed native LOD0"},
        {"shading_policy","smooth"},{"hard_boundary_policy","preserve_marked"},{"switch_metric","source_bbox_projected_height"},
        {"portable_schema","obliqforge_lod_set/1; not MSFT_lod"},{"heavy_concurrency",1},
        {"explicit_reuse",QJsonObject{{"reuse_export","Verified published export; original maps/policy/binding, no member computation"},
            {"source_geometry","Verified native optimized LOD surface; UV/bake/export only"},
            {"reference_fields",QJsonArray{"artifact_id","manifest_sha256"}}}}};
}

void performLodJob(const QString &project,const QJsonObject &job,const QJsonObject &config,const QString &work,
    const std::shared_ptr<ProcessTree> &tree,JobOutcome &outcome) {
    const auto id=job["job_id"].toString(),jobDir=project+"/jobs/"+id;
    const auto params=job["params"].toObject(),p=params["parameters"].toObject(),binding=job["processing_binding"].toObject();
    verifyProcessingBinding(binding);
    const auto source=registeredArtifact(project,params["source_artifact_id"].toString());validateLodSource(source);
    check(source["manifest_sha256"]==params["source_manifest_sha256"],"LOD_SOURCE_CHANGED");
    const auto sourceManifest=source["manifest"].toObject(),high=registeredArtifact(project,sourceManifest["lineage"].toObject()["prepared_artifact_id"].toString());
    check(high["manifest_sha256"]==params["high_manifest_sha256"],"LOD_HIGH_BINDING_CHANGED");
    validateLodReferences(project,p,source,high);
    const QJsonObject identity{{"operation","lod_generate"},{"policy","independent-rebake-set/3"},{"source",source["manifest_sha256"]},
        {"high",high["manifest_sha256"]},{"parameters",p},{"scripts",binding["script_sha256"]},{"blender",binding["blender"].toObject()["sha256"]}};
    const auto key=jsonHash(identity);Database database(project+"/obliqforge.sqlite");
    QJsonObject report{{"schema_version",1},{"state","running"},{"operation","lod_generate"},{"started_utc",nowUtc()},
        {"computation_key",key},{"source_artifact_id",source["artifact_id"]},{"source_manifest_sha256",source["manifest_sha256"]},
        {"high_artifact_id",high["artifact_id"]},{"high_manifest_sha256",high["manifest_sha256"]},{"binding",binding},
        {"parameters",p},{"stages",QJsonArray{}},{"completed_levels",QJsonArray{0}},{"lod0_reused",true}};
    auto save=[&]{durableWriteJson(jobDir+"/lod-report.json",report);};
    durableWriteJson(jobDir+"/processing-provenance.json",identity);save();
    auto cache=query(database.db,"SELECT id,data FROM artifacts WHERE state='ready'");QStringList matching;
    while(cache.next())if(objectText(cache.value(1).toString())["computation_key"]==key)matching<<cache.value(0).toString();cache.finish();
    for(const auto &candidate:matching) {
        QJsonObject verified;try{verified=registeredArtifact(project,candidate);}catch(const std::exception &e){event(database.db,"lod.cache_rejected",id,{{"artifact_id",candidate},{"error",e.what()}});continue;}
        check(!tree->cancelled(),"LOD cancelled");
        outcome.result={{"artifact_id",candidate},{"kind","lod_set"},{"cache_hit",true},{"quality_status",verified["manifest"].toObject()["quality_status"]}};
        report["state"]="completed";report["cache_hit"]=true;report["artifact_id"]=candidate;report["finished_utc"]=nowUtc();save();return;
    }
    report["scripts_snapshot_io"]=copyTree(binding["scripts_root"].toString(),jobDir+"/processing-scripts",binding["script_sha256"].toObject());save();
    auto progress=[&](int level,const QString &stage,const QString &child=QString()) {
        auto current=getJob(database.db,id);check(!tree->cancelled()&&current["state"]!="cancel_requested","LOD cancelled");
        current["progress"]=QJsonObject{{"current_lod",level},{"stage",stage},{"current_child_job",child},
            {"completed_levels",report["completed_levels"]},{"percent",QJsonValue::Null}};
        storeJob(database.db,current);event(database.db,"lod.progress",id,current["progress"].toObject());
    };
    auto stage=[&](int level,const QString &op,const QJsonObject &input,const QJsonObject &parameters) {
        const auto child=uuid();QJsonObject task{{"job_id",child},{"project_id",job["project_id"]},{"type",op},{"kind",op},
            {"parent_job_id",id},{"lod_index",level},{"state","running"},{"created_utc",nowUtc()},{"updated_utc",nowUtc()},
            {"started_utc",nowUtc()},{"resume_from",""},{"processing_binding",binding},
            {"params",QJsonObject{{"source_artifact_id",input["artifact_id"]},{"source_manifest_sha256",input["manifest_sha256"]},{"parameters",parameters}}}};
        storeJob(database.db,task);progress(level,QString("LOD%1/%2").arg(level).arg(op),child);
        auto rows=report["stages"].toArray();QJsonObject entry{{"lod_index",level},{"stage",op},{"job_id",child},
            {"source_artifact_id",input["artifact_id"]},{"state","running"},{"started_utc",nowUtc()}};rows.append(entry);report["stages"]=rows;save();
        QElapsedTimer timer;timer.start();const auto completed=performJob(project,task,config,tree);
        auto final=getJob(database.db,child);final["state"]=completed.state;final["result"]=completed.result;
        final["finished_utc"]=nowUtc();final["updated_utc"]=nowUtc();if(!completed.error.isEmpty())final["error"]=completed.error;storeJob(database.db,final);
        entry["state"]=completed.state;entry["result"]=completed.result;entry["elapsed_ms"]=timer.elapsed();entry["finished_utc"]=nowUtc();
        rows=report["stages"].toArray();rows.replace(rows.size()-1,entry);report["stages"]=rows;save();
        check(completed.state=="succeeded","LOD stage failed: "+completed.error);
        return registeredArtifact(project,completed.result["artifact_id"].toString());
    };
    auto execute=[&](const QString &op,const QString &input,const QString &output) {
        progress(-1,op);check(QDir().mkpath(output),"Cannot create LOD adapter output");
        const auto request=work+"/"+op+"-request.json",log=work+"/"+op+".log";
        durableWriteJson(request,{{"operation",op},{"source_directory",input},{"output_directory",output},{"params",QJsonObject{}},
            {"native_task_threads",1},{"execution_policy",QJsonObject{{"quad_tangent_policy","serial-native-mikk-v1"},{"native_task_threads",1}}}});
        const auto exe=binding["blender"].toObject()["path"].toString();
        const QStringList args{"--background","--factory-startup","--disable-autoexec","--offline-mode","--threads","1","--python-exit-code","1",
            "--python",jobDir+"/processing-scripts/engine.py","--","--request",request};
        auto rows=report["stages"].toArray();QJsonObject entry{{"stage",op},{"state","running"},{"started_utc",nowUtc()},{"args",QJsonArray::fromStringList(args)},
            {"executable",exe},{"sha256",binding["blender"].toObject()["sha256"]},{"log",log}};rows.append(entry);report["stages"]=rows;save();
        auto env=QProcessEnvironment::systemEnvironment();env.insert("OPENBLAS_NUM_THREADS","1");env.insert("PYTHONNOUSERSITE","1");QElapsedTimer timer;timer.start();
        const auto run=tree->execute(exe,args,work,env,log,3600000);
        entry["elapsed_ms"]=timer.elapsed();entry["exit_code"]=run.exitCode;entry["process_identity"]=run.identity;entry["finished_utc"]=nowUtc();
        entry["state"]=(run.normalExit&&run.exitCode==0&&!run.cancelled&&!run.timedOut)?"completed":"failed";
        rows=report["stages"].toArray();rows.replace(rows.size()-1,entry);report["stages"]=rows;save();
        check(entry["state"]=="completed","LOD adapter failed; inspect "+log);const auto result=readJson(output+"/result.json");check(result["state"]=="completed","Invalid LOD adapter result");return result;
    };
    auto reuse=[&](int index,const QString &mode,const QJsonObject &ref) {
        progress(index,QString("LOD%1/%2").arg(index).arg(mode));QElapsedTimer timer;timer.start();
        const auto item=registeredArtifact(project,ref["artifact_id"].toString());
        check(item["manifest_sha256"]==ref["manifest_sha256"],"LOD_REFERENCE_CHANGED_DURING_EXECUTION");
        auto entries=report["reused_artifacts"].toArray();entries.append(QJsonObject{{"index",index},{"mode",mode},
            {"artifact_id",item["artifact_id"]},{"manifest_sha256",item["manifest_sha256"]},{"verification_ms",timer.elapsed()},
            {"original_tool_binding",item["manifest"].toObject()["tool_binding"]},
            {"scope","Verified published input under its original version; no backend stage and not a new-version cache hit"}});
        report["reused_artifacts"]=entries;save();return item;
    };
    try {
        QJsonArray levels;const auto bundle=work+"/bundle";check(QDir().mkpath(bundle),"Cannot create LOD bundle");
        const auto sourceQuality=sourceManifest["quality"].toObject();
        QImageReader sourceImage(source["directory"].toString()+"/color.png");const auto sourceSize=sourceImage.size();
        check(sourceSize.isValid()&&sourceSize.width()==sourceSize.height(),"LOD0 maps must have a valid square resolution");
        const int sourceResolution=sourceSize.width();
        levels.append(levelRecord(bundle,0,source,QJsonValue::Null,sourceResolution,sourceQuality));
        QJsonArray members{QJsonObject{{"index",0},{"artifact_id",source["artifact_id"]},{"manifest_sha256",source["manifest_sha256"]}}};
        for(const auto &v:p["levels"].toArray()) {
            const auto level=v.toObject();const int index=level["index"].toInt(),resolution=level["texture_resolution"].toInt();
            QJsonObject optimized,uv,bake,exported,reuseRecord;
            if(level.contains("reuse_export")) {
                exported=reuse(index,"reuse_export",level["reuse_export"].toObject());
                reuseRecord=level["reuse_export"].toObject();reuseRecord["mode"]="reuse_export";
            } else {
                if(level.contains("source_geometry")) {
                    optimized=reuse(index,"source_geometry",level["source_geometry"].toObject());
                    reuseRecord=level["source_geometry"].toObject();reuseRecord["mode"]="source_geometry";
                } else optimized=stage(index,"lod_optimize",source,{{"triangle_budget",level["target_triangles"]},{"shading_policy",p["shading_policy"]},{"hard_boundary_policy",p["hard_boundary_policy"]}});
                auto uvParameters=level.contains("uv")?level["uv"].toObject():p["uv"].toObject();
                uvParameters["resolution"]=resolution;uvParameters["shading_policy"]="preserve";
                uv=stage(index,"unwrap_uv",optimized,uvParameters);
                auto bakeParameters=p["bake"].toObject();bakeParameters["resolution"]=resolution;
                bakeParameters["padding_px"]=uvParameters.contains("bake_dilation_px")?uvParameters["bake_dilation_px"]:uvParameters["padding_px"];
                bakeParameters["maps"]=QJsonArray{"ao","color","normal"};
                bake=stage(index,"bake_textures",uv,bakeParameters);
                exported=stage(index,"export_asset",bake,p["export"].toObject());
            }
            auto record=levelRecord(bundle,index,exported,level["target_triangles"],resolution,sourceQuality);
            if(!reuseRecord.isEmpty())record["reuse"]=reuseRecord;
            levels.append(record);
            QJsonObject member{{"index",index},{"artifact_id",exported["artifact_id"]},{"manifest_sha256",exported["manifest_sha256"]}};
            if(!optimized.isEmpty())member["optimized_artifact_id"]=optimized["artifact_id"];
            if(!uv.isEmpty())member["uv_artifact_id"]=uv["artifact_id"];
            if(!bake.isEmpty())member["bake_artifact_id"]=bake["artifact_id"];
            if(!reuseRecord.isEmpty())member["reuse"]=reuseRecord;
            members.append(member);
            auto done=report["completed_levels"].toArray();done.append(index);report["completed_levels"]=done;report["members"]=members;save();
        }
        const auto stats=statistics(sourceManifest);
        QJsonObject lods{{"schema_version",1},{"kind","obliqforge_lod_set"},{"strategy","independent_rebake"},
            {"source",QJsonObject{{"artifact_id",source["artifact_id"]},{"manifest_sha256",source["manifest_sha256"]},
                {"prepared_artifact_id",high["artifact_id"]},{"prepared_manifest_sha256",high["manifest_sha256"]},{"source_quality",portable(sourceQuality)}}},
            {"common_frame",QJsonObject{{"bounds_min",stats["bounds_min"]},{"bounds_max",stats["bounds_max"]},
                {"export_transform",QJsonObject{{"scale",1},{"gltf_y_up",true},{"obj_coordinates","source XYZ"}}},{"physical_scale_known",false}}},
            {"switching",p["switching"]},{"levels",levels},{"attribution",portable(sourceManifest["attribution"])}};
        durableWriteJson(bundle+"/lods.json",lods);
        const auto validation=execute("validate_lod_bundle",bundle,work+"/bundle-validation");
        check(validation["validation"].toObject()["status"]=="passed","Portable LOD validation did not pass");
        QJsonObject previewFiles;
        const auto validationFiles=validation["files"].toObject();
        for(auto i=validationFiles.begin();i!=validationFiles.end();++i)if(i.key().startsWith("previews/"))previewFiles[i.key()]=i.value();
        for(auto i=previewFiles.begin();i!=previewFiles.end();++i)copyPublic(work+"/bundle-validation",i.key(),bundle+"/"+i.key());
        lods["comparison"]=portable(validation["validation"]);durableWriteJson(bundle+"/lods.json",lods);
        durableWriteJson(bundle+"/validation.json",portable(validation["validation"]).toObject());
        auto writeText=[&](const QString &name,const QString &text){QSaveFile file(bundle+"/"+name);file.setDirectWriteFallback(false);check(file.open(QIODevice::WriteOnly),"Cannot write portable text");const auto bytes=text.toUtf8();check(file.write(bytes)==bytes.size()&&file.commit(),"Cannot commit portable text");flushFileDurable(bundle+"/"+name);};
        writeText("README.txt","ObliqForge LOD set schema1. Each GLB is one separate runtime level; lods.json is not MSFT_lod.\nLOD0 is copied unchanged; new levels independently derive from its native fixed surface and rebake from prepared high-poly.\nNew OBJ files contain triangles. Physical scale unknown. Captured color includes photographic lighting.\nQuality limits and switching hints are explicit metadata, not proof of game-engine compatibility or distance usefulness.\n");
        writeText("ATTRIBUTION.txt",QString::fromUtf8(QJsonDocument(portable(sourceManifest["attribution"]).toObject()).toJson(QJsonDocument::Indented)));
        durableWriteJson(bundle+"/SHA256SUMS.json",{{"schema_version",1},{"files",treeHashes(bundle)}});
        const auto package=execute("package_lod_bundle",bundle,work+"/package");
        const auto archive=package["archive"].toString("bundle.zip");copyPublic(work+"/package",archive,bundle+"/bundle.zip");
        for(const auto &member:members)registeredArtifact(project,member.toObject()["artifact_id"].toString());
        registeredArtifact(project,high["artifact_id"].toString());check(!tree->cancelled()&&tree->empty(),"LOD publication requires stopped owned processes");
        const auto artifact=uuid(),pending=project+"/artifacts/.pending-"+artifact,final=project+"/artifacts/"+artifact;
        const auto files=treeHashes(bundle);const auto io=copyTree(bundle,pending,files,[&](qsizetype,qsizetype,const QString&){check(!tree->cancelled(),"LOD publication cancelled");});
        bool limited=false;for(const auto &level:levels)limited|=level.toObject()["quality_status"]!="passed";
        const auto quality=limited?QString("quality_limited"):QString("passed");
        QJsonObject manifest{{"schema_version",1},{"kind","lod_set"},{"artifact_id",artifact},{"job_id",id},{"created_utc",nowUtc()},
            {"files",files},{"lods_path","lods.json"},{"lods",lods},{"display",levels.first().toObject()["display"]},
            {"source_artifact_id",source["artifact_id"]},{"source_manifest_sha256",source["manifest_sha256"]},{"members",members},
            {"validation",QJsonObject{{"status","passed"},{"scope","All member exports, portable standalone import, full archive inventory/CRC/SHA"},{"previews",QJsonArray{}}}},
            {"quality_status",quality},{"source_quality",portable(sourceQuality)},{"computation_key",key},{"provenance",identity},
            {"tool_binding",binding},{"attribution",portable(sourceManifest["attribution"])},{"parameters",p}};
        const auto metadataIo=durableWriteJson(pending+"/manifest.json",manifest);verifyTree(pending,files);
        QJsonObject publication{{"artifact_id",artifact},{"job_id",id},{"pending",pending},{"directory",final},{"kind","lod_set"},
            {"created_utc",nowUtc()},{"quality_status",quality},{"manifest_sha256",sha256(pending+"/manifest.json")},
            {"inventory",QJsonObject{{"files",files},{"file_sizes",io["file_sizes"]}}},{"computation_key",key},{"source_artifact_id",source["artifact_id"]}};
        query(database.db,"INSERT INTO artifacts VALUES(?,?,?)",{artifact,"publishing",jsonText(publication)});check(!tree->cancelled(),"LOD cancelled");
        const auto renameIo=renameDirectorySameVolume(pending,final);query(database.db,"BEGIN IMMEDIATE");
        try {auto current=getJob(database.db,id);check(!tree->cancelled()&&current["state"]!="cancel_requested","LOD cancelled");
            outcome.result={{"artifact_id",artifact},{"kind","lod_set"},{"cache_hit",false},{"quality_status",quality},{"completed_levels",report["completed_levels"]}};
            current["state"]="succeeded";current["artifact_id"]=artifact;current["result"]=outcome.result;current["updated_utc"]=nowUtc();
            storeJob(database.db,current);query(database.db,"UPDATE artifacts SET state='ready' WHERE id=?",{artifact});event(database.db,"artifact.created",id,publication);
            check(database.db.commit(),"Cannot commit LOD publication");
        }catch(...){database.db.rollback();throw;}
        report["state"]="completed";report["artifact_id"]=artifact;report["cache_hit"]=false;
        report["publication_io"]=QJsonObject{{"payload",io},{"manifest",metadataIo},{"rename",renameIo}};report["package"]=package;
    }catch(const std::exception &e){report["state"]=tree->cancelled()?"cancelled":"failed";report["error"]=QString::fromUtf8(e.what());report["finished_utc"]=nowUtc();save();throw;}
    report["finished_utc"]=nowUtc();save();
}
