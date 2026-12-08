#include "artifact_integrity.h"

namespace {
void integrityTable(QSqlDatabase db) {
    query(db,"CREATE TABLE IF NOT EXISTS artifact_integrity(artifact_id TEXT PRIMARY KEY,checked_utc TEXT NOT NULL,data TEXT NOT NULL)");
}
}
QJsonObject latestArtifactIntegrity(QSqlDatabase db,const QString &artifactId) {
    integrityTable(db);
    auto q=query(db,"SELECT data FROM artifact_integrity WHERE artifact_id=?",{artifactId});
    return q.next()?objectText(q.value(0).toString()):QJsonObject{{"state","not_checked"}};
}
void recordArtifactIntegrity(QSqlDatabase db,const QJsonObject &report,const QString &jobId) {
    integrityTable(db);
    check(db.transaction(),"Cannot begin integrity receipt transaction");
    try {
        query(db,"INSERT INTO artifact_integrity VALUES(?,?,?) ON CONFLICT(artifact_id) DO UPDATE SET checked_utc=excluded.checked_utc,data=excluded.data",
            {report["artifact_id"].toString(),report["timestamp_utc"].toString(),jsonText(report)});
        event(db,"artifact.integrity_checked",jobId,report);
        check(db.commit(),"Cannot commit integrity receipt");
    }catch(...){db.rollback();throw;}
}
QJsonObject verifyRegisteredIntegrity(const QString &project,const QString &artifactId,
    const QString &purpose,const IntegrityProgress &progress) {
    check(!QUuid(artifactId).isNull(),"Invalid artifact_id");
    Database database(project+"/obliqforge.sqlite");
    auto q=query(database.db,"SELECT state,data FROM artifacts WHERE id=?",{artifactId});
    check(q.next(),"Artifact is not registered");
    const auto state=q.value(0).toString();
    const auto entry=objectText(q.value(1).toString());
    q.finish();
    QString directory;
    try {
        check(entry["artifact_id"].toString()==artifactId,"Publication receipt identity differs from registered artifact row");
        directory=canonicalAllowed(entry["directory"].toString(),{project},false);
    }
    catch(const std::exception &error) {
        QJsonObject blocked{{"artifact_id",artifactId},{"project_id",readJson(project+"/project.json")["project_id"]},
            {"state","corrupt"},{"effective_usability",false},{"timestamp_utc",nowUtc()},
            {"scope","registered_receipt_identity_and_containment"},{"purpose",purpose},{"original_publication_state",state},
            {"issues",QJsonArray{QJsonObject{{"path",entry["directory"]},{"error",QString::fromUtf8(error.what())}}}},
            {"checked_files",QJsonArray{}},{"checked_file_count",0}};
        recordArtifactIntegrity(database.db,blocked,entry["job_id"].toString());
        return blocked;
    }
    auto report=inspectArtifactIntegrity(directory,entry,state,progress);
    report["artifact_id"]=artifactId;report["project_id"]=readJson(project+"/project.json")["project_id"];
    report["purpose"]=purpose;
    recordArtifactIntegrity(database.db,report,entry["job_id"].toString());
    return report;
}
QJsonObject verifiedArtifactDescriptor(const QString &project,const QString &artifactId,const QString &purpose) {
    const auto report=verifyRegisteredIntegrity(project,artifactId,purpose);
    check(report["effective_usability"].toBool(),"ARTIFACT_INTEGRITY_BLOCKED: "+artifactId+"; inspect verify_artifact / list_artifacts integrity receipt");
    Database database(project+"/obliqforge.sqlite");
    auto q=query(database.db,"SELECT data FROM artifacts WHERE id=?",{artifactId});
    check(q.next(),"Artifact registration disappeared");
    const auto entry=objectText(q.value(0).toString());
    q.finish();
    const auto directory=canonicalAllowed(entry["directory"].toString(),{project});
    check(sha256(directory+"/manifest.json")==entry["manifest_sha256"].toString(),"Artifact manifest changed during verification");
    auto descriptor=artifactDescriptor(readJson(project+"/project.json")["project_id"].toString(),directory,false);
    check(descriptor["artifact_id"]==artifactId,"Artifact identity mismatch");
    descriptor["integrity"]=report;descriptor["effective_usability"]=true;
    return descriptor;
}
void publicationFaultPoint(const QJsonObject &config,const QString &project,const QString &jobId,const QString &point) {
    const auto hook=config["test_publication_hook"].toObject();
    if(hook.isEmpty()||hook["point"]!=point||hook["project_id"]!=readJson(project+"/project.json")["project_id"])return;
    // Local test configuration only. No API can supply a hook or executable.
    check(hook["enabled"].toBool(),"Disabled publication fault hook");
    durableWriteJson(project+"/jobs/"+jobId+"/publication-pause.json",{{"point",point},{"job_id",jobId},
        {"pid",QCoreApplication::applicationPid()},{"timestamp_utc",nowUtc()},{"scope","Owned test worker software-crash hook; no power-loss claim"}});
    QElapsedTimer timer;timer.start();
    while(timer.elapsed()<60000)QThread::msleep(20);
    throw std::runtime_error("Publication test hook timed out without owned-process interruption");
}
