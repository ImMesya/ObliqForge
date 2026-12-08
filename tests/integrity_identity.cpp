#include "../src/runtime/artifact_integrity.h"

int main(int argc,char **argv) {
    QCoreApplication app(argc,argv);
    try {
        check(app.arguments().size()==2,"Usage: integrity-identity-test NEW_DIRECTORY");
        const auto root=QFileInfo(app.arguments()[1]).absoluteFilePath();
        check(!QFileInfo::exists(root)&&QDir().mkpath(root),"Identity test root must be new");
        QJsonArray results;
        for(const QString scenario:{"matched-receipt","wrong-artifact-row","wrong-job-receipt","legacy-no-job-receipt"}) {
            const auto project=root+"/"+scenario,projectId=uuid(),artifactId=uuid(),jobId=uuid();
            const auto rowId=scenario=="wrong-artifact-row"?uuid():artifactId;
            const auto directory=project+"/artifacts/"+artifactId;
            check(QDir().mkpath(directory),"Cannot create private identity fixture");
            writeJson(project+"/project.json",{{"schema_version",1},{"project_id",projectId}});
            {
                QFile file(directory+"/master.obj");
                const QByteArray payload="v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n";
                check(file.open(QIODevice::WriteOnly)&&file.write(payload)==payload.size()&&file.flush(),
                    "Cannot write private identity fixture payload");
                file.close();check(file.error()==QFileDevice::NoError,"Cannot close identity fixture payload");
            }
            const auto files=treeHashes(directory);
            const QJsonObject quality{{"status","quality_limited"},{"scope","Identity-only analytic fixture; no model qualification"}};
            const QJsonObject manifest{{"schema_version",1},{"kind","master"},{"artifact_id",artifactId},
                {"job_id",jobId},{"files",files},{"validation",QJsonObject{{"status","passed"}}},{"quality",quality}};
            durableWriteJson(directory+"/manifest.json",manifest);
            const auto manifestSha=sha256(directory+"/manifest.json");
            QJsonObject receipt{{"artifact_id",artifactId},{"directory",directory},{"manifest_sha256",manifestSha},
                {"quality",quality},{"inventory",QJsonObject{{"files",files}}}};
            if(scenario!="legacy-no-job-receipt")receipt["job_id"]=scenario=="wrong-job-receipt"?uuid():jobId;
            const QJsonObject originalJob{{"job_id",jobId},{"project_id",projectId},{"state","succeeded"},
                {"created_utc",nowUtc()},{"artifact_id",artifactId},{"result",QJsonObject{{"quality",quality}}}};
            Database database(project+"/obliqforge.sqlite");initializeProject(database.db,projectId);
            storeJob(database.db,originalJob);
            const auto originalReceipt=jsonText(receipt);
            query(database.db,"INSERT INTO artifacts VALUES(?,?,?)",{rowId,"ready",originalReceipt});

            const auto integrity=verifyRegisteredIntegrity(project,rowId,"native_identity_regression");
            const bool blocked=scenario=="wrong-artifact-row"||scenario=="wrong-job-receipt";
            check(integrity["state"]==(blocked?"corrupt":"passed"),"Wrong identity classification: "+scenario);
            check(integrity["artifact_id"]==rowId,"Integrity receipt attached to wrong row");
            check(integrity["effective_usability"].toBool()==!blocked,"Wrong artifact became usable");
            if(blocked) {
                bool rejected=false;
                try {verifiedArtifactDescriptor(project,rowId,"native_identity_open");}
                catch(const std::exception &error){rejected=QString::fromUtf8(error.what()).contains("ARTIFACT_INTEGRITY_BLOCKED");}
                check(rejected,"Wrong identity was accepted for opening/processing");
            } else {
                const auto descriptor=verifiedArtifactDescriptor(project,rowId,"native_identity_open");
                check(descriptor["artifact_id"]==artifactId&&descriptor["effective_usability"].toBool(),
                    "Valid or legacy identity was blocked");
            }
            auto row=query(database.db,"SELECT state,data FROM artifacts WHERE id=?",{rowId});
            check(row.next()&&row.value(0).toString()=="ready"&&row.value(1).toString()==originalReceipt,
                "Integrity check rewrote publication history or quality");
            row.finish();
            check(getJob(database.db,jobId)==originalJob,"Integrity check rewrote historical job");
            check(sha256(directory+"/manifest.json")==manifestSha,"Integrity check rewrote manifest");
            verifyTree(directory,files);
            const auto latest=latestArtifactIntegrity(database.db,rowId);
            check(latest["state"]==integrity["state"]&&latest["artifact_id"]==rowId,
                "Separate integrity receipt missing or stored under another identity");
            results.append(QJsonObject{{"case",scenario},{"state","passed"},{"row_id",rowId},
                {"manifest_artifact_id",artifactId},{"integrity",integrity},{"historical_data_unchanged",true}});
        }
        durableWriteJson(root+"/report.json",{{"state","passed"},{"cases",results},
            {"scope","Private row/receipt/manifest identity and legacy receipt regression; no Blender, worker or geometry qualification"}});
        QTextStream(stdout)<<root+"/report.json\n";return 0;
    } catch(const std::exception &error){QTextStream(stderr)<<error.what()<<'\n';return 1;}
}
