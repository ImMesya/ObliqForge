#include "scan_model_job.h"
#include "asset_job.h"
#include <algorithm>

namespace {
QJsonObject processingResult(const QJsonObject &artifact) {
    return artifact["manifest"].toObject()["processing"].toObject();
}

QString priorChild(QSqlDatabase db, const QString &parent, const QString &operation, const QJsonObject &inputs) {
    if(parent.isEmpty())return {};
    auto rows=query(db,"SELECT data FROM jobs WHERE json_extract(data,'$.parent_job_id')=? ORDER BY created DESC",{parent});
    while(rows.next()) {
        const auto child=objectText(rows.value(0).toString());
        if(child["type"]==operation&&child["params"].toObject()==inputs)return child["job_id"].toString();
    }
    return {};
}

QJsonObject findScanMaster(QSqlDatabase db, const QString &project, const QString &parentId,
    const QString &key, const QJsonObject &photos, const QJsonObject &acquisition,
    const QJsonObject &profileBinding, const QJsonValue &validatorHash) {
    // Older raw reconstructions have an immutable manifest and separate input provenance.
    // Inspect only matching acquisition jobs before doing a full payload integrity check.
    auto rows=query(db,"SELECT a.id,a.data,j.data FROM artifacts a JOIN jobs j "
        "ON json_extract(a.data,'$.job_id')=j.id WHERE a.state='ready' "
        "AND json_extract(j.data,'$.type')='reconstruct' ORDER BY a.rowid DESC");
    QList<QPair<QJsonObject,QJsonObject>> candidates;
    while(rows.next())candidates.append({objectText(rows.value(1).toString()),objectText(rows.value(2).toString())});
    rows.finish();
    const auto inputHash=jsonHash(photos);
    const auto profileHash=profileBinding.value("sha256");
    const auto selectedProfile=readJson(profileBinding.value("path").toString());
    for(const auto &[receipt,raw]:candidates) {
        const auto rawHash=raw["profile_binding"].toObject().value("sha256");
        const bool relocated=rawHash!=profileHash;
        if(relocated&&(rawHash.toString().isEmpty()||profileBinding.value("source_profile_sha256")!=rawHash))continue;
        if(!relocated&&receipt.contains("scan_master_key")&&receipt["scan_master_key"]!=key)continue;
        auto rawParams=raw["params"].toObject();
        if(rawParams.value("photo_mask_inputs").isNull())rawParams.remove("photo_mask_inputs");
        if(rawParams!=acquisition)continue;
        const auto artifactId=receipt["artifact_id"].toString();
        try {
            if(relocated||!receipt.contains("scan_master_key")) {
                const auto jobDir=canonicalAllowed(project+"/jobs/"+raw["job_id"].toString(),{project+"/jobs"});
                const auto provenance=readJson(canonicalAllowed(jobDir+"/provenance.json",{jobDir}));
                if(provenance["validator_sha256"]!=validatorHash||provenance["profile_sha256"]!=rawHash
                    ||provenance["photos"].toObject()!=photos)continue;
            }
            const auto candidate=registeredArtifact(project,artifactId);
            const auto manifest=candidate["manifest"].toObject();
            if(manifest["kind"]!="master"||manifest["input_sha256"]!=inputHash||manifest["profile_sha256"]!=rawHash)continue;
            if(!relocated&&receipt.contains("scan_master_key")&&manifest["scan_master_key"]!=key)continue;
            if(relocated) {
                // The worker can derive the same profile with the user's verified portable Blender path.
                // Compare the complete immutable profile, including every binary hash and tool version.
                auto original=manifest["profile"].toObject();
                auto tools=original.value("tools").toObject(),blender=tools.value("blender").toObject();
                blender["path"]=selectedProfile["tools"].toObject()["blender"].toObject()["path"];
                tools["blender"]=blender;original["tools"]=tools;
                if(original!=selectedProfile)continue;
            }
            auto saved=manifest["parameters"].toObject(),expected=acquisition;
            const auto publishedMask=saved.take("photo_mask_inputs").toObject();
            const auto requestedMask=expected.take("photo_mask_inputs").toObject();
            if(saved!=expected||publishedMask["dependency_sha256"]!=requestedMask["dependency_sha256"]
                ||publishedMask["mask_set"]!=requestedMask["mask_set"])continue;
            return candidate;
        } catch(const std::exception &error) {
            event(db,"scan.cache_rejected",parentId,{{"artifact_id",artifactId},{"reason",QString::fromUtf8(error.what())}});
        }
    }
    return {};
}
}

