#include "export_job.h"
#include "asset_job.h"
#include "artifact_integrity.h"
#include <QStorageInfo>
#include <cmath>

namespace {
void only(const QJsonObject &o,const QStringList &allowed) {
    for(auto i=o.begin();i!=o.end();++i)check(allowed.contains(i.key()),"FBX_UNKNOWN_PARAMETER: "+i.key());
}
double positive(const QJsonObject &o,const QString &name,double fallback) {
    if(!o.contains(name))return fallback;
    check(o[name].isDouble(),"FBX_NUMBER_REQUIRED: "+name);const double n=o[name].toDouble();
    check(std::isfinite(n)&&n>=1e-9&&n<=1e6,"FBX_POSITIVE_FINITE_RANGE: "+name);return n;
}
QJsonObject profile(const QJsonObject &binding,const QString &id) {
    const auto file=binding["scripts_root"].toString()+"/fbx-profiles.json";
    check(sha256(file)==binding["script_sha256"].toObject()["fbx-profiles.json"],"FBX_PROFILE_SNAPSHOT_CHANGED");
    const auto catalog=readJson(file);check(catalog["schema_version"].toInt()==1,"FBX_PROFILE_SCHEMA");
    for(const auto &value:catalog["profiles"].toArray()) {
        auto row=value.toObject();if(row["id"]==id||row["export_profile"]==id) {
            row["export_profile"]=id;row["available"]=true;
            if(row["label"].toString().isEmpty())row["label"]=id=="fbx-unreal-static-v1"?"Unreal Static Mesh FBX":"Static FBX interchange";
            return row;
        }
    }
    throw std::runtime_error("FBX_UNKNOWN_PROFILE");
}
QJsonArray sources(const QString &project,const QJsonObject &source) {
    const auto m=source["manifest"].toObject();QJsonArray result;
    auto add=[&](int index,const QJsonObject &d,int resolution) {
        const auto value=d["manifest"].toObject();
        check(value["kind"]=="asset_export","FBX_SOURCE_KIND: verified existing asset_export required");
        check(value["parameters"].toObject()["scale"].toDouble(1)==1,"FBX_SOURCE_TRANSFORM_UNSUPPORTED");
        const auto files=value["files"].toObject();
        check(files.contains("state.blend")&&files.contains("normal.png")&&files.contains("color.png")&&files.contains("ao.png"),"FBX_SOURCE_NATIVE_STATE_OR_MAPS_MISSING");
        if(value["native_topology"].isObject())check(files.contains("triangulation.npz"),"FBX_FIXED_TRIANGULATION_REQUIRED");
        const auto stats=value["processing"].toObject()["statistics"].toObject();
        check(stats["triangles"].toInt()>0,"FBX_SOURCE_TRIANGLES_REQUIRED");
        result.append(QJsonObject{{"index",index},{"descriptor",d},{"actual_triangles",stats["triangles"]},
            {"texture_resolution",resolution>0?resolution:value["processing"].toObject()["bake"].toObject()["resolution"].toInt()}});
    };
    if(m["kind"]=="asset_export")add(0,source,0);
    else {
        check(m["kind"]=="lod_set","FBX_SOURCE_KIND: existing asset_export or lod_set required");
        const auto lods=m["lods"].toObject();const auto levels=lods["levels"].toArray();
        check(levels.size()>=2&&levels.size()<=4,"FBX_LOD_COUNT");int index=0;
        for(const auto &v:levels) {
            const auto level=v.toObject();check(level["index"].toInt(-1)==index,"FBX_LOD_ORIGINAL_INDEX_MISMATCH");
            const auto member=registeredArtifact(project,level["artifact_id"].toString());
            check(member["manifest_sha256"]==level["source_manifest_sha256"],"FBX_LOD_SOURCE_RECEIPT_CHANGED");
            add(index++,member,level["texture_resolution"].toInt());
            check(result.last().toObject()["actual_triangles"]==level["actual_triangles"],"FBX_LOD_TRIANGLES_CHANGED");
        }
    }
    return result;
}
QJsonValue portable(const QJsonValue &v) {
    if(v.isObject()){QJsonObject r;const auto o=v.toObject();for(auto i=o.begin();i!=o.end();++i)r[i.key()]=portable(i.value());return r;}
    if(v.isArray()){QJsonArray a;for(const auto &x:v.toArray())a.append(portable(x));return a;}
    if(v.isString()&&(QDir::isAbsolutePath(v.toString())||v.toString().contains(".local/")||v.toString().contains(".local\\")))return "local path omitted";
    return v;
}
void textFile(const QString &path,const QByteArray &bytes) {
    QSaveFile file(path);file.setDirectWriteFallback(false);check(file.open(QIODevice::WriteOnly)&&file.write(bytes)==bytes.size()&&file.commit(),"FBX_TEXT_WRITE_FAILED");flushFileDurable(path);
}
}

