#include "storage.h"
namespace {
void validRelative(const QString &path) {
    check(!path.isEmpty() && !QDir::isAbsolutePath(path) && !path.contains('\\') && !path.contains(':') &&
          QDir::cleanPath(path) == path && path != "." && path != ".." && !path.startsWith("../"),
          "Invalid registered relative path: " + path);
}
bool validDigest(const QString &hash) {
    static const QRegularExpression pattern("^[0-9a-f]{64}$");
    return pattern.match(hash).hasMatch();
}
QString fileRole(const QString &path) {
    if (path == "manifest.json") return "manifest";
    if (path.startsWith("previews/")) return "preview";
    const auto suffix=QFileInfo(path).suffix().toLower();
    if (QStringList{"png","jpg","jpeg","exr"}.contains(suffix)) return "texture";
    if (QStringList{"obj","mtl","glb","blend","bin","npz"}.contains(suffix)) return "model_dependency";
    if (QStringList{"py","ps1"}.contains(suffix)) return "script";
    return "metadata";
}
}
QString uuid() { return QUuid::createUuid().toString(QUuid::WithoutBraces); }
QString jsonText(const QJsonObject &object) { return QString::fromUtf8(QJsonDocument(object).toJson(QJsonDocument::Compact)); }
QJsonObject objectText(const QString &text) {
    auto doc = QJsonDocument::fromJson(text.toUtf8());
    check(doc.isObject(), "Invalid persisted JSON");
    return doc.object();
}
QString jsonHash(const QJsonObject &object) {
    return QString::fromLatin1(QCryptographicHash::hash(jsonText(object).toUtf8(),QCryptographicHash::Sha256).toHex());
}
QSqlQuery query(QSqlDatabase db, const QString &sql, const QVariantList &values) {
    QSqlQuery q(db);
    check(q.prepare(sql), "Cannot prepare database operation: " + q.lastError().text());
    for (const auto &v : values) q.addBindValue(v);
    check(q.exec(), "Database operation failed: " + q.lastError().text());
    return q;
}
Database::Database(const QString &path) : name(uuid()) {
    rejectReparsePath(path);
    db = QSqlDatabase::addDatabase("QSQLITE",name);
    db.setDatabaseName(path);
    check(db.open(), "Cannot open app database: " + db.lastError().text());
    query(db,"PRAGMA journal_mode=WAL");
    query(db,"PRAGMA synchronous=FULL");
    query(db,"PRAGMA busy_timeout=5000");
    query(db,"PRAGMA foreign_keys=ON");
}
Database::~Database() {
    db.close();
    db = QSqlDatabase();
    QSqlDatabase::removeDatabase(name);
}
QJsonObject treeHashes(const QString &directory, bool checkpoint) {
    QJsonObject files;
    QDir base(directory);
    rejectReparsePath(directory);
    QDirIterator it(directory,QDir::Files | QDir::Dirs | QDir::NoDotAndDotDot,QDirIterator::Subdirectories);
    while (it.hasNext()) {
        const auto path = it.next();
        rejectReparsePath(path);
        if (!QFileInfo(path).isFile()) continue;
        auto relative = base.relativeFilePath(path);
        if (checkpoint && (relative.endsWith(".dmap") || relative == "report.json")) continue;
        files[relative] = sha256(path);
    }
    return files;
}
void verifyTree(const QString &directory, const QJsonObject &files) {
    check(!files.isEmpty(), "Empty artifact manifest");
    for (auto it = files.begin(); it != files.end(); ++it) {
        validRelative(it.key());
        check(validDigest(it.value().toString()), "Invalid expected SHA: " + it.key());
        auto path = canonicalAllowed(QDir(directory).filePath(it.key()),{directory});
        check(QFileInfo(path).isFile() && sha256(path) == it.value().toString(), "Artifact hash mismatch: " + it.key());
    }
}
QJsonObject copyTree(const QString &source, const QString &destination, const QJsonObject &files,
    const IntegrityProgress &progress) {
    check(!files.isEmpty(), "Cannot copy empty inventory");
    check(!QFileInfo::exists(destination), "Copy destination must be new");
    rejectReparsePath(destination);
    check(QDir().mkpath(destination), "Cannot create output directory");
    qint64 copyMs=0, flushMs=0, verifyMs=0, bytes=0; qsizetype done=0;
    QJsonObject sizes;
    for (auto it = files.begin(); it != files.end(); ++it) {
        validRelative(it.key());
        check(validDigest(it.value().toString()), "Invalid copy SHA: " + it.key());
        const auto input = canonicalAllowed(QDir(source).filePath(it.key()),{source});
        const auto target = QDir(destination).filePath(it.key());
        check(QDir().mkpath(QFileInfo(target).absolutePath()), "Cannot create output parent");
        rejectReparsePath(target);
        QElapsedTimer timer; timer.start();
        check(QFile::copy(input,target), "Cannot copy managed file: " + it.key());
        copyMs += timer.elapsed();
        const auto persistence=flushFileDurable(target);
        flushMs += persistence["flush_ms"].toInteger();
        sizes[it.key()]=persistence["bytes"]; bytes+=persistence["bytes"].toInteger();
        timer.restart();
        check(sha256(target) == it.value().toString(), "Copied file changed");
        verifyMs += timer.elapsed();
        if (progress) progress(++done,files.size(),it.key());
    }
    return {{"policy","verified-copy-checked-file-flush-v1"},{"copy_ms",copyMs},{"flush_ms",flushMs},
        {"verify_ms",verifyMs},{"bytes",bytes},{"file_count",files.size()},{"file_sizes",sizes},
        {"physical_power_loss","unverified"}};
}

