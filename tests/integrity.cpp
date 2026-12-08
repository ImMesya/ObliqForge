#include "../src/runtime/storage.h"
#include <QImage>
#include <windows.h>

namespace {
void put(const QString &path,const QByteArray &bytes) {
    QFile file(path);check(file.open(QIODevice::WriteOnly),"Cannot create test payload");
    check(file.write(bytes)==bytes.size() && file.flush(),"Cannot finish test payload");
    file.close();check(file.error()==QFileDevice::NoError,"Cannot close test payload");
}
}
int main(int argc,char **argv) {
    QCoreApplication app(argc,argv);
    try {
        check(app.arguments().size()==2,"Usage: integrity-test NEW_DIRECTORY");
        const auto root=QFileInfo(app.arguments()[1]).absoluteFilePath();
        check(!QFileInfo::exists(root) && QDir().mkpath(root+"/source"),"Test directory must be new");
        const auto source=root+"/source";
        put(source+"/master.obj","mtllib master.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nusemtl diffuse\nf 1/1 2/2 3/3\n");
        put(source+"/master.mtl","newmtl diffuse\nd 1\nmap_Kd atlas.png\n");
        QImage atlas(4,4,QImage::Format_RGB32);atlas.fill(Qt::red);check(atlas.save(source+"/atlas.png"),"Cannot save fixture map");
        const auto files=treeHashes(source);QJsonArray results;
        Database database(root+"/app.sqlite");initializeProject(database.db,uuid());
        auto journal=query(database.db,"PRAGMA journal_mode"),sync=query(database.db,"PRAGMA synchronous");
        check(journal.next() && journal.value(0).toString()=="wal" && sync.next() && sync.value(0).toInt()==2,
            "Pinned database durability settings changed");
        for(const QString scenario:{"intact","one-byte","truncated","missing-map","missing-directory","rewritten-manifest","publishing"}) {
            const auto artifactId=uuid(),pending=root+"/.pending-"+artifactId,final=root+"/"+artifactId;
            int callbacks=0;const auto copy=copyTree(source,pending,files,[&](qsizetype done,qsizetype total,const QString &){
                check(done>0 && done<=total,"Invalid copy progress");++callbacks;
            });
            check(callbacks==files.size() && copy["file_count"].toInt()==files.size(),"Copy progress incomplete");
            QJsonObject manifest{{"schema_version",1},{"artifact_id",artifactId},{"kind","master"},{"files",files},
                {"file_sizes",copy["file_sizes"]},{"validation",QJsonObject{{"status","passed"}}}};
            const auto metadata=durableWriteJson(pending+"/manifest.json",manifest);
            check(metadata["flush_checked"].toBool() && metadata["close_checked"].toBool() && !metadata["direct_write_fallback"].toBool(),
                "Durable metadata receipt missing checked boundaries");
            QJsonObject receipt{{"artifact_id",artifactId},{"manifest_sha256",sha256(pending+"/manifest.json")},
                {"inventory",QJsonObject{{"files",files},{"file_sizes",copy["file_sizes"]}}}};
            query(database.db,"INSERT INTO artifacts VALUES(?,?,?)",{artifactId,"ready",jsonText(receipt)});
            const auto move=renameDirectorySameVolume(pending,final);
            check(!move["copy_fallback"].toBool(),"Directory rename used copy fallback");
            if(scenario=="one-byte") {
                QFile f(final+"/master.obj");check(f.open(QIODevice::ReadWrite),"Cannot mutate test copy");
                check(f.seek(0) && f.write("#",1)==1,"Cannot flip test byte");f.close();
            } else if(scenario=="truncated") {
                QFile f(final+"/master.obj");check(f.open(QIODevice::ReadWrite) && f.resize(8),"Cannot truncate test copy");f.close();
            } else if(scenario=="missing-map")check(QFile::remove(final+"/atlas.png"),"Cannot remove private test map");
            else if(scenario=="missing-directory")renameDirectorySameVolume(final,root+"/missing-preserved-"+artifactId);
            else if(scenario=="rewritten-manifest") {
                put(final+"/master.obj","different valid-looking payload\n");
                auto changed=files;changed["master.obj"]=sha256(final+"/master.obj");manifest["files"]=changed;
                durableWriteJson(final+"/manifest.json",manifest);
            }
            auto stored=query(database.db,"SELECT data FROM artifacts WHERE id=?",{artifactId});check(stored.next(),"Receipt missing");
            qsizetype checked=0;
            auto result=inspectArtifactIntegrity(final,objectText(stored.value(0).toString()),scenario=="publishing"?"publishing":"ready",
                [&](qsizetype done,qsizetype total,const QString &){check(done<=total,"Invalid verification progress");checked=done;});
            const bool intact=scenario=="intact" || scenario=="publishing";
            check(result["state"].toString()==(intact?"passed":"corrupt"),"Wrong integrity classification: "+scenario);
            check(result["effective_usability"].toBool()==(scenario=="intact"),"Corrupt/unpublished data exposed usable");
            check(checked==files.size()+1,"Verification stopped before collecting full receipt inventory");
            if(scenario=="rewritten-manifest")check(!result["manifest_trusted"].toBool() && result["inventory_trusted"].toBool(),"Changed manifest became authority");
            if(scenario=="missing-map")check(result["missing_dependencies"].toArray().contains("atlas.png"),"Missing dependency not reported");
            if(scenario=="missing-directory")check(result["missing_dependencies"].toArray().size()==files.size()+1,
                "Missing whole directory did not return full missing inventory");
            results.append(QJsonObject{{"case",scenario},{"passed",true},{"copy",copy},{"manifest_write",metadata},{"rename",move},{"integrity",result}});
            if(scenario=="intact") {
                bool cancelled=false;
                try {inspectArtifactIntegrity(final,receipt,"ready",[](qsizetype,qsizetype,const QString &){throw std::runtime_error("test cancellation");});}
                catch(const std::exception &e){cancelled=QString::fromUtf8(e.what())=="test cancellation";}
                check(cancelled,"Cancellation was relabeled corruption");
                bool refused=false;try{renameDirectorySameVolume(source,final);}catch(...){refused=true;}
                check(refused && QFileInfo::exists(source+"/master.obj"),"Existing destination was replaced");
            }
        }
        // Qt can copy paths above MAX_PATH even when a raw Win32 reopen cannot.
        // Exercise all checked boundaries on the same long publication path.
        const auto longParent=root+"/long-path/"+QString(90,'a')+"/"+QString(90,'b')+"/"+QString(90,'c');
        check(QDir().mkpath(longParent),"Cannot create long-path fixture parent");
        const auto longId=uuid(),longPending=longParent+"/.pending-"+longId,longFinal=longParent+"/"+longId;
        check(longPending.size()>MAX_PATH && longFinal.size()>MAX_PATH,"Long-path test did not exceed MAX_PATH");
        const auto longCopy=copyTree(source,longPending,files);
        const auto longWrite=durableWriteJson(longPending+"/manifest.json",{{"schema_version",1},{"artifact_id",longId},
            {"kind","master"},{"files",files},{"file_sizes",longCopy["file_sizes"]},
            {"validation",QJsonObject{{"status","passed"}}}});
        const QJsonObject longReceipt{{"artifact_id",longId},{"manifest_sha256",sha256(longPending+"/manifest.json")},
            {"inventory",QJsonObject{{"files",files},{"file_sizes",longCopy["file_sizes"]}}}};
        const auto longMove=renameDirectorySameVolume(longPending,longFinal);
        const auto longIntegrity=inspectArtifactIntegrity(longFinal,longReceipt,"ready");
        check(longIntegrity["effective_usability"].toBool() && !QFileInfo::exists(longPending),
            "Long-path checked publication failed");
        results.append(QJsonObject{{"case","long-path-publication"},{"passed",true},
            {"directory_characters",longFinal.size()},{"copy",longCopy},{"manifest_write",longWrite},
            {"rename",longMove},{"integrity",longIntegrity}});
        bool failedCopy=false;
        auto wrong=files;wrong["master.obj"]=QString(64,'0');
        try {copyTree(source,root+"/bad-snapshot",wrong);}catch(...){failedCopy=true;}
        check(failedCopy,"Snapshot copy accepted wrong pinned hash");
        bool cancelledCopy=false;
        try {copyTree(source,root+"/partial-snapshot",files,[](qsizetype,qsizetype,const QString &){throw std::runtime_error("copy interrupted");});}
        catch(const std::exception &e){cancelledCopy=QString::fromUtf8(e.what())=="copy interrupted";}
        check(cancelledCopy && QFileInfo::exists(root+"/partial-snapshot"),"Incomplete snapshot evidence lost");
        HANDLE readOnly=CreateFileW(reinterpret_cast<LPCWSTR>((source+"/master.obj").utf16()),GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr);
        check(readOnly!=INVALID_HANDLE_VALUE,"Cannot open read-only control handle");
        const BOOL flushed=FlushFileBuffers(readOnly);const DWORD error=flushed?0:GetLastError();CloseHandle(readOnly);
        check(!flushed,"Read-only FlushFileBuffers unexpectedly qualified");
        const auto checkedFlush=flushFileDurable(source+"/master.obj");
        durableWriteJson(root+"/report.json",{{"state","passed"},{"scope","Private native integrity/copy/flush/rename fixtures; no Blender or physical power-loss claim"},
            {"cases",results},{"sqlite",QJsonObject{{"journal_mode","wal"},{"synchronous",2}}},
            {"read_only_flush_error",qint64(error)},{"checked_flush",checkedFlush},{"snapshot_hash_rejection",true},
            {"cancelled_inspection_propagates",true},{"cancelled_copy_preserved",true},{"physical_power_loss","unverified"}});
        QTextStream(stdout)<<root+"/report.json\n";return 0;
    } catch(const std::exception &e){QTextStream(stderr)<<e.what()<<'\n';return 1;}
}