QJsonObject prefixFbxDisplay(QJsonObject display,const QString &prefix) {
    for(const QString name:{"obj","tangents"})if(display.value(name).isString())display[name]=prefix+display.value(name).toString();
    auto wire=display.value("native_wire").toObject();if(wire.value("path").isString()){wire["path"]=prefix+wire.value("path").toString();display["native_wire"]=wire;}
    auto rewrite=[&](QJsonObject material){for(const QString name:{"color","normal","ao","orm"})if(material.value(name).isString())material[name]=prefix+material.value(name).toString();return material;};
    if(display.value("material").isObject())display["material"]=rewrite(display.value("material").toObject());
    if(display.value("materials").isArray()){QJsonArray all;for(const auto &v:display.value("materials").toArray())all.append(rewrite(v.toObject()));display["materials"]=all;}
    return display;
}

bool isFbxExport(const QString &operation,const QJsonObject &parameters) {return operation=="export_asset"&&parameters["format"]=="fbx";}
QJsonObject normalizeFbxParameters(const QJsonObject &p) {
    only(p,{"format","export_profile","units","source_axes","uniform_scale"});
    check(p["format"]=="fbx","FBX_FORMAT_REQUIRED");
    check(p["export_profile"].isString()&&QStringList{"fbx-static-interchange-v1","fbx-unreal-static-v1"}.contains(p["export_profile"].toString()),"FBX_UNKNOWN_PROFILE");
    check(p["source_axes"].isString()&&QStringList{"z_up_y_forward","y_up_minus_z_forward"}.contains(p["source_axes"].toString()),"FBX_EXPLICIT_SOURCE_AXES_REQUIRED");
    check(p["units"].isObject(),"FBX_EXPLICIT_UNITS_REQUIRED");auto u=p["units"].toObject();
    if(u["mode"]=="source_units_unknown") {only(u,{"mode","acknowledge"});check(u["acknowledge"].isBool()&&u["acknowledge"].toBool(),"FBX_UNKNOWN_SCALE_ACKNOWLEDGEMENT_REQUIRED");}
    else {only(u,{"mode","meters_per_source_unit"});check(u["mode"]=="user_declared_units"&&u.contains("meters_per_source_unit"),"FBX_UNIT_MODE_UNSUPPORTED");u["meters_per_source_unit"]=positive(u,"meters_per_source_unit",1);}
    return {{"format","fbx"},{"export_profile",p["export_profile"]},{"units",u},{"source_axes",p["source_axes"]},{"uniform_scale",positive(p,"uniform_scale",1)}};
}
void verifyExportBinding(const QJsonObject &binding) {
    check(binding["operation_family"]=="fbx-export/1","FBX_EXPORT_CAPABILITY_UNAVAILABLE");
    verifyProcessingBinding(binding);const auto scripts=binding["script_sha256"].toObject();
    for(const QString file:{"fbx_engine.py","fbx-profiles.json","fbx-criteria.json"})check(scripts.contains(file),"FBX_PINNED_PACKAGE_INCOMPLETE");
    const auto modules=binding["fbx_modules"].toObject();check(modules.contains("io_scene_fbx.export_fbx_bin")&&modules.contains("io_scene_fbx.import_fbx"),"FBX_EXPORTER_MODULE_BINDING_REQUIRED");
    for(auto i=modules.begin();i!=modules.end();++i){const auto module=i.value().toObject();check(sha256(module["path"].toString())==module["sha256"],"FBX_INSTALLED_MODULE_CHANGED: "+i.key());}
}
QJsonObject exportProfiles(const QJsonObject &config) {
    QJsonArray rows;QString error;
    try {
        const auto binding=config["export_processing"].toObject();verifyExportBinding(binding);
        for(const QString id:{"fbx-static-interchange-v1","fbx-unreal-static-v1"}) {auto row=profile(binding,id);row["available"]=true;row["qualification_status"]="candidate";rows.append(row);}
    }catch(const std::exception &e){error=QString::fromUtf8(e.what());}
    return {{"profiles",rows},{"available",error.isEmpty()},{"error",error},{"unreal_import","unverified"},
        {"scope","Pinned local FBX export/import capability; per-result validation and target-engine qualification are separate"}};
}
QJsonObject planExport(const QString &project,const QJsonObject &source,const QJsonObject &parameters,const QJsonObject &config) {
    const auto p=normalizeFbxParameters(parameters),binding=config["export_processing"].toObject();verifyExportBinding(binding);
    const auto chosen=profile(binding,p["export_profile"].toString());const auto resolved=sources(project,source);QJsonArray members;
    for(const auto &value:resolved){const auto row=value.toObject(),d=row["descriptor"].toObject();members.append(QJsonObject{{"index",row["index"]},
        {"source_artifact_id",d["artifact_id"]},{"source_manifest_sha256",d["manifest_sha256"]},{"actual_triangles",row["actual_triangles"]},{"texture_resolution",row["texture_resolution"]}});}
    const auto units=p["units"].toObject();const bool declared=units["mode"]=="user_declared_units";
    return {{"operation","export_asset"},{"format","fbx"},{"source_artifact_id",source["artifact_id"]},{"source_manifest_sha256",source["manifest_sha256"]},
        {"source_kind",source["manifest"].toObject()["kind"]},{"parameters",p},{"profile",chosen},{"members",members},
        {"units",QJsonObject{{"mode",units["mode"]},{"meters_per_source_unit",declared?units["meters_per_source_unit"].toDouble():1.},
            {"uniform_scale",p["uniform_scale"]},{"fbx_file_units","centimeters"},{"physical_scale_known",false},
            {"provenance",declared?"user declaration, not measured":"explicit arbitrary convention: one source unit equals one export meter before uniform scale"}}},
        {"input_frame",p["source_axes"]},{"output_frame",chosen["output_frame"]},
        {"operations",QJsonArray{"export existing fixed triangles","separate FBX import and attributes/material validation","portable ZIP and relocated import"}},
        {"reused_stages",QJsonArray{"photogrammetry","geometry","UV","baking"}},{"unreal_import","unverified"},
        {"warnings",QJsonArray{"Source physical scale and physical up are not measured.","Captured color includes photographic lighting; AO/material constants need declared import policy.","Inherited source quality limitations remain; Blender roundtrip does not qualify Unreal."}},
        {"qualification_scope","Original source receipt and inventory verified now; queued export rechecks and pins the same source/profile/package"}};
}