QJsonObject inspectArtifactIntegrity(const QString &directory, const QJsonObject &publicationReceipt,
    const QString &publicationState, const IntegrityProgress &progress) {
    QElapsedTimer timer; timer.start();
    QJsonArray checked, issues, missing, corrupt;
    const auto expectedManifest=publicationReceipt["manifest_sha256"].toString();
    QJsonObject report{{"schema_version",1},{"scope","full_registered_artifact_inventory"},
        {"timestamp_utc",nowUtc()},{"artifact_id",publicationReceipt["artifact_id"]},
        {"original_publication_state",publicationState},{"expected_hash_source","original_database_publication_receipt"},
        {"quality_unchanged",true},{"physical_power_loss","unverified"}};
    QJsonObject manifestCheck{{"path","manifest.json"},{"role","manifest"},{"expected_sha256",expectedManifest},
        {"exists",QFileInfo(QDir(directory).filePath("manifest.json")).isFile()}};
    QJsonObject manifest;
    bool trusted=false;
    try {
        check(validDigest(expectedManifest),"Missing original manifest SHA receipt");
        const auto path=canonicalAllowed(QDir(directory).filePath("manifest.json"),{directory});
        QFile file(path); check(file.open(QIODevice::ReadOnly),"Manifest is missing or unreadable");
        check(file.size()>0 && file.size()<=64*1024*1024,"Invalid manifest size");
        const auto bytes=file.readAll(); check(file.error()==QFileDevice::NoError,"Manifest read failed");
        const auto actual=QString::fromLatin1(QCryptographicHash::hash(bytes,QCryptographicHash::Sha256).toHex());
        manifestCheck["actual_sha256"]=actual; manifestCheck["bytes"]=bytes.size();
        check(actual==expectedManifest,"Manifest differs from original publication receipt");
        QJsonParseError error; const auto doc=QJsonDocument::fromJson(bytes,&error);
        check(error.error==QJsonParseError::NoError && doc.isObject(),"Trusted manifest is not a JSON object");
        manifest=doc.object();
        check(manifest["artifact_id"]==publicationReceipt["artifact_id"],"Artifact identity differs from receipt");
        if(!publicationReceipt["job_id"].toString().isEmpty())
            check(manifest["job_id"]==publicationReceipt["job_id"],"Artifact job identity differs from publication receipt");
        check(manifest["schema_version"].toInt()==1 && !manifest["files"].toObject().isEmpty(),"Unsupported or empty manifest inventory");
        check(QStringList{"master","mesh_analysis","prepared_mesh","optimized_mesh","quad_mesh","uv_mesh","baked_mesh","asset_export","lod_set","photo_mask_set","fbx_asset","fbx_lod_set"}
            .contains(manifest["kind"].toString()),"Unsupported artifact kind");
        check(manifest["validation"].toObject()["status"]=="passed","Historical validation is not passed");
        manifestCheck["state"]="passed"; trusted=true;
    } catch (const std::exception &error) {
        manifestCheck["state"]="corrupt"; manifestCheck["error"]=QString::fromUtf8(error.what());
        issues.append(manifestCheck);
        if(manifestCheck["exists"].toBool())corrupt.append("manifest.json");else missing.append("manifest.json");
    }
    checked.append(manifestCheck); report["manifest"]=manifestCheck;
    qsizetype done=1;
    const auto receiptInventory=publicationReceipt["inventory"].toObject();
    const auto receiptFiles=receiptInventory["files"].toObject();
    const auto files=!receiptFiles.isEmpty()?receiptFiles:(trusted?manifest["files"].toObject():QJsonObject{});
    const auto sizes=!receiptFiles.isEmpty()?receiptInventory["file_sizes"].toObject():manifest["file_sizes"].toObject();
    if(trusted && !receiptFiles.isEmpty() && receiptFiles!=manifest["files"].toObject())
        issues.append(QJsonObject{{"path","inventory"},{"state","corrupt"},{"error","Receipt inventory differs from receipt-anchored manifest"}});
    report["inventory_source"]=!receiptFiles.isEmpty()?"original_database_publication_inventory":trusted?"receipt_anchored_manifest":"unavailable";
    if (progress) progress(done,files.size()+1,"manifest.json");
    if (!files.isEmpty()) {
        for (auto it=files.begin();it!=files.end();++it) {
            QJsonObject item{{"path",it.key()},{"role",fileRole(it.key())},{"expected_sha256",it.value()}};
            try {
                validRelative(it.key()); check(validDigest(it.value().toString()),"Invalid registered SHA");
                const auto declared=QDir(directory).filePath(it.key());
                rejectReparsePath(declared);
                item["exists"]=QFileInfo(declared).isFile();
                if(!item["exists"].toBool())missing.append(it.key());
                const auto path=canonicalAllowed(QDir(directory).filePath(it.key()),{directory});
                const QFileInfo info(path); check(info.isFile(),"Registered dependency is missing");
                item["bytes"]=info.size(); item["modified_utc"]=info.lastModified().toUTC().toString(Qt::ISODateWithMs);
                if (sizes.contains(it.key())) item["expected_bytes"]=sizes[it.key()];
                const auto actual=sha256(path); item["actual_sha256"]=actual;
                check(actual==it.value().toString(),"Registered dependency SHA mismatch");
                if(sizes.contains(it.key()))check(info.size()==sizes[it.key()].toInteger(),"Registered dependency size mismatch");
                item["state"]="passed";
            } catch (const std::exception &error) {
                item["state"]="corrupt"; item["error"]=QString::fromUtf8(error.what()); issues.append(item);
                if(item["exists"].toBool())corrupt.append(it.key());
            }
            checked.append(item); if(progress)progress(++done,files.size()+1,it.key());
        }
        try {
            // Semantic display dependencies must belong to the receipt-anchored inventory.
            const auto display=manifest["display"].toObject();
            QStringList required{manifest["kind"]=="master"?QString("master.obj"):display["obj"].toString()};
            for(const QString key:{"tangents"})if(!display[key].toString().isEmpty())required<<display[key].toString();
            const auto wire=display["native_wire"].toObject();if(!wire["path"].toString().isEmpty())required<<wire["path"].toString();
            const auto material=display["material"].toObject();
            for(const QString key:{"color","normal","ao","orm"})if(!material[key].toString().isEmpty())required<<material[key].toString();
            const auto kind=manifest["kind"].toString();
            if(kind=="fbx_asset"||kind=="fbx_lod_set") {
                for(const auto &value:display["materials"].toArray()) {
                    const auto row=value.toObject();for(const QString key:{"color","normal","ao","orm"})if(row[key].isString())required<<row[key].toString();
                }
                required<<"bundle.zip"<<"SHA256SUMS.json";
                if(kind=="fbx_asset")required<<"asset.fbx"<<"export.json"<<"materials.json"<<"viewer-manifest.json";
                else {
                    required<<"fbxlods.json"<<"README.md"<<"ATTRIBUTION.txt";
                    check(manifest["lods_path"]=="fbxlods.json","Invalid FBX LOD manifest reference");
                    const auto lods=readJson(canonicalAllowed(directory+"/fbxlods.json",{directory}));
                    check(lods==manifest["lods"].toObject()&&lods["schema_version"].toInt()==1&&lods["kind"]=="obliqforge_fbx_lod_set","FBX LOD manifest binding changed");
                    const auto levels=lods["levels"].toArray();check(levels.size()>=2&&levels.size()<=4,"Invalid FBX LOD count");int index=0;
                    for(const auto &v:levels) {
                        const auto level=v.toObject();check(level["index"].toInt(-1)==index&&level["original_index"].toInt(-1)==index,"FBX LOD original index changed");++index;
                        required<<level["paths"].toObject()["fbx"].toString()<<level["viewer_manifest"].toString();
                        check(files[level["viewer_manifest"].toString()]==level["viewer_manifest_sha256"],"FBX LOD viewer binding changed");
                        for(const auto &entry:level["files"].toArray()) {const auto f=entry.toObject();check(files[f["path"].toString()]==f["sha256"],"FBX LOD member inventory changed");required<<f["path"].toString();}
                    }
                }
            }
            if(kind=="photo_mask_set") {
                required={"mask-set.json","operation.json"};
                check(manifest["entries_path"]=="mask-set.json"&&manifest["coordinate_frame"]=="exif-upright-v1","Invalid photo mask frame/binding");
                const auto entries=readJson(canonicalAllowed(directory+"/mask-set.json",{directory}))["images"].toArray();QSet<QString> ids;
                check(entries.size()==manifest["image_count"].toInt()&&!entries.isEmpty(),"Photo mask count mismatch");
                for(const auto &v:entries){const auto e=v.toObject();const auto id=e["image_id"].toString();
                    check(validDigest(id)&&e["sha256"]==id&&!ids.contains(id),"Photo mask duplicate or invalid binding");ids.insert(id);
                    check(e["width"].toInt()>0&&e["height"].toInt()>0,"Invalid photo mask size");
                    if(e["state"]=="masked"){const auto path=e["path"].toString();check(!path.isEmpty()&&files[path]==e["mask_sha256"],"Mask inventory binding mismatch");required<<path;}
                    else check(e["state"]=="unmasked"&&!e.contains("path"),"Invalid explicit unmasked state");
                }
            }
            if(kind=="baked_mesh" || kind=="asset_export")required<<"color.png"<<"normal.png"<<"ao.png";
            if(kind=="asset_export") {
                const auto format=manifest["processing"].toObject()["export"].toObject()["format"].toString();
                if(QStringList{"glb","both","all"}.contains(format))required<<"asset.glb";
                if(QStringList{"blend","all"}.contains(format))required<<"asset.blend";
                if(QStringList{"obj","both","all"}.contains(format) && manifest["native_topology"].isObject())required<<"model_quad.obj";
            }
            if(kind=="lod_set") {
                required<<"lods.json"<<"SHA256SUMS.json"<<"bundle.zip"<<"README.txt"<<"ATTRIBUTION.txt";
                check(manifest["lods_path"]=="lods.json","Invalid LOD manifest reference");
                const auto lods=readJson(canonicalAllowed(directory+"/lods.json",{directory}));
                check(lods==manifest["lods"].toObject()&&lods["schema_version"].toInt()==1,"LOD manifest binding changed");
                check(lods["levels"].toArray().size()>=2&&lods["levels"].toArray().size()<=4,"Invalid LOD member count");
                int levelIndex=0;
                for(const auto &value:lods["levels"].toArray()) {
                    const auto level=value.toObject();check(level["index"].toInt(-1)==levelIndex++,"Invalid LOD member order");
                    required<<level["viewer_manifest"].toString()<<level["paths"].toObject()["glb"].toString()<<level["paths"].toObject()["obj"].toString();
                    check(files[level["viewer_manifest"].toString()]==level["viewer_manifest_sha256"],"LOD viewer manifest binding mismatch");
                    const auto wire=level["display"].toObject()["native_wire"].toObject();
                    if(!wire.isEmpty()) {
                        const auto wirePath=wire["path"].toString();
                        check(!wirePath.isEmpty(),"Invalid LOD native wire reference");
                        required<<wirePath;
                        bool registered=false;
                        for(const auto &member:level["files"].toArray())if(member.toObject()["path"]==wirePath)registered=true;
                        check(registered,"LOD native wire is not registered in its level");
                    }
                    for(const auto &item:level["files"].toArray()) {
                        const auto member=item.toObject();const auto name=member["path"].toString();
                        required<<name;check(files[name]==member["sha256"],"LOD member inventory binding mismatch: "+name);
                    }
                }
            }
            if(trusted)for(const auto &path:required) {validRelative(path);check(files.contains(path),"Required dependency is not registered: "+path);}
            QDir base(directory);QDirIterator it(directory,QDir::Files|QDir::Dirs|QDir::NoDotAndDotDot,QDirIterator::Subdirectories);
            while(it.hasNext()) {
                const auto path=it.next(); rejectReparsePath(path);
                if(!QFileInfo(path).isFile())continue;
                const auto relative=base.relativeFilePath(path);
                check(relative=="manifest.json" || files.contains(relative),"Unregistered artifact file: "+relative);
            }
        } catch(const std::exception &error) {
            issues.append(QJsonObject{{"path","inventory"},{"state","corrupt"},{"error",QString::fromUtf8(error.what())}});
        }
    }
    const bool intact=issues.isEmpty(), usable=intact && publicationState=="ready";
    report["state"]=intact?"passed":"corrupt";report["effective_usability"]=usable;
    report["usable"]=usable;report["usability"]=usable?"usable":"blocked";
    report["checked_files"]=checked;report["checked_file_count"]=checked.size();report["issues"]=issues;
    report["missing_dependencies"]=missing;report["corrupt_dependencies"]=corrupt;
    report["inventory_trusted"]=trusted || !receiptFiles.isEmpty();report["manifest_trusted"]=trusted;
    report["verification_ms"]=timer.elapsed();
    return report;
}
void initializeProject(QSqlDatabase db, const QString &id) {
    query(db,"CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL)");
    query(db,"CREATE TABLE IF NOT EXISTS photos(hash TEXT PRIMARY KEY, data TEXT NOT NULL)");
    query(db,"CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,created TEXT NOT NULL,state TEXT NOT NULL,data TEXT NOT NULL)");
    query(db,"CREATE TABLE IF NOT EXISTS requests(key TEXT PRIMARY KEY,signature TEXT NOT NULL,result TEXT NOT NULL)");
    query(db,"CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY,state TEXT NOT NULL,data TEXT NOT NULL)");
    query(db,"CREATE TABLE IF NOT EXISTS events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,timestamp TEXT NOT NULL,type TEXT NOT NULL,job_id TEXT NOT NULL,payload TEXT NOT NULL)");
    auto old = query(db,"SELECT value FROM metadata WHERE key='project_id'");
    if (old.next()) check(old.value(0).toString() == id,"Project manifest/database identity mismatch");
    else query(db,"INSERT INTO metadata VALUES('project_id',?)",{id});
    query(db,"INSERT OR IGNORE INTO metadata VALUES('schema_version','1')");
    auto version = query(db,"SELECT value FROM metadata WHERE key='schema_version'");
    check(version.next() && version.value(0).toString() == "1","Unsupported project database version");
    auto integrity = query(db,"PRAGMA quick_check");
    check(integrity.next() && integrity.value(0).toString() == "ok","Project database integrity check failed");
}
void event(QSqlDatabase db, const QString &type, const QString &jobId, const QJsonObject &payload) {
    query(db,"INSERT INTO events(timestamp,type,job_id,payload) VALUES(?,?,?,?)",
        {nowUtc(),type,jobId.isNull()?QStringLiteral(""):jobId,jsonText(payload)});
}
QJsonObject getJob(QSqlDatabase db, const QString &id) {
    auto q = query(db,"SELECT data FROM jobs WHERE id=?",{id});
    check(q.next(),"Job not found");
    return objectText(q.value(0).toString());
}
void storeJob(QSqlDatabase db, const QJsonObject &job) {
    query(db,"INSERT INTO jobs(id,created,state,data) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,data=excluded.data",
        {job["job_id"].toString(),job["created_utc"].toString(),job["state"].toString(),jsonText(job)});
}
QJsonObject artifactDescriptor(const QString &projectId, const QString &directory, bool verify) {
    const auto manifestPath = canonicalAllowed(directory + "/manifest.json",{directory});
    const auto manifest = readJson(manifestPath);
    const auto kind=manifest["kind"].toString();
    const bool master=kind=="master";
    check(manifest["schema_version"].toInt()==1 && (master||QStringList{"mesh_analysis","prepared_mesh","optimized_mesh","quad_mesh","uv_mesh","baked_mesh","asset_export","lod_set","photo_mask_set","fbx_asset","fbx_lod_set"}.contains(kind)),"Unsupported artifact manifest");
    if (verify) verifyTree(directory,manifest["files"].toObject());
    check(manifest["validation"].toObject()["status"] == "passed","Unvalidated artifact");
    if(kind=="photo_mask_set")return {{"api_version",1},{"project_id",projectId},{"artifact_id",manifest["artifact_id"]},{"kind",kind},{"directory",directory},
        {"manifest_path",manifestPath},{"manifest_sha256",sha256(manifestPath)},{"manifest",manifest}};
    const auto obj=master?QString("master.obj"):manifest["display"].toObject()["obj"].toString();
    check(!obj.isEmpty()&&manifest["files"].toObject().contains(obj),"Unregistered display geometry");
    const auto objPath=canonicalAllowed(directory+"/"+obj,{directory});
    return {{"api_version",1},{"project_id",projectId},{"artifact_id",manifest["artifact_id"]},
        {"kind",kind},{"directory",directory},{"obj_path",objPath},
        {"manifest_path",manifestPath},{"manifest_sha256",sha256(manifestPath)},{"manifest",manifest}};
}