QJsonObject scanProcessingBinding(const QJsonObject &base) {
    // Use the shipped UV extension only with its compatible pinned dependencies.
    const auto app=QCoreApplication::applicationDirPath();
    if(!QFileInfo::exists(app+"/scan-package.json"))return base;
    const auto receipt=readJson(app+"/scan-package.json");
    const auto files=receipt["files"].toObject();
    check(files.contains("uv_profiles.py") && receipt["package"].toString().size()==64,"Invalid local scan package receipt");
    auto hashes=base["script_sha256"].toObject();
    const auto previous=hashes["uv_profiles.py"].toString();
    if(previous!="fb844b21eb30050c580c3c5066e4a375cbde22eaabcec6b4409f4b03322bdf85"
        && previous!="1f818d85d6b64158f258d2b44b14e2a872a6087cb6efc812dc18c825e4fc0b4b"
        && previous!=files["uv_profiles.py"].toString())return base;
    hashes["uv_profiles.py"]=files["uv_profiles.py"];
    for(auto it=hashes.begin();it!=hashes.end();++it)
        if(files[it.key()]!=it.value())return base;
    auto binding=base;
    binding["scripts_root"]=canonicalAllowed(app+"/scan-packages/"+receipt["package"].toString(),{app+"/scan-packages"});
    binding["script_sha256"]=hashes;
    binding["scan_uv_fallback"]="scan-smart32-v1";
    if(receipt["uv_overlap_repair"]=="scan-split-overlap-v1")
        binding["scan_uv_overlap_repair"]=receipt["uv_overlap_repair"];
    return binding;
}