void performFbxJob(const QString &project,const QJsonObject &job,const QJsonObject &config,
    const QString &work,const std::shared_ptr<ProcessTree> &tree,JobOutcome &outcome) {
    const auto id=job["job_id"].toString(),jobDir=project+"/jobs/"+id;
    const auto params=job["params"].toObject(),p=normalizeFbxParameters(params["parameters"].toObject()),binding=job["processing_binding"].toObject();
    verifyExportBinding(binding);const auto chosen=profile(binding,p["export_profile"].toString());
    const auto source=registeredArtifact(project,params["source_artifact_id"].toString());
    check(source["manifest_sha256"]==params["source_manifest_sha256"],"FBX_SOURCE_CHANGED_AFTER_SUBMISSION");
    const auto inputs=sources(project,source);const auto sourceManifest=source["manifest"].toObject();const bool bundle=sourceManifest["kind"]=="lod_set";
    const auto inheritedQuality=sourceManifest["quality"].isObject()?sourceManifest["quality"]:sourceManifest["source_quality"];
    const QJsonObject identity{{"operation","export_asset"},{"policy",bundle?"fbx-existing-lod-container/2":"fbx-export/1"},{"parameters",p},{"source_artifact_id",source["artifact_id"]},
        {"source_manifest_sha256",source["manifest_sha256"]},{"scripts",binding["script_sha256"]},{"blender_sha256",binding["blender"].toObject()["sha256"]},
        {"exporter_modules",binding["fbx_modules"]},
        {"publication_policy",publicationPolicy}};
    const auto key=jsonHash(identity);Database database(project+"/obliqforge.sqlite");
    QJsonObject report{{"schema_version",1},{"state","running"},{"operation","export_asset"},{"format","fbx"},{"started_utc",nowUtc()},
        {"parameters",p},{"computation_key",key},{"binding",binding},{"stages",QJsonArray{}},{"device","cpu"}};
    auto save=[&]{durableWriteJson(jobDir+"/export-report.json",report);};save();durableWriteJson(jobDir+"/processing-provenance.json",identity);
    auto rows=query(database.db,"SELECT id,data FROM artifacts WHERE state='ready' ORDER BY rowid DESC");QStringList candidates;
    while(rows.next())if(objectText(rows.value(1).toString())["computation_key"]==key)candidates<<rows.value(0).toString();rows.finish();
    for(const auto &candidate:candidates) {
        QJsonObject verified;try{verified=registeredArtifact(project,candidate);}catch(const std::exception &e){event(database.db,"export.cache_rejected",id,{{"artifact_id",candidate},{"reason",QString::fromUtf8(e.what())}});continue;}
        const auto cachedManifest=verified["manifest"].toObject();QString cacheRejection;
        auto qualityScopeMatches=[](const QJsonObject &m) {
            const auto expected=m["export_limitations"].toArray().isEmpty()?QString("passed"):QString("quality_limited");
            return m["quality"].toObject()["export_structure"].toObject()["status"]==expected;
        };
        try {
            check(qualityScopeMatches(cachedManifest),"Export quality scope disagrees with recorded export limitations");
            for(const auto &value:cachedManifest["members"].toArray()) {
                const auto member=value.toObject(),checked=registeredArtifact(project,member["artifact_id"].toString());
                check(checked["manifest_sha256"]==member["manifest_sha256"],"Cached FBX member receipt changed");
                check(qualityScopeMatches(checked["manifest"].toObject()),"Cached FBX member export quality scope disagrees with its limitations");
            }
        }catch(const std::exception &e){cacheRejection=QString::fromUtf8(e.what());}
        if(!cacheRejection.isEmpty()) {event(database.db,"export.cache_rejected",id,{{"artifact_id",candidate},{"reason",cacheRejection}});continue;}
        check(!tree->cancelled(),"FBX export cancelled");outcome.result={{"artifact_id",candidate},{"kind",verified["kind"]},{"cache_hit",true},{"quality_status",verified["manifest"].toObject()["quality_status"]}};
        query(database.db,"BEGIN IMMEDIATE");
        try {auto current=getJob(database.db,id);check(!tree->cancelled()&&current["state"]!="cancel_requested","FBX export cancelled");
            current["state"]="succeeded";current["artifact_id"]=candidate;current["result"]=outcome.result;current["updated_utc"]=nowUtc();storeJob(database.db,current);
            event(database.db,"export.cache_reused",id,{{"artifact_id",candidate},{"key",key}});check(database.db.commit(),"Cannot commit FBX cache result");
        }catch(...){database.db.rollback();throw;}
        report["state"]="completed";report["cache_hit"]=true;report["artifact_id"]=candidate;report["finished_utc"]=nowUtc();save();return;
    }
    const auto scripts=jobDir+"/processing-scripts";report["scripts_snapshot_io"]=copyTree(binding["scripts_root"].toString(),scripts,binding["script_sha256"].toObject());save();
    auto execute=[&](const QString &stage,QJsonObject request) {
        check(!tree->cancelled(),"FBX export cancelled");QStorageInfo disk(work);
        check(disk.isValid()&&disk.bytesAvailable()>=qint64(config["minimum_free_bytes"].toDouble()),"FBX_STORAGE_RESERVE");
        check(QDir().mkpath(request["output_directory"].toString()),"FBX_OUTPUT_DIRECTORY_FAILED");
        const auto tool=binding["blender"].toObject();
        request["blender_binding"]=QJsonObject{{"sha256",tool["sha256"]},{"modules",binding["fbx_modules"]}};
        request["native_task_threads"]=1;const auto requestPath=work+"/"+stage+"-request.json",log=work+"/"+stage+".log";durableWriteJson(requestPath,request);
        const QStringList args{"--background","--factory-startup","--disable-autoexec","--offline-mode","--threads","1","--python-exit-code","1","--python",scripts+"/fbx_engine.py","--","--request",requestPath};
        QJsonObject entry{{"stage",stage},{"state","running"},{"executable",tool["path"]},{"sha256",tool["sha256"]},{"args",QJsonArray::fromStringList(args)},{"cwd",work},{"log",log},{"started_utc",nowUtc()}};
        auto stages=report["stages"].toArray();stages.append(entry);report["stages"]=stages;save();event(database.db,"stage.running",id,{{"phase","export"},{"stage",stage}});
        auto env=QProcessEnvironment::systemEnvironment();env.insert("OPENBLAS_NUM_THREADS","1");env.insert("PYTHONNOUSERSITE","1");env.insert("PYTHONDONTWRITEBYTECODE","1");
        QElapsedTimer timer;timer.start();const auto done=tree->execute(tool["path"].toString(),args,work,env,log,3600000);
        entry["elapsed_ms"]=timer.elapsed();entry["exit_code"]=done.exitCode;entry["process_identity"]=done.identity;entry["finished_utc"]=nowUtc();
        entry["state"]=(done.normalExit&&done.exitCode==0&&!done.cancelled&&!done.timedOut)?"completed":"failed";
        stages=report["stages"].toArray();stages.replace(stages.size()-1,entry);report["stages"]=stages;save();event(database.db,"stage."+entry["state"].toString(),id,{{"phase","export"},{"stage",stage},{"record",entry}});
        const auto resultPath=request["output_directory"].toString()+"/result.json";
        if(entry["state"]!="completed") {
            QJsonObject failure;if(QFileInfo::exists(resultPath))failure=readJson(resultPath);report["engine_failure"]=failure;save();
            throw PipelineFailure(failure["error_code"].toString("FBX_PROCESS_FAILED"),failure["error"].toString("FBX process failed; inspect "+log));
        }
        const auto result=readJson(resultPath);check(result["state"]=="completed","FBX_RESULT_CONTRACT");return result;
    };
    try {
        QString payload;QJsonObject result,display,lods;QJsonArray members,exportLimitations;bool importLimited=false;
        if(!bundle) {
            const auto output=work+"/export",verify=work+"/verify";
            result=execute("export_fbx",{{"operation","export_fbx"},{"source_directory",source["directory"]},{"source_artifact_id",source["artifact_id"]},
                {"source_manifest_sha256",source["manifest_sha256"]},{"output_directory",output},{"params",p}});
            const auto validation=execute("validate_fbx",{{"operation","validate_fbx"},{"source_directory",output},{"output_directory",verify},{"params",p}});
            check(validation["validation"].toObject()["status"]=="passed","FBX_ROUNDTRIP_FAILED");
            payload=canonicalAllowed(verify+"/"+validation["portable_directory"].toString(),{verify});
            display=validation["validation"].toObject()["display"].toObject();check(!display["obj"].toString().isEmpty(),"FBX_IMPORTED_VIEWER_REQUIRED");
            result["roundtrip_validation"]=validation;result["display"]=display;
            const auto checkedImport=validation["validation"].toObject();exportLimitations=checkedImport["limitations"].toArray();
            // Source quality is inherited separately; only export failures limit this gate.
            importLimited=!exportLimitations.isEmpty();
            result["native_blender_basis"]=checkedImport["native_blender_basis"];result["preserved_fbx_basis"]=checkedImport["preserved_fbx_basis"];
            if(importLimited)result["quality_status"]="quality_limited";
            if(validation["validation"].toObject()["statistics"].isObject())result["statistics"]=validation["validation"].toObject()["statistics"];
        } else {
            payload=work+"/bundle";check(QDir().mkpath(payload),"FBX_BUNDLE_DIRECTORY_FAILED");QJsonArray levels;
            for(const auto &v:inputs) {
                check(!tree->cancelled(),"FBX bundle cancelled");const auto row=v.toObject(),input=row["descriptor"].toObject();const int index=row["index"].toInt();
                const auto child=uuid();QJsonObject task{{"job_id",child},{"project_id",job["project_id"]},{"type","export_asset"},{"kind","export_asset"},{"state","running"},
                    {"parent_job_id",id},{"lod_index",index},{"created_utc",nowUtc()},{"started_utc",nowUtc()},{"updated_utc",nowUtc()},{"processing_binding",binding},
                    {"params",QJsonObject{{"source_artifact_id",input["artifact_id"]},{"source_manifest_sha256",input["manifest_sha256"]},{"parameters",p}}}};
                storeJob(database.db,task);event(database.db,"export.member.started",id,{{"index",index},{"job_id",child}});QElapsedTimer timer;timer.start();
                const auto completed=performJob(project,task,config,tree);auto final=getJob(database.db,child);final["state"]=completed.state;final["result"]=completed.result;
                final["finished_utc"]=nowUtc();final["updated_utc"]=nowUtc();if(!completed.error.isEmpty())final["error"]=completed.error;
                if(completed.result["artifact_id"].isString())final["artifact_id"]=completed.result["artifact_id"];storeJob(database.db,final);
                auto stages=report["stages"].toArray();stages.append(QJsonObject{{"stage","export_member"},{"index",index},{"job_id",child},{"state",completed.state},{"elapsed_ms",timer.elapsed()},{"result",completed.result}});report["stages"]=stages;save();
                check(completed.state=="succeeded","FBX_LOD_MEMBER_FAILED: "+completed.error);
                const auto member=registeredArtifact(project,completed.result["artifact_id"].toString()),m=member["manifest"].toObject();
                importLimited|=m["quality"].toObject()["export_structure"].toObject()["status"]=="quality_limited";
                if(!m["export_limitations"].toArray().isEmpty())exportLimitations.append(QJsonObject{{"index",index},{"limitations",m["export_limitations"]}});
                const auto prefix=QString("LOD%1/").arg(index),folder=payload+"/"+prefix;
                auto files=m["files"].toObject();files.remove("bundle.zip");files.remove("SHA256SUMS.json");
                copyTree(member["directory"].toString(),folder,files);const auto hashes=treeHashes(folder);QJsonArray publicFiles;
                for(auto i=hashes.begin();i!=hashes.end();++i)publicFiles.append(QJsonObject{{"path",prefix+i.key()},{"sha256",i.value()},{"bytes",QFileInfo(folder+i.key()).size()}});
                const auto md=prefixFbxDisplay(m["display"].toObject(),prefix);
                check(md.keys()==m["display"].toObject().keys(),"FBX_LOD_DISPLAY_KEYS_CHANGED");
                levels.append(QJsonObject{{"index",index},{"original_index",index},{"artifact_id",member["artifact_id"]},{"source_artifact_id",input["artifact_id"]},
                    {"source_manifest_sha256",input["manifest_sha256"]},{"actual_triangles",row["actual_triangles"]},{"texture_resolution",row["texture_resolution"]},
                    {"geometry_vertices",m["processing"].toObject()["statistics"].toObject()["vertices"]},{"render_vertices",row["actual_triangles"].toInt()*3},
                    {"paths",QJsonObject{{"fbx",prefix+"asset.fbx"}}},{"viewer_manifest",prefix+"viewer-manifest.json"},{"viewer_manifest_sha256",hashes["viewer-manifest.json"]},
                    {"display",md},{"files",publicFiles},{"quality_status",m["quality_status"]}});
                members.append(QJsonObject{{"index",index},{"artifact_id",member["artifact_id"]},{"manifest_sha256",member["manifest_sha256"]},{"cache_hit",completed.result["cache_hit"]}});
                if(index==0){display=md;result=m["processing"].toObject();}
                else check(m["unit_transform"]==result["unit_transform"],"FBX_LOD_COMMON_TRANSFORM_CHANGED");
            }
            const auto stats=result["statistics"].toObject();lods={{"schema_version",1},{"kind","obliqforge_fbx_lod_set"},{"strategy","export_existing_levels"},
                {"levels",levels},{"common_frame",QJsonObject{{"bounds_min",stats["bounds_min"]},{"bounds_max",stats["bounds_max"]},{"physical_scale_known",false},{"unit_transform",result["unit_transform"]}}},
                {"switching",sourceManifest["lods"].toObject()["switching"]},{"attribution",portable(sourceManifest["attribution"])},{"unreal_import","unverified"}};
            durableWriteJson(payload+"/fbxlods.json",lods);textFile(payload+"/README.md","ObliqForge existing LOD export. Separate FBX files and per-level textures. Open fbxlods.json in ObliqForge. Units/axes are explicit in each export.json; physical scale is not measured. Unreal import/LOD assembly is separately qualified.\n");
            textFile(payload+"/ATTRIBUTION.txt",QJsonDocument(portable(sourceManifest["attribution"]).toObject()).toJson(QJsonDocument::Indented));
        }
        durableWriteJson(payload+"/SHA256SUMS.json",{{"schema_version",1},{"files",treeHashes(payload)}});
        const auto packaged=execute("package_fbx_bundle",{{"operation","package_fbx_bundle"},{"source_directory",payload},{"output_directory",work+"/package"},{"params",p}});
        check(packaged["validation"].toObject()["status"]=="passed","FBX_PORTABLE_PACKAGE_FAILED");
        const auto archive=canonicalAllowed(work+"/package/"+packaged["archive"].toString("bundle.zip"),{work+"/package"});
        check(QFile::copy(archive,payload+"/bundle.zip"),"FBX_ARCHIVE_COPY_FAILED");flushFileDurable(payload+"/bundle.zip");check(sha256(archive)==sha256(payload+"/bundle.zip"),"FBX_ARCHIVE_COPY_CHANGED");
        registeredArtifact(project,source["artifact_id"].toString());for(const auto &m:members)registeredArtifact(project,m.toObject()["artifact_id"].toString());
        check(!tree->cancelled()&&tree->empty(),"FBX_PUBLICATION_REQUIRES_STOPPED_PROCESSES");
        const auto artifact=uuid(),kind=bundle?QString("fbx_lod_set"):QString("fbx_asset");
        const auto files=treeHashes(payload);const auto pending=project+"/artifacts/.pending-"+artifact,final=project+"/artifacts/"+artifact;
        const auto quality=importLimited?QString("quality_limited"):sourceManifest["quality_status"].toString("quality_limited");
        auto outputQuality=inheritedQuality.toObject();outputQuality["aggregate_status"]=quality;
        outputQuality["export_structure"]=QJsonObject{{"status",importLimited?"quality_limited":"passed"},{"scope","Independent imported geometry/materials and preserved serialized FBX corner basis; native Blender compressed basis checked separately"},{"limitations",exportLimitations}};
        QJsonObject manifest{{"schema_version",1},{"kind",kind},{"artifact_id",artifact},{"job_id",id},{"created_utc",nowUtc()},
            {"files",files},{"display",display},{"processing",portable(result)},{"parameters",p},{"profile",chosen},{"unit_transform",result["unit_transform"]},
            {"physical_scale_known",false},{"source_artifact_id",source["artifact_id"]},{"source_manifest_sha256",source["manifest_sha256"]},
            {"quality_status",quality},{"source_quality",portable(inheritedQuality)},{"quality",portable(outputQuality)},{"export_limitations",exportLimitations},
            {"attribution",portable(sourceManifest["attribution"])},{"tool_binding",binding},{"provenance",identity},{"computation_key",key},
            {"unreal_import","unverified"},{"validation",QJsonObject{{"status","passed"},{"scope","Serialized FBX corner basis mapped to independently imported geometry/UV/materials, plus relocated package import; native Blender basis has a separate status"},{"previews",QJsonArray{}}}}};
        if(bundle){manifest["lods_path"]="fbxlods.json";manifest["lods"]=lods;manifest["members"]=members;}
        const auto io=copyTree(payload,pending,files,[&](qsizetype done,qsizetype total,const QString&){check(!tree->cancelled(),"FBX publication cancelled");if(done==1&&total>1)publicationFaultPoint(config,project,id,"before_payload_complete");});
        publicationFaultPoint(config,project,id,"after_payload_before_manifest");
        const auto manifestIo=durableWriteJson(pending+"/manifest.json",manifest);verifyTree(pending,files);
        publicationFaultPoint(config,project,id,"after_manifest_before_publish");
        QJsonObject publication{{"artifact_id",artifact},{"job_id",id},{"pending",pending},{"directory",final},{"kind",kind},{"created_utc",nowUtc()},
            {"manifest_sha256",sha256(pending+"/manifest.json")},{"inventory",QJsonObject{{"files",files},{"file_sizes",io["file_sizes"]}}},
            {"computation_key",key},{"source_artifact_id",source["artifact_id"]},{"quality_status",quality}};
        const auto checked=inspectArtifactIntegrity(pending,publication,"publishing");
        check(checked["state"]=="passed","FBX_PUBLICATION_INTEGRITY_FAILED: "+jsonText(QJsonObject{{"issues",checked["issues"]}}));
        report["prepublication_integrity"]=QJsonObject{{"state",checked["state"]},{"checked_file_count",checked["checked_file_count"]},{"verification_ms",checked["verification_ms"]}};save();
        query(database.db,"INSERT INTO artifacts VALUES(?,?,?)",{artifact,"publishing",jsonText(publication)});check(!tree->cancelled(),"FBX publication cancelled");
        const auto renameIo=renameDirectorySameVolume(pending,final);publicationFaultPoint(config,project,id,"after_publish_before_ready");query(database.db,"BEGIN IMMEDIATE");
        try {auto current=getJob(database.db,id);check(!tree->cancelled()&&current["state"]!="cancel_requested","FBX publication cancelled");
            outcome.result={{"artifact_id",artifact},{"kind",kind},{"cache_hit",false},{"quality_status",quality},{"unreal_import","unverified"},{"members",members}};
            current["state"]="succeeded";current["artifact_id"]=artifact;current["result"]=outcome.result;current["updated_utc"]=nowUtc();storeJob(database.db,current);
            query(database.db,"UPDATE artifacts SET state='ready' WHERE id=?",{artifact});event(database.db,"artifact.created",id,publication);check(database.db.commit(),"Cannot commit FBX publication");
        }catch(...){database.db.rollback();if(tree->cancelled())query(database.db,"UPDATE artifacts SET state='abandoned' WHERE id=?",{artifact});throw;}
        publicationFaultPoint(config,project,id,"after_ready_before_response");
        report["state"]="completed";report["artifact_id"]=artifact;report["package"]=packaged;report["members"]=members;
        report["publication_io"]=QJsonObject{{"payload",io},{"manifest",manifestIo},{"rename",renameIo}};
    }catch(const std::exception &e){report["state"]=tree->cancelled()?"cancelled":"failed";report["error"]=QString::fromUtf8(e.what());report["finished_utc"]=nowUtc();save();throw;}
    report["finished_utc"]=nowUtc();save();
}
