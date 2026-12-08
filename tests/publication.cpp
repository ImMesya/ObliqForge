#include "../src/runtime/job_runner.h"
#include "../src/runtime/artifact_integrity.h"
#include <QImage>
#ifdef Q_OS_WIN
#include <qt_windows.h>
#include <thread>
#endif

int main(int argc,char **argv) {
    QCoreApplication app(argc,argv);
    try {
        check(app.arguments().size()==2,"Usage: publication-test NEW_DIRECTORY");
        const auto root=QFileInfo(app.arguments()[1]).absoluteFilePath();
        check(!QFileInfo::exists(root)&&QDir().mkpath(root),"Test root must be new");
        QJsonArray results;
#ifdef Q_OS_WIN
        {
            const auto pending=root+"/locked-pending", ready=root+"/locked-ready";
            check(QDir().mkpath(pending),"Cannot create the locked publication fixture");
            const auto file=pending+"/manifest.json";
            writeJson(file,{{"fixture","locked while publishing"}});
            const auto expected=sha256(file);
            const auto native=QDir::toNativeSeparators(file);
            const auto held=CreateFileW(reinterpret_cast<LPCWSTR>(native.utf16()),GENERIC_READ,
                FILE_SHARE_READ,nullptr,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,nullptr);
            check(held!=INVALID_HANDLE_VALUE,"Cannot open the publication fixture");
            const std::jthread unlock([held] { QThread::msleep(450); CloseHandle(held); });
            const auto rename=renameDirectorySameVolume(pending,ready);
            check(rename["rename_attempts"].toInt()>1 && !QFileInfo::exists(pending)
                && sha256(ready+"/manifest.json")==expected,"Locked publication did not recover with the same file");
            results.append(QJsonObject{{"case","transient_windows_file_lock"},{"passed",true}});
        }
#endif
        for(const QString scenario:{"orphan-pending","row-before-rename","renamed-before-commit",
                "cancel-before-commit","corrupt-ready","escaped-file","database-identity"}) {
            const auto project=root+"/"+scenario;
            QDir().mkpath(project+"/artifacts");
            const auto projectId=uuid(),jobId=uuid(),artifactId=uuid();
            writeJson(project+"/project.json",{{"schema_version",1},{"project_id",projectId}});
            Database database(project+"/obliqforge.sqlite");
            initializeProject(database.db,projectId);
            if(scenario=="database-identity") {
                bool rejected=false;
                try {initializeProject(database.db,uuid());}catch(...){rejected=true;}
                check(rejected,"Mismatched project/database IDs accepted");
                results.append(QJsonObject{{"case",scenario},{"passed",true}});
                continue;
            }
            const auto pending=project+"/artifacts/.pending-"+artifactId;
            const auto final=project+"/artifacts/"+artifactId;
            QDir().mkpath(pending);
            auto write=[&](const QString &name,const QByteArray &bytes) {
                QFile file(pending+"/"+name);check(file.open(QIODevice::WriteOnly)&&file.write(bytes)==bytes.size(),"Fixture write failed");
            };
            write("master.obj","mtllib master.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nusemtl diffuse\nf 1/1 2/2 3/3\n");
            write("master.mtl","newmtl diffuse\nd 1\nmap_Kd atlas.png\n");
            QImage atlas(4,4,QImage::Format_RGB32);atlas.fill(Qt::red);
            check(atlas.save(pending+"/atlas.png"),"Fixture atlas failed");
            auto files=treeHashes(pending);
            if(scenario=="escaped-file") files["../secret"]="invalid";
            const QJsonObject manifest{{"schema_version",1},{"kind","master"},{"artifact_id",artifactId},
                {"job_id",jobId},{"units","unknown"},{"files",files},
                {"validation",QJsonObject{{"status","passed"},{"purpose","journal-only fixture, no reconstruction claim"}}}};
            writeJson(pending+"/manifest.json",manifest);
            const auto signature=sha256(pending+"/manifest.json");
            QJsonObject job{{"job_id",jobId},{"project_id",projectId},{"created_utc",nowUtc()},
                {"state",scenario=="cancel-before-commit"?"cancel_requested":scenario=="corrupt-ready"?"succeeded":"running"}};
            storeJob(database.db,job);
            if(scenario!="orphan-pending") {
                QJsonObject entry{{"artifact_id",artifactId},{"job_id",jobId},{"pending",pending},
                    {"directory",final},{"manifest_sha256",signature}};
                query(database.db,"INSERT INTO artifacts VALUES(?,?,?)",
                    {artifactId,scenario=="corrupt-ready"?"ready":"publishing",jsonText(entry)});
            }
            if(scenario!="orphan-pending"&&scenario!="row-before-rename") check(QDir().rename(pending,final),"Fixture rename failed");
            if(scenario=="corrupt-ready") {
                QFile file(final+"/master.mtl");check(file.open(QIODevice::Append),"Corrupt fixture failed");
                file.write("map_Kd ../../outside.png\n");file.close();
            }
            recoverProject(project,database.db,{{"staging_root",root+"/empty-staging"}});
            const auto recovered=getJob(database.db,jobId);
            auto row=query(database.db,"SELECT state FROM artifacts WHERE id=?",{artifactId});
            const auto state=row.next()?row.value(0).toString():QString("absent");
            if(scenario=="renamed-before-commit") check(state=="ready"&&recovered["state"]=="succeeded","Complete publication not recovered");
            else if(scenario=="cancel-before-commit") check(state=="abandoned"&&recovered["state"]=="interrupted","Cancelled publication became successful");
            else if(scenario=="corrupt-ready") {
                check(state=="ready"&&recovered["state"]=="succeeded","Historical publication/job status was rewritten");
                const auto integrity=latestArtifactIntegrity(database.db,artifactId);
                check(integrity["state"]=="corrupt"&&!integrity["effective_usability"].toBool(),"Corrupt master was not separately blocked");
                check(sha256(final+"/manifest.json")==signature,"Historical manifest was rewritten");
                auto observations=query(database.db,"SELECT COUNT(*) FROM events WHERE type='artifact.integrity_checked' AND job_id=?",{jobId});
                check(observations.next()&&observations.value(0).toInt()>0,"Integrity observation event missing");
            }
            else if(scenario=="escaped-file"||scenario=="row-before-rename") check(state=="invalid"&&recovered["state"]=="interrupted","Invalid publication accepted");
            else check(state=="absent"&&recovered["state"]=="interrupted"&&QFileInfo::exists(pending),"Orphan staging was lost or published");
            results.append(QJsonObject{{"case",scenario},{"passed",true},{"artifact_state",state},{"job_state",recovered["state"]},
                {"integrity",scenario=="orphan-pending"?QJsonObject{}:latestArtifactIntegrity(database.db,artifactId)}});
        }
        writeJson(root+"/report.json",{{"state","passed"},{"scope","Publication and database fault injection only"},{"cases",results}});
        QTextStream(stdout)<<root+"/report.json\n";
        return 0;
    } catch(const std::exception &e) {QTextStream(stderr)<<e.what()<<'\n';return 1;}
}

