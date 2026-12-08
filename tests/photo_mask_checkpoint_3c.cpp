#include "../src/runtime/job_runner.h"

int main(int argc,char **argv) {
    QCoreApplication app(argc,argv);if(argc!=2)return 2;const auto root=QFileInfo(app.arguments()[1]).absoluteFilePath();QJsonArray cases;
    try {
        check(!QFileInfo::exists(root)&&QDir().mkpath(root),"Expected a new checkpoint test directory");
        const QMap<QString,QString> expectedErrors{
            {"source-corrupt","MASK_DEPTH_CHECKPOINT_SOURCE_CHANGED"},
            {"source-missing","Path does not exist"},
            {"audit-corrupt","MASK_DEPTH_CHECKPOINT_AUDIT_MISSING"},
            {"warp-changed","MASK_DEPTH_CHECKPOINT_BINDING_MISMATCH"},
            {"path-escape","MASK_DEPTH_CHECKPOINT_FILE_INVALID"},
            {"target-corrupt","MASK_DEPTH_CHECKPOINT_OUTPUT_CHANGED"},
            {"cancel-before-copy","Mask checkpoint recovery cancelled"}};
        for(const QString scenario:{"legacy-hydration","retained-without-original-workspace","source-corrupt","source-missing","audit-corrupt","warp-changed","path-escape","target-corrupt","cancel-before-copy"}) {
            const auto base=root+"/"+scenario,project=base+"/project",sourceId=uuid(),staging=base+"/staging",source=staging+"/"+sourceId+"/dense",target=base+"/restored",shared=base+"/prepare";
            QDir().mkpath(source);QDir().mkpath(target);QDir().mkpath(shared);QDir().mkpath(project+"/jobs/"+sourceId);
            auto bytes=[&](const QString &path,const QByteArray &value){QSaveFile out(path);check(out.open(QIODevice::WriteOnly)&&out.write(value)==value.size()&&out.commit(),"Fixture write failed");};
            bytes(source+"/depth0001.dmap","receipt-anchored-raw-depth-bytes");const auto hash=sha256(source+"/depth0001.dmap");const auto warp=QString(64,'a');
            writeJson(shared+"/report.json",{{"mask_warp",QJsonObject{{"mapping_report_sha256",warp}}}});
            writeJson(project+"/jobs/"+sourceId+"/workspace.json",{{"job_id",sourceId},{"path",staging+"/"+sourceId}});
            const QJsonObject audit{{"status","passed"},{"mask_warp_report_sha256",warp},{"depth_map_files",1},
                {"images",QJsonArray{QJsonObject{{"file",scenario=="path-escape"?"../escape.dmap":"depth0001.dmap"},{"sha256",hash}}}}};
            writeJson(target+"/mask-depth-report.json",audit);
            const QJsonObject cached{{"source_job_id",sourceId},{"report",QJsonObject{{"mask_depth",QJsonObject{{"status","passed"}}}}},
                {"files",QJsonObject{{"mask-depth-report.json",sha256(target+"/mask-depth-report.json")}}}};
            if(scenario=="source-corrupt")bytes(source+"/depth0001.dmap","changed");
            if(scenario=="source-missing"||scenario=="retained-without-original-workspace") {
                if(scenario=="retained-without-original-workspace")check(QFile::copy(source+"/depth0001.dmap",target+"/depth0001.dmap"),"Fixture copy failed");
                check(QFile::rename(source+"/depth0001.dmap",base+"/preserved-source.dmap"),"Cannot preserve deliberately unavailable fixture");
            }
            if(scenario=="audit-corrupt")writeJson(target+"/mask-depth-report.json",{{"status","passed"}});
            if(scenario=="warp-changed")writeJson(shared+"/report.json",{{"mask_warp",QJsonObject{{"mapping_report_sha256",QString(64,'b')}}}});
            if(scenario=="target-corrupt")bytes(target+"/depth0001.dmap","wrong-target");
            auto tree=std::make_shared<ProcessTree>();if(scenario=="cancel-before-copy")tree->requestCancel();
            bool rejected=false;QJsonObject result;
            try {result=restoreMaskDepthEvidence(project,cached,target,shared,{{"staging_root",staging}},tree);}
            catch(const std::exception &error){rejected=true;result["error"]=QString::fromUtf8(error.what());}
            const bool positive=scenario=="legacy-hydration"||scenario=="retained-without-original-workspace";
            check(rejected!=positive,"Unexpected mask checkpoint recovery result: "+scenario);
            if(positive){check(sha256(target+"/depth0001.dmap")==hash,"Recovered bytes differ");check(result["restored_from_original_workspace"].toInt()==(scenario=="legacy-hydration"?1:0),"Wrong recovery provenance");}
            else check(result["error"].toString()==expectedErrors.value(scenario),"Unexpected rejection reason: "+scenario+": "+result["error"].toString());
            cases.append(QJsonObject{{"case",scenario},{"status","passed"},{"result",result}});
        }
        for(const QString scenario:{"writer-masked-dense","writer-unmasked-dense","writer-masked-prepare"}) {
            const auto base=root+"/"+scenario,project=base+"/project",sourceId=uuid(),staging=base+"/staging";
            const auto source=staging+"/"+sourceId+"/dense",jobDirectory=project+"/jobs/"+sourceId;
            const auto target=base+"/restored",shared=base+"/prepare";
            check(QDir().mkpath(source)&&QDir().mkpath(jobDirectory)&&QDir().mkpath(shared),"Cannot create writer fixture");
            auto bytes=[&](const QString &path,const QByteArray &value){QSaveFile out(path);check(out.open(QIODevice::WriteOnly)&&out.write(value)==value.size()&&out.commit(),"Fixture write failed");};
            bytes(source+"/depth0001.dmap","retained-depth-payload");bytes(source+"/scene.mvs","ordinary-checkpoint-payload");
            const auto depthHash=sha256(source+"/depth0001.dmap"),sceneHash=sha256(source+"/scene.mvs"),warp=QString(64,'c');
            const QJsonObject audit{{"status","passed"},{"mask_warp_report_sha256",warp},{"depth_map_files",1},
                {"images",QJsonArray{QJsonObject{{"file","depth0001.dmap"},{"sha256",depthHash}}}}};
            writeJson(source+"/mask-depth-report.json",audit);
            writeJson(shared+"/report.json",{{"mask_warp",QJsonObject{{"mapping_report_sha256",warp}}}});
            writeJson(jobDirectory+"/workspace.json",{{"job_id",sourceId},{"path",staging+"/"+sourceId}});
            const bool masked=scenario!="writer-unmasked-dense",retain=scenario=="writer-masked-dense";
            const QString phase=scenario=="writer-masked-prepare"?"prepare":"dense";
            const QString stage=phase=="dense"?"densify":"undistort";
            QJsonObject params;if(masked)params["photo_mask_inputs"]=QJsonObject{{"fixture",true}};
            const QJsonObject job{{"job_id",sourceId},{"params",params}};
            const QJsonObject report{{"mask_depth",QJsonObject{{"status","passed"}}},
                {"stages",QJsonArray{QJsonObject{{"stage",stage},{"state","completed"}}}}};
            writeJson(source+"/report.json",report);
            const auto tree=std::make_shared<ProcessTree>();
            const auto checkpoint=writeRunCheckpoint(source,jobDirectory,phase,"fixture-key",job,stage,report,tree);
            const auto snapshot=readJson(checkpoint+"/snapshot.json"),files=snapshot["files"].toObject();
            verifyTree(checkpoint+"/data",files);
            check(snapshot["photo_mask_depth_files_retained"].toBool()==retain,"Wrong retention policy");
            check(files.contains("depth0001.dmap")==retain&&QFileInfo::exists(checkpoint+"/data/depth0001.dmap")==retain,"Wrong written depth inventory");
            check(!files.contains("report.json")&&!QFileInfo::exists(checkpoint+"/data/report.json"),"Mutable report copied into checkpoint");
            check(files["scene.mvs"]==sceneHash&&sha256(source+"/depth0001.dmap")==depthHash,"Ordinary checkpoint payload or original depth changed");
            QJsonObject result{{"retained_depth",retain},{"checkpoint",checkpoint},{"files",files}};
            if(retain) {
                copyTree(checkpoint+"/data",target,files);
                check(QDir().rename(staging+"/"+sourceId,base+"/preserved-workspace"),"Cannot preserve and detach original fixture workspace");
                check(!QFileInfo::exists(staging+"/"+sourceId),"Original fixture workspace still exists");
                const auto recovered=restoreMaskDepthEvidence(project,snapshot,target,shared,{{"staging_root",staging}},tree);
                check(recovered["checked_maps"].toInt()==1&&recovered["restored_from_original_workspace"].toInt()==0,
                    "New checkpoint incorrectly depended on original workspace");
                check(sha256(target+"/depth0001.dmap")==depthHash,"Retained checkpoint depth changed");
                result["recovery"]=recovered;
            }
            cases.append(QJsonObject{{"case",scenario},{"status","passed"},{"result",result}});
        }
        writeJson(root+"/report.json",{{"state","passed"},{"cases",cases},{"scope","Exact production checkpoint writer retention and receipt-anchored mask depth recovery; raw depth parsing is separately qualified"}});return 0;
    }catch(const std::exception &error){writeJson(root+"/report.json",{{"state","failed"},{"cases",cases},{"error",QString::fromUtf8(error.what())}});return 1;}
}