void performModelJob(const QString &project, const QJsonObject &job, const QJsonObject &config,
    const std::shared_ptr<ProcessTree> &tree, JobOutcome &outcome) {
    Database database(project+"/obliqforge.sqlite");
    const QString id=job["job_id"].toString(),jobDir=project+"/jobs/"+id;
    const auto params=job["params"].toObject();
    const bool external=job["type"]=="optimize_game_asset";
    auto acquisition=params;
    const QString mode=acquisition.take("mesh_profile").toString();
    const int limit=acquisition.take("triangle_limit").toInt();
    const int resolution=acquisition.take("texture_size").toInt(mode=="quality"?4096:mode=="game"?1024:2048);
    check(QStringList{"balanced","quality","game"}.contains(mode),"Invalid scan mesh profile");
    const auto photos=job["scan_photos"].toObject();
    const auto profile=job["profile_binding"].toObject();
    const auto key=jsonHash({{"policy","overlapping-scan-source/v1"},{"params",acquisition},{"photos",photos},
        {"profile_sha256",profile["sha256"]},{"validator_sha256",job["scan_validator_sha256"]}});
    QJsonObject report{{"policy","scan-asset/v1"},{"mesh_profile",mode},{"texture_size",resolution},
        {"scan_master_key",key},{"photo_count",photos.size()},{"stages",QJsonArray{}},{"state","running"}};
    if(external) {
        report["policy"]="external-static-game-asset/v1";
        report.remove("scan_master_key");
        report.remove("photo_count");
        report["input"] = QJsonObject{{"artifact_id",params["source_artifact_id"]},{"manifest_sha256",params["source_manifest_sha256"]}};
        report["material_scope"]="Baked source color and tangent normal plus generated AO; one opaque material with uniform roughness and metallic";
    }
    auto save=[&]{durableWriteJson(jobDir+(external?"/game-asset-report.json":"/scan-model-report.json"),report);};
    auto progress=[&](const QString &stage,const QString &child=QString()) {
        auto parent=getJob(database.db,id);
        check(!tree->cancelled()&&parent["state"]!="cancel_requested","Scan workflow cancelled");
        parent["progress"]=QJsonObject{{"stage",stage},{"current_child_job",child},{"percent",QJsonValue::Null}};
        storeJob(database.db,parent);
    };
    auto binding=job["processing_binding"].toObject();
    auto run=[&](const QString &op,const QJsonObject &inputs,QJsonObject child) {
        const QString childId=uuid();
        child["job_id"]=childId;child["project_id"]=job["project_id"];child["parent_job_id"]=id;
        child["type"]=op;child["kind"]=op;child["state"]="running";child["created_utc"]=nowUtc();
        child["started_utc"]=nowUtc();child["updated_utc"]=nowUtc();child["params"]=inputs;
        child["resume_from"]=priorChild(database.db,job["resume_from"].toString(),op,inputs);
        if(op!="reconstruct")child["processing_binding"]=binding;
        progress(op,childId);storeJob(database.db,child);
        QJsonObject row{{"stage",op},{"job_id",childId},{"state","running"},{"started_utc",nowUtc()}};
        auto rows=report["stages"].toArray();rows.append(row);report["stages"]=rows;save();
        QElapsedTimer timer;timer.start();
        const auto result=performJob(project,child,config,tree);
        auto stored=getJob(database.db,childId);stored["state"]=result.state;stored["result"]=result.result;
        const QString finished=nowUtc();stored["updated_utc"]=finished;stored["finished_utc"]=finished;
        if(!result.error.isEmpty())stored["error"]=result.error;
        const auto failure=result.result["failure"].toObject();
        if(!failure.isEmpty())stored["error_code"]=failure["code"];
        storeJob(database.db,stored);
        row["state"]=result.state;row["elapsed_ms"]=timer.elapsed();row["result"]=result.result;
        if(!result.error.isEmpty())row["error"]=result.error;
        rows.replace(rows.size()-1,row);report["stages"]=rows;save();
        if(result.state!="succeeded"&&!failure.isEmpty())throw PipelineFailure(failure["code"].toString(),op+": "+result.error);
        check(result.state=="succeeded",op+": "+result.error);
        return registeredArtifact(project,result.result["artifact_id"].toString());
    };
    auto stage=[&](const QString &op,const QJsonObject &source,const QJsonObject &options) {
        return run(op,{{"source_artifact_id",source["artifact_id"]},{"source_manifest_sha256",source["manifest_sha256"]},
            {"parameters",normalizeAssetParameters(op,options,true)}},{});
    };
    try {
        progress("verify_inputs");save();
        copyTree(binding["scripts_root"].toString(),jobDir+"/processing-scripts",binding["script_sha256"].toObject());
        binding["scripts_root"]=jobDir+"/processing-scripts";
        QJsonObject master;
        if(external) {
            master=registeredArtifact(project,params["source_artifact_id"].toString());
            check(master["manifest_sha256"]==params["source_manifest_sha256"] &&
                master["manifest"].toObject()["method"]=="external_mesh","PINNED_MODEL_CHANGED");
            report["master_reused"]=true;
        } else {
            check(photos.size()>=3,"Missing pinned scan photos");
            check(config["validator_sha256"]==job["scan_validator_sha256"],"Pinned scan validator changed");
            for(auto it=photos.begin();it!=photos.end();++it) {
                check(!tree->cancelled(),"Scan workflow cancelled");
                check(sha256(canonicalAllowed(project+"/"+it.value().toString(),{project+"/photos"}))==it.key(),"PINNED_PHOTO_CHANGED");
            }
            const auto mask=acquisition.value("photo_mask_inputs").toObject().value("mask_set").toObject();
            if(!mask.isEmpty()) {
                const auto item=registeredArtifact(project,mask["artifact_id"].toString());
                check(item["manifest_sha256"]==mask["manifest_sha256"],"PINNED_MASK_SET_CHANGED");
            }
            master=findScanMaster(database.db,project,id,key,photos,acquisition,profile,job["scan_validator_sha256"]);
            const bool reused=!master.isEmpty();
            if(!reused) {
                QJsonObject child{{"profile_binding",profile},{"profile_detail",job["profile_detail"]},{"roi_policy",job["roi_policy"]},
                    {"scan_photos",photos},{"scan_master_key",key}};
                master=run("reconstruct",acquisition,child);
                check(master["manifest"].toObject()["scan_master_key"]==key,"Scan source identity mismatch");
            }
            report["requested_acquisition_profile_sha256"]=profile["sha256"];
            report["original_acquisition_profile_sha256"]=master["manifest"].toObject().value("profile_sha256");
            report["master_reused"]=reused;
        }
        report["master_artifact_id"]=master["artifact_id"];save();
        const auto prepared=stage("prepare_mesh",master,{{"recipe",QJsonObject{}}});
        const int sourceCount=processingResult(prepared)["statistics"].toObject()["triangles"].toInt();
        check(sourceCount>0,"Empty prepared mesh");
        const int ceiling=limit?std::min(limit,sourceCount):sourceCount;
        int target=sourceCount;
        if(mode!="quality") {
            const double ratio=mode=="game"?.15:.45;
            const int preferredMax=mode=="game"?25000:100000;
            target=std::clamp(int(sourceCount*ratio),500,preferredMax);
        }
        target=std::min(target,ceiling);
        QJsonObject optimized;
        int capCorrections=0;
        auto optimize=[&] {
            for(;;) {
                optimized=stage("optimize_mesh",prepared,{{"triangle_budget",target}});
                const auto result=processingResult(optimized);
                const auto metrics=result["optimization"].toObject();
                const int actual=result["statistics"].toObject()["triangles"].toInt();
                check(actual>0,"Optimization produced an empty mesh");
                const auto before=metrics["before"].toObject(),after=metrics["after"].toObject();
                const bool topologyPreserved=(!external||after["boundary_edges"].toInt()<=before["boundary_edges"].toInt())
                    &&after["nonmanifold_edges"].toInt()<=before["nonmanifold_edges"].toInt()
                    &&after["inconsistent_oriented_shared_edges"].toInt()<=before["inconsistent_oriented_shared_edges"].toInt();
                const bool accurate=target==sourceCount||metrics["surface_error"].toObject()["passed"].toBool();
                QJsonArray trials=report["optimization_trials"].toArray();
                trials.append(QJsonObject{{"target",target},{"actual",actual},{"surface_passed",accurate},
                    {"edge_topology_preserved",topologyPreserved},{"artifact_id",optimized["artifact_id"]}});
                report["optimization_trials"]=trials;save();
                if(limit&&actual>limit) {
                    check(target>1&&capCorrections++<2,"Optimization cannot meet the explicit triangle limit");
                    target=std::max(1,target-(actual-limit)-2);
                    continue;
                }
                if(external&&mode=="quality"&&target<ceiling)
                    check(accurate&&topologyPreserved,"The Quality preset could not preserve the surface at the fallback budget");
                if((accurate&&topologyPreserved)||target==ceiling||capCorrections)return;
                target=int(std::min<qint64>(ceiling,qint64(target)*2));
            }
        };
        const int padding=std::max(4,resolution/256);
        QJsonObject uv;
        QJsonObject uvOptions{{"resolution",resolution},{"padding_px",padding},{"uv_profile","legacy-smart66-v1"}};
        QStringList uvProfiles{"legacy-smart66-v1"};
        if(binding["scan_uv_fallback"]=="scan-smart32-v1")uvProfiles.append("scan-smart32-v1");
        if(binding["scan_uv_overlap_repair"]=="scan-split-overlap-v1")uvProfiles.append("scan-split-overlap-v1");
        for(int budgetRetries=0;uv.isEmpty();++budgetRetries) {
            optimize();
            for(const auto &profile:uvProfiles) {
                uvOptions["uv_profile"]=profile;
                try {
                    uv=stage("unwrap_uv",optimized,uvOptions);
                    break;
                } catch(const PipelineFailure &failure) {
                    const bool badBasis=external&&QStringList{"UV_INVALID_TANGENT_FRAME","UV_ZERO_AREA"}.contains(failure.code);
                    const bool badPadding=external&&failure.code=="UV_ISLAND_PADDING";
                    if((failure.code!="UV_OVERLAP"&&!badBasis&&!badPadding)||tree->cancelled())throw;
                    if(!report.contains("uv_fallback_reason"))report["uv_fallback_reason"]=failure.code;
                    if(profile==uvProfiles.last()) {
                        if(!badBasis||capCorrections||budgetRetries>=2)throw;
                        // Quality starts with the full mesh and can reduce it to remove unstable triangles.
                        // The reducing presets instead retain additional geometry on later attempts.
                        const int next=mode=="quality"?std::min(target-1,int(sourceCount*(budgetRetries==0?.85:.65)))
                            :int(std::min<qint64>(ceiling,qint64(target)*2));
                        if(next<1||next==target)throw;
                        auto changes=report["uv_budget_changes"].toArray();
                        changes.append(QJsonObject{{"rejected_target",target},{"next_target",next},{"reason",failure.code}});
                        report["uv_budget_changes"]=changes;
                        target=next;
                    }
                    save();
                }
            }
        }
        const auto device=external?params["bake_device"].toString():QStringLiteral("gpu_preferred");
        const auto bake=stage("bake_textures",uv,{{"resolution",resolution},{"padding_px",padding},
            {"device_policy",device},{"allow_cpu_fallback",device=="gpu_preferred"}});
        const auto asset=stage("export_asset",bake,{{"format","both"},{"allow_unknown_scale",true},{"scale",1}});
        const auto manifest=asset["manifest"].toObject();
        check(manifest["kind"]=="asset_export"&&manifest["validation"].toObject()["status"]=="passed","Independent export verification failed");
        outcome.result={{"artifact_id",asset["artifact_id"]},{"kind","asset_export"},{"master_artifact_id",master["artifact_id"]},
            {"master_reused",report["master_reused"]},{"mesh_profile",mode},{"quality_status",manifest["quality_status"]},{"texture_size",resolution},
            {"source_triangles",sourceCount},{"actual_triangles",processingResult(optimized)["statistics"].toObject()["triangles"]}};
        query(database.db,"BEGIN IMMEDIATE");
        try {
            auto parent=getJob(database.db,id);
            check(!tree->cancelled()&&parent["state"]!="cancel_requested","Scan workflow cancelled");
            parent["state"]="succeeded";parent["artifact_id"]=asset["artifact_id"];parent["result"]=outcome.result;
            parent["progress"]=QJsonObject{{"stage","completed"},{"percent",100}};
            parent["updated_utc"]=nowUtc();storeJob(database.db,parent);
            event(database.db,"job.succeeded",id,outcome.result);check(database.db.commit(),"Cannot commit scan workflow");
        } catch(...) {database.db.rollback();throw;}
        report["result"]=outcome.result;report["state"]="completed";
    } catch(const std::exception &e) {
        report["state"]=tree->cancelled()?"cancelled":"failed";report["error"]=QString::fromUtf8(e.what());save();throw;
    }
    save();
}
