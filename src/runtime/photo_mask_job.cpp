#include "photo_mask_job.h"
#include "artifact_integrity.h"
#include "../photo_masks/mask_image.h"
#include "../photo_masks/photo_orientation.h"
#include <QImageReader>
#include <QImageWriter>
#include <cmath>

namespace {
constexpr auto frame="exif-upright-v1";
constexpr auto policy="photo-masks-raw-inverse-exif-camera-nn/1";
void keys(const QJsonObject &o,const QStringList &allowed) {
    for(auto i=o.begin();i!=o.end();++i)check(allowed.contains(i.key()),"MASK_UNKNOWN_FIELD: "+i.key());
}
bool digest(const QString &s){return QRegularExpression("^[0-9a-f]{64}$").match(s).hasMatch();}
QStringList roots(const QJsonObject &config) {
    QStringList result;for(const auto &v:config["read_roots"].toArray())result<<v.toString();
    const auto transfer=config["mask_transfer_root"].toString();if(!transfer.isEmpty())result<<transfer;
    return result;
}
QJsonObject parseMaskJson(const QByteArray &bytes) {
    // Qt JSON keeps the last duplicate key. Reject duplicates before that normalization.
    qsizetype pos=0;auto space=[&]{while(pos<bytes.size()&&QByteArray(" \t\r\n").contains(bytes[pos]))++pos;};
    auto string=[&]() {
        check(pos<bytes.size()&&bytes[pos]=='"',"MASK_JSON_STRING_REQUIRED");const auto start=pos++;
        while(pos<bytes.size()) {const char c=bytes[pos++];if(c=='\\'){check(pos<bytes.size(),"MASK_JSON_ESCAPE");++pos;}else if(c=='"') {
            QJsonParseError error;const auto doc=QJsonDocument::fromJson("["+bytes.mid(start,pos-start)+"]",&error);
            check(error.error==QJsonParseError::NoError,"MASK_JSON_STRING_INVALID");return doc.array().first().toString();}}
        check(false,"MASK_JSON_UNTERMINATED_STRING");return QString();
    };
    std::function<void(int)> value;value=[&](int depth){
        check(depth<64,"MASK_JSON_DEPTH");space();check(pos<bytes.size(),"MASK_JSON_TRUNCATED");
        const char c=bytes[pos];if(c=='"'){string();return;}
        if(c=='{'||c=='[') {++pos;space();const char end=c=='{'?'}':']';QSet<QString> names;
            if(pos<bytes.size()&&bytes[pos]==end){++pos;return;}
            for(;;){space();if(c=='{'){const auto name=string();check(!names.contains(name),"MASK_JSON_DUPLICATE_KEY: "+name);names.insert(name);space();check(pos<bytes.size()&&bytes[pos++]==':',"MASK_JSON_COLON");}
                value(depth+1);space();check(pos<bytes.size(),"MASK_JSON_TRUNCATED");const char next=bytes[pos++];if(next==end)break;check(next==',',"MASK_JSON_SEPARATOR");}
        }else{const auto start=pos;while(pos<bytes.size()&&!QByteArray(" \t\r\n,]}").contains(bytes[pos]))++pos;check(pos>start,"MASK_JSON_VALUE");}
    };value(0);space();check(pos==bytes.size(),"MASK_JSON_TRAILING_DATA");
    QJsonParseError error;const auto doc=QJsonDocument::fromJson(bytes,&error);check(error.error==QJsonParseError::NoError&&doc.isObject(),"MASK_JSON_INVALID");return doc.object();
}
QJsonObject checkedJson(const QString &file,qint64 maximum=8*1024*1024) {
    check(QFileInfo(file).size()<=maximum,"MASK_MANIFEST_TOO_LARGE");
    QFile input(file);check(input.open(QIODevice::ReadOnly),"MASK_MANIFEST_READ_FAILED");return parseMaskJson(input.readAll());
}
QJsonObject photoMap(const QString &project) {
    Database database(project+"/obliqforge.sqlite");QJsonObject result;
    auto q=query(database.db,"SELECT data FROM photos ORDER BY hash");
    while(q.next()){const auto v=objectText(q.value(0).toString());result[v["hash"].toString()]=photoMetadata(project,v);}
    return result;
}
QJsonObject reference(const QJsonObject &value) {
    keys(value,{"artifact_id","manifest_sha256"});
    check(!QUuid(value["artifact_id"].toString()).isNull()&&digest(value["manifest_sha256"].toString()),"MASK_REFERENCE_INVALID");return value;
}
QJsonObject registeredSet(const QString &project,const QJsonObject &ref) {
    reference(ref);const auto d=verifiedArtifactDescriptor(project,ref["artifact_id"].toString(),"photo_mask_set");
    check(d["manifest_sha256"]==ref["manifest_sha256"],"MASK_SET_MANIFEST_CHANGED");
    check(d["kind"]=="photo_mask_set","MASK_SET_KIND_REQUIRED");return d;
}
QJsonObject setData(const QJsonObject &descriptor) {
    const auto dir=descriptor["directory"].toString();
    return checkedJson(canonicalAllowed(dir+"/mask-set.json",{dir}));
}
QJsonObject summary(const QJsonObject &d) {
    const auto m=d["manifest"].toObject();QJsonObject result;
    for(const QString key:{"artifact_id","name","revision","parent_artifact_id","content_sha256","coordinate_frame","image_count","created_utc"})result[key]=m[key];
    result["manifest_sha256"]=d["manifest_sha256"];return result;
}
QImage binaryPng(const QString &path,const QString &expected,const QString &binaryPolicy,int threshold,const QSize &size) {
    check(digest(expected)&&sha256(path)==expected,"MASK_IMPORT_SHA_CHANGED");
    QFile file(path);check(file.open(QIODevice::ReadOnly),"MASK_IMPORT_READ_FAILED");const auto header=file.read(33);
    check(header.size()==33&&header.left(8)==QByteArray::fromHex("89504e470d0a1a0a")&&header.mid(12,4)=="IHDR","MASK_IMPORT_PNG_REQUIRED");
    const auto depth=quint8(header[24]),color=quint8(header[25]);
    check(color==0&&(depth==1||depth==8),"MASK_IMPORT_SINGLE_CHANNEL_REQUIRED: color, palette and alpha masks are not implicit masks");
    QImageReader reader(path,"PNG");reader.setAutoTransform(false);check(reader.size()==size,"MASK_IMPORT_DIMENSIONS");
    check(reader.transformation()==QImageIOHandler::TransformationNone,"MASK_IMPORT_ORIENTATION_METADATA: canonical masks must already use the declared upright frame");
    check(qint64(size.width())*size.height()<=64*1024*1024,"MASK_IMPORT_PIXEL_LIMIT");
    const auto decoded=reader.read();check(!decoded.isNull(),"MASK_IMPORT_DECODE_FAILED");
    check(!decoded.hasAlphaChannel(),"MASK_IMPORT_SINGLE_CHANNEL_REQUIRED: transparency is not an implicit mask");
    auto image=decoded.convertToFormat(QImage::Format_Grayscale8);
    check(binaryPolicy=="strict"||binaryPolicy=="threshold","MASK_BINARY_POLICY_REQUIRED");
    if(binaryPolicy=="threshold") {
        check(threshold>=1&&threshold<=255,"MASK_THRESHOLD_RANGE");
        for(int y=0;y<image.height();++y){auto row=image.scanLine(y);for(int x=0;x<image.width();++x)row[x]=row[x]>=threshold?255:0;}
    }
    QString error;check(obliq::photo_masks::validateBinaryMask(image,&error),"MASK_IMPORT_NONBINARY: "+error);
    check(sha256(path)==expected,"MASK_IMPORT_CHANGED_DURING_DECODE");return image;
}
QString pixelHash(const QImage &image) {
    QCryptographicHash h(QCryptographicHash::Sha256);for(int y=0;y<image.height();++y)h.addData(QByteArrayView(reinterpret_cast<const char*>(image.constScanLine(y)),image.width()));
    return QString::fromLatin1(h.result().toHex());
}
void savePng(const QImage &image,const QString &path) {
    check(QDir().mkpath(QFileInfo(path).absolutePath()),"MASK_DIRECTORY_FAILED");
    QSaveFile file(path);file.setDirectWriteFallback(false);check(file.open(QIODevice::WriteOnly),"MASK_WRITE_FAILED");
    check(image.save(&file,"PNG")&&file.commit(),"MASK_PNG_COMMIT_FAILED");flushFileDurable(path);
}
QImage white(const QSize &size){QImage image(size,QImage::Format_Grayscale8);check(!image.isNull(),"MASK_ALLOCATION_FAILED");image.fill(255);return image;}
QJsonObject integritySummary(const QJsonObject &value) {
    QJsonObject result;for(const QString k:{"state","timestamp_utc","checked_file_count","effective_usability","scope"})result[k]=value[k];return result;
}
QJsonObject publicPhoto(QJsonObject photo) {
    const auto sources=photo.take("sources").toArray();photo["source_alias_count"]=sources.size();
    photo["display_name"]=sources.isEmpty()?photo["image_id"]:sources.first().toObject()["name"];return photo;
}
bool appendPage(QJsonArray &page,const QJsonObject &row) {
    constexpr qsizetype budget=180*1024;
    const auto bytes=QJsonDocument(row).toJson(QJsonDocument::Compact).size();check(bytes<=budget,"MASK_METADATA_RECORD_TOO_LARGE");
    if(QJsonDocument(page).toJson(QJsonDocument::Compact).size()+bytes+1>budget)return false;
    page.append(row);return true;
}
QJsonObject publish(const QString &project,const QJsonObject &job,const QString &output,QJsonObject manifest,
    const std::shared_ptr<ProcessTree> &tree) {
    const auto id=uuid(),pending=project+"/artifacts/.pending-"+id,final=project+"/artifacts/"+id;
    auto files=treeHashes(output);const auto copy=copyTree(output,pending,files,[&](auto,auto,const auto&){check(!tree->cancelled(),"Mask publication cancelled");});
    manifest["schema_version"]=1;manifest["kind"]="photo_mask_set";manifest["artifact_id"]=id;manifest["job_id"]=job["job_id"];
    manifest["created_utc"]=nowUtc();manifest["files"]=files;manifest["validation"]=QJsonObject{{"status","passed"},{"scope","Bound binary photo masks; not a reconstruction qualification"}};
    durableWriteJson(pending+"/manifest.json",manifest);verifyTree(pending,files);const auto hash=sha256(pending+"/manifest.json");
    QJsonObject receipt{{"artifact_id",id},{"job_id",job["job_id"]},{"kind","photo_mask_set"},{"name",manifest["name"]},{"revision",manifest["revision"]},
        {"mask_content_sha256",manifest["content_sha256"]},{"pending",pending},{"directory",final},{"manifest_sha256",hash},
        {"inventory",QJsonObject{{"files",files},{"file_sizes",copy["file_sizes"]}}}};
    Database db(project+"/obliqforge.sqlite");query(db.db,"INSERT INTO artifacts VALUES(?,?,?)",{id,"publishing",jsonText(receipt)});
    check(!tree->cancelled(),"Mask publication cancelled");renameDirectorySameVolume(pending,final);
    query(db.db,"BEGIN IMMEDIATE");try {
        auto current=getJob(db.db,job["job_id"].toString());check(!tree->cancelled()&&current["state"]!="cancel_requested","Mask publication cancelled");
        query(db.db,"UPDATE artifacts SET state='ready' WHERE id=?",{id});
        const QJsonObject result{{"artifact_id",id},{"manifest_sha256",hash},{"content_sha256",manifest["content_sha256"]},{"kind","photo_mask_set"},{"revision",manifest["revision"]}};
        current["state"]="succeeded";current["artifact_id"]=id;current["result"]=result;current["updated_utc"]=nowUtc();storeJob(db.db,current);
        event(db.db,"artifact.created",job["job_id"].toString(),result);check(db.db.commit(),"Mask publication commit failed");return result;
    }catch(...){db.db.rollback();throw;}
}
}

void validatePhotoMaskRequestJson(const QByteArray &bytes) {parseMaskJson(bytes);}
QJsonObject photoMetadata(const QString &project,const QJsonObject &photo) {
    const auto path=canonicalAllowed(project+"/"+photo["file"].toString(),{project});QImageReader reader(path);reader.setAutoTransform(false);
    const auto raw=reader.size();check(raw.isValid(),"PHOTO_HEADER_INVALID");const int orientation=int(reader.transformation());
    const auto size=(orientation&4)?QSize(raw.height(),raw.width()):raw;
    return {{"image_id",photo["hash"]},{"sha256",photo["hash"]},{"file",photo["file"]},{"display_path",path},{"sources",photo["sources"]},
        {"raw_width",raw.width()},{"raw_height",raw.height()},{"width",size.width()},{"height",size.height()},{"qt_orientation",orientation},
        {"coordinate_frame",frame},{"thumbnail_path",photo["thumbnail_path"]}};
}
QJsonObject photoMaskCapabilities(const QJsonObject &config) {
    QJsonArray stages;
    const QList<QPair<QString,QString>> labels{{"feature_cpu","CPU-SIFT / saved keypoint centers"},{"orientation_warp_cpu","CPU orientation and camera undistortion"},
        {"dense_cpu","CPU reference depth / fusion"},{"dense_cuda","CUDA calculated depth / fusion"},{"texturing_cpu","CPU master texturing"}};
    QJsonObject evidence;const auto binding=config["photo_mask_qualification"].toObject();
    if(!binding.isEmpty()){check(sha256(binding["path"].toString())==binding["sha256"],"MASK_QUALIFICATION_EVIDENCE_CHANGED");
        evidence=checkedJson(binding["path"].toString());check(evidence["schema_version"]==1,"MASK_QUALIFICATION_SCHEMA_INVALID");}
    for(const auto &item:labels) {
        auto measured=evidence["stages"].toObject()[item.first].toObject();const auto status=measured["execution_status"].toString("unverified");
        check(QStringList{"passed","failed","unverified"}.contains(status),"MASK_QUALIFICATION_STATUS_INVALID");
        QJsonObject row{{"id",item.first},{"label",item.second},{"implemented",true},{"execution_status",status},
            {"scope",measured["scope"].toString("No completed qualification receipt is bound to this runtime; inspect per-job phase evidence")}};
        if(!measured.isEmpty())row["evidence"]=QJsonObject{{"qualification",binding},{"checks",measured["checks"]}};stages.append(row);
    }
    return {{"schema_version",1},{"coordinate_frame",frame},{"computational_frame","raw source pixels; original RGB and EXIF retained"},
        {"convention","255 keep / 0 ignore; single-channel binary PNG"},{"mapping_policy",policy},{"maximum_page",100},
        {"transfer_root",config["mask_transfer_root"]},{"export_root",config["mask_export_root"]},{"supported_camera_models",QJsonArray{"SIMPLE_PINHOLE","PINHOLE","SIMPLE_RADIAL","RADIAL"}},
        {"dense_cuda_scope","Mask applied to computed depth/normal/confidence before fusion; excluded GPU computations are not claimed"},
        {"stage_support",stages},{"camera_limits","Pinned COLMAP can export stale camera dimensions when resizing already-undistorted pinhole models; RGB/camera mismatches are rejected before MVS"},
        {"qualification","Stage-specific evidence required; capability advertisement is not execution proof"}};
}
QJsonObject listPhotoRecords(const QString &project,int offset,int limit) {
    check(offset>=0&&limit>0&&limit<=100,"PHOTO_PAGE_RANGE");const auto all=photoMap(project);QJsonArray values;int i=0;
    for(auto it=all.begin();it!=all.end();++it,++i)if(i>=offset&&i<offset+limit&&!appendPage(values,publicPhoto(it.value().toObject())))break;
    return {{"photos",values},{"total",all.size()},{"next_offset",offset+values.size()<all.size()?QJsonValue(offset+values.size()):QJsonValue::Null}};
}
QJsonObject listPhotoMaskSets(const QString &project,int offset,int limit) {
    check(offset>=0&&limit>0&&limit<=100,"MASK_PAGE_RANGE");Database db(project+"/obliqforge.sqlite");
    auto q=query(db.db,"SELECT data,state FROM artifacts ORDER BY rowid DESC");QJsonArray all;
    while(q.next()){auto entry=objectText(q.value(0).toString());if(entry["kind"]!="photo_mask_set")continue;
        QJsonObject item;for(const QString k:{"artifact_id","name","revision","manifest_sha256","mask_content_sha256"})item[k]=entry[k];
        item["state"]=q.value(1).toString();item["integrity"]=integritySummary(latestArtifactIntegrity(db.db,entry["artifact_id"].toString()));all.append(item);}
    QJsonArray page;for(int i=offset;i<qMin(offset+limit,int(all.size()));++i)page.append(all[i]);
    return {{"mask_sets",page},{"total",all.size()},{"next_offset",offset+page.size()<all.size()?QJsonValue(offset+page.size()):QJsonValue::Null}};
}
QJsonObject photoMaskSetInfo(const QString &project,const QString &id,int offset,int limit) {
    check(offset>=0&&limit>0&&limit<=100,"MASK_PAGE_RANGE");const auto d=verifiedArtifactDescriptor(project,id,"mask_set_info");
    check(d["kind"]=="photo_mask_set","MASK_SET_KIND_REQUIRED");const auto all=setData(d)["images"].toArray();QJsonArray page;
    for(int i=offset;i<qMin(offset+limit,int(all.size()));++i){auto entry=all[i].toObject();if(entry["state"]=="masked")entry["mask_path"]=canonicalAllowed(d["directory"].toString()+"/"+entry["path"].toString(),{d["directory"].toString()});if(!appendPage(page,entry))break;}
    auto result=summary(d);result["images"]=page;result["total"]=all.size();result["next_offset"]=offset+page.size()<all.size()?QJsonValue(offset+page.size()):QJsonValue::Null;
    result["integrity"]=integritySummary(d["integrity"].toObject());return result;
}

QJsonObject planPhotoMaskImport(const QString &project,const QJsonObject &params,const QJsonObject &config) {
    const auto directory=canonicalAllowed(params["directory"].toString(),roots(config));check(QFileInfo(directory).isDir(),"MASK_IMPORT_DIRECTORY_REQUIRED");
    const int offset=params["offset"].toInt(0),limit=params["limit"].toInt(50);check(offset>=0&&limit>0&&limit<=100,"MASK_PAGE_RANGE");
    const auto photos=photoMap(project);QJsonArray page;QHash<QString,int> uses;QMap<QString,QStringList> matches;
    for(auto i=photos.begin();i!=photos.end();++i) {
        const auto photo=i.value().toObject();QStringList candidates{directory+"/"+i.key()+".png"};
        for(const auto &source:photo["sources"].toArray()) {
            const auto origin=source.toObject();const auto name=origin["relative_name"].toString(origin["name"].toString());
            if(!name.isEmpty()&&!QDir::isAbsolutePath(name)&&!name.contains(".."))candidates<<directory+"/"+name+".png";
        }
        candidates.removeDuplicates();QStringList existing;
        for(const auto &candidate:candidates)if(QFileInfo::exists(candidate)){const auto actual=canonicalAllowed(candidate,{directory});existing<<actual;}
        if(QFileInfo::exists(candidates.first()))existing={canonicalAllowed(candidates.first(),{directory})};
        matches[i.key()]=existing;for(const auto &file:existing)++uses[file];
    }
    int n=0;for(auto i=photos.begin();i!=photos.end();++i,++n) {
        if(n<offset||n>=offset+limit)continue;auto row=publicPhoto(i.value().toObject());const auto files=matches[i.key()];
        row["mapping_status"]=files.isEmpty()?"missing":files.size()>1||uses[files.first()]>1?"ambiguous":"matched";
        if(row["mapping_status"]=="matched") {
            row["mask_path"]=files.first();row["mask_sha256"]=sha256(files.first());
            try {const auto image=binaryPng(files.first(),row["mask_sha256"].toString(),"strict",128,QSize(row["width"].toInt(),row["height"].toInt()));row["mask_width"]=image.width();row["mask_height"]=image.height();}
            catch(const std::exception &e){row["mapping_status"]="invalid";row["error"]=QString::fromUtf8(e.what());}
        }
        if(!appendPage(page,row))break;
    }
    QJsonObject result{{"directory",directory},{"coordinate_frame",frame},{"images",page},{"total",photos.size()},
        {"next_offset",offset+page.size()<photos.size()?QJsonValue(offset+page.size()):QJsonValue::Null},
        {"missing_policy","Explicit unmasked choice or reject; no automatic white fallback"}};
    if(QFileInfo::exists(directory+"/mask-import.json")) {
        const auto file=canonicalAllowed(directory+"/mask-import.json",{directory});
        result["candidate_manifest"]=QJsonObject{{"path",file},{"sha256",sha256(file)}};
    }
    return result;
}
bool isPhotoMaskOperation(const QString &operation) {
    return QStringList{"import_mask_set","edit_mask_set","export_mask_set"}.contains(operation);
}
QJsonObject normalizePhotoMaskOperation(const QString &operation,const QString &project,const QJsonObject &params,const QJsonObject &config) {
    if(operation=="import_mask_set") {
        keys(params,{"manifest_path","manifest_sha256"});const auto file=canonicalAllowed(params["manifest_path"].toString(),roots(config));
        check(digest(params["manifest_sha256"].toString())&&sha256(file)==params["manifest_sha256"],"MASK_MANIFEST_SHA_CHANGED");
        const auto input=checkedJson(file);keys(input,{"schema_version","coordinate_frame","name","parent","images"});
        check(!input.contains("name")||input["name"].isString(),"MASK_NAME_STRING_REQUIRED");
        check(input["schema_version"]==1&&input["coordinate_frame"]==frame,"MASK_IMPORT_FRAME_OR_SCHEMA");
        check(input["images"].isArray(),"MASK_IMPORT_IMAGES_REQUIRED");const auto all=photoMap(project);QSet<QString> used;QJsonArray entries;
        check(!all.isEmpty()&&all.size()<=10000,"MASK_IMPORT_PHOTO_COUNT");
        for(const auto &v:input["images"].toArray()) {
            check(v.isObject(),"MASK_IMPORT_IMAGE_OBJECT");const auto row=v.toObject();keys(row,{"image_id","state","mask_path","mask_sha256","binary_policy","threshold"});
            const auto id=row["image_id"].toString();check(digest(id)&&all.contains(id)&&!used.contains(id),"MASK_IMAGE_BINDING_OR_DUPLICATE");used.insert(id);
            const auto photo=all[id].toObject();auto entry=photo;entry.remove("display_path");entry.remove("thumbnail_path");entry.remove("sources");
            check(row["state"]=="masked"||row["state"]=="unmasked","MASK_MISSING_EXPLICIT_POLICY");entry["state"]=row["state"];
            if(row["state"]=="masked") {
                const auto source=QFileInfo(row["mask_path"].toString()).isAbsolute()?row["mask_path"].toString():QFileInfo(file).dir().filePath(row["mask_path"].toString());
                entry["mask_source"]=canonicalAllowed(source,roots(config));entry["source_sha256"]=row["mask_sha256"];
                check(digest(row["mask_sha256"].toString()),"MASK_IMPORT_SHA_REQUIRED");
                const auto rule=row["binary_policy"].toString("strict");check(rule=="strict"||rule=="threshold","MASK_BINARY_POLICY_REQUIRED");
                entry["binary_policy"]=rule;
                if(rule=="threshold") {check(row["threshold"].isDouble()&&row["threshold"].toDouble()==row["threshold"].toInt()&&row["threshold"].toInt()>=1&&row["threshold"].toInt()<=255,"MASK_THRESHOLD_RANGE");entry["threshold"]=row["threshold"];}
                else check(!row.contains("threshold"),"MASK_UNUSED_THRESHOLD");
            } else check(!row.contains("mask_path")&&!row.contains("mask_sha256")&&!row.contains("binary_policy")&&!row.contains("threshold"),"MASK_UNMASKED_WITH_FILE");
            entries.append(entry);
        }
        check(used.size()==all.size(),"MASK_SET_INCOMPLETE: choose unmasked explicitly for every omitted image");
        auto name=input["name"].toString("Photo masks");check(name.size()<=200,"MASK_NAME_TOO_LONG");
        QJsonObject result{{"manifest_source",file},{"manifest_source_sha256",params["manifest_sha256"]},{"images",entries},{"name",name}};
        if(input.contains("parent")){check(input["parent"].isObject(),"MASK_PARENT_OBJECT");const auto ref=reference(input["parent"].toObject());registeredSet(project,ref);result["parent"]=ref;}
        return result;
    }
    if(operation=="edit_mask_set") {
        keys(params,{"parent","edits","name"});check(params["parent"].isObject(),"MASK_PARENT_REQUIRED");const auto ref=reference(params["parent"].toObject());const auto d=registeredSet(project,ref);
        check(!params.contains("name")||params["name"].isString(),"MASK_NAME_STRING_REQUIRED");
        check(params["edits"].isArray()&&!params["edits"].toArray().isEmpty()&&params["edits"].toArray().size()<=512,"MASK_EDIT_COUNT");
        QSet<QString> ids;for(const auto &v:setData(d)["images"].toArray())ids.insert(v.toObject()["image_id"].toString());
        for(const auto &v:params["edits"].toArray()) {
            check(v.isObject(),"MASK_EDIT_OBJECT");auto e=v.toObject();const auto id=e.take("image_id").toString();check(ids.contains(id),"MASK_EDIT_IMAGE_BINDING");
            keys(e,{"operation","mode","radius_px","points"});
            check(QStringList{"brush","polygon","reset","invert","unmasked"}.contains(e["operation"].toString()),"MASK_EDIT_OPERATION");
        }
        auto result=params;result["parent"]=ref;check(result["name"].toString().size()<=200,"MASK_NAME_TOO_LONG");return result;
    }
    check(operation=="export_mask_set","MASK_OPERATION_UNKNOWN");keys(params,{"artifact_id","manifest_sha256","output_directory"});
    const auto ref=reference({{"artifact_id",params["artifact_id"]},{"manifest_sha256",params["manifest_sha256"]}});registeredSet(project,ref);
    QStringList writeRoots;for(const auto &v:config["write_roots"].toArray())writeRoots<<v.toString();
    const auto destination=canonicalAllowed(params["output_directory"].toString(),writeRoots,false);check(!QFileInfo::exists(destination),"MASK_EXPORT_DESTINATION_EXISTS");
    return {{"parent",ref},{"output_directory",destination}};
}

void performPhotoMaskJob(const QString &project,const QJsonObject &job,const QJsonObject &config,const QString &work,
    const std::shared_ptr<ProcessTree> &tree,JobOutcome &outcome) {
    Q_UNUSED(config);const auto params=job["params"].toObject();const auto operation=job["type"].toString();
    QJsonObject parent;QJsonArray base;
    if(params.contains("parent")){parent=registeredSet(project,params["parent"].toObject());base=setData(parent)["images"].toArray();}
    if(operation=="export_mask_set") {
        QJsonArray images;const auto output=work+"/export";check(QDir().mkpath(output),"MASK_EXPORT_STAGING_FAILED");
        for(const auto &v:base){auto e=v.toObject();QJsonObject row{{"image_id",e["image_id"]},{"state",e["state"]}};
            if(e["state"]=="masked") {const auto name=e["image_id"].toString()+".png";const auto source=canonicalAllowed(parent["directory"].toString()+"/"+e["path"].toString(),{parent["directory"].toString()});
                check(QFile::copy(source,output+"/"+name),"MASK_EXPORT_COPY_FAILED");row["mask_path"]=name;row["mask_sha256"]=sha256(output+"/"+name);row["binary_policy"]="strict";}
            images.append(row);check(!tree->cancelled(),"Mask export cancelled");}
        durableWriteJson(output+"/mask-import.json",{{"schema_version",1},{"coordinate_frame",frame},{"name",parent["manifest"].toObject()["name"]},{"images",images}});
        durableWriteJson(output+"/binding.json",{{"schema_version",1},{"source",params["parent"]},{"coordinate_frame",frame},{"convention","255 keep / 0 ignore"},{"images",base}});
        const auto destination=params["output_directory"].toString(),pending=destination+".pending-"+job["job_id"].toString();
        const auto inventory=treeHashes(output);const auto receipt=copyTree(output,pending,inventory,[&](auto,auto,const auto&){check(!tree->cancelled(),"Mask export cancelled");});
        check(!tree->cancelled(),"Mask export cancelled");renameDirectorySameVolume(pending,destination);
        durableWriteJson(work+"/export-receipt.json",{{"directory",destination},{"files",inventory},{"io",receipt}});
        outcome.result={{"directory",destination},{"manifest_path",destination+"/mask-import.json"},{"manifest_sha256",sha256(destination+"/mask-import.json")},
            {"file_count",inventory.size()},{"receipt_path",work+"/export-receipt.json"},{"receipt_sha256",sha256(work+"/export-receipt.json")}};return;
    }
    const auto output=work+"/output";check(QDir().mkpath(output),"MASK_STAGING_FAILED");
    if(operation=="import_mask_set") {
        check(sha256(params["manifest_source"].toString())==params["manifest_source_sha256"],"MASK_MANIFEST_CHANGED_AFTER_QUEUE");base=params["images"].toArray();
        check(QFile::copy(params["manifest_source"].toString(),output+"/import-source.json"),"MASK_IMPORT_MANIFEST_COPY_FAILED");
    }
    QMap<QString,QJsonObject> edited;
    for(const auto &v:base) {
        auto e=v.toObject();const auto id=e["image_id"].toString();check(digest(id),"MASK_IMAGE_BINDING_INVALID");
        const auto sourcePhoto=canonicalAllowed(project+"/"+e["file"].toString(),{project});check(sha256(sourcePhoto)==e["sha256"],"MASK_SOURCE_PHOTO_CHANGED");
        const auto size=QSize(e["width"].toInt(),e["height"].toInt());check(size.isValid()&&qint64(size.width())*size.height()<=64*1024*1024,"MASK_DIMENSION_LIMIT");
        QImage image;
        if(e["state"]=="masked") {
            if(operation=="import_mask_set") {
                const auto original=e["mask_source"].toString();image=binaryPng(original,e["source_sha256"].toString(),e["binary_policy"].toString(),e["threshold"].toInt(128),size);
                check(QDir().mkpath(output+"/imports"),"MASK_IMPORT_DIRECTORY_FAILED");check(QFile::copy(original,output+"/imports/"+id+".png"),"MASK_IMPORT_ORIGINAL_COPY_FAILED");
                check(sha256(output+"/imports/"+id+".png")==e["source_sha256"],"MASK_IMPORT_ORIGINAL_CHANGED");
                e["import_source_sha256"]=e["source_sha256"];
            } else image=binaryPng(canonicalAllowed(parent["directory"].toString()+"/"+e["path"].toString(),{parent["directory"].toString()}),e["mask_sha256"].toString(),"strict",128,size);
        }
        if(operation=="edit_mask_set")for(const auto &edit:params["edits"].toArray()) {
            auto change=edit.toObject();if(change.take("image_id")!=e["image_id"])continue;
            if(change["operation"]=="unmasked") {keys(change,{"operation"});image={};e["state"]="unmasked";continue;}
            if(image.isNull())image=white(size);QString error;check(obliq::photo_masks::applyMaskEdit(image,change,&error),error);e["state"]="masked";
        }
        for(const QString key:{"mask_source","source_sha256","display_path","thumbnail_path","sources","path","mask_sha256","pixel_sha256"})e.remove(key);
        if(e["state"]=="masked") {const auto path="masks/"+id+".png";savePng(image,output+"/"+path);e["path"]=path;e["mask_sha256"]=sha256(output+"/"+path);e["pixel_sha256"]=pixelHash(image);}
        edited[id]=e;check(!tree->cancelled(),"Mask save cancelled");
    }
    QJsonArray images,identityImages;
    for(auto i=edited.begin();i!=edited.end();++i) {const auto e=i.value();images.append(e);QJsonObject row;
        for(const QString key:{"image_id","sha256","width","height","raw_width","raw_height","qt_orientation","state","pixel_sha256"})if(e.contains(key))row[key]=e[key];identityImages.append(row);}
    const QJsonObject identity{{"schema_version",1},{"coordinate_frame",frame},{"convention","255 keep / 0 ignore"},{"mapping_policy",policy},{"images",identityImages}};
    const auto content=jsonHash(identity);
    Database db(project+"/obliqforge.sqlite");auto q=query(db.db,"SELECT data FROM artifacts WHERE state='ready'");QStringList identical;
    while(q.next()){const auto entry=objectText(q.value(0).toString());if(entry["kind"]=="photo_mask_set"&&entry["mask_content_sha256"]==content)identical<<entry["artifact_id"].toString();}q.finish();
    for(const auto &id:identical)try {
        const auto d=verifiedArtifactDescriptor(project,id,"identical_photo_mask_set");outcome.result=summary(d);outcome.result["cache_hit"]=true;outcome.result["kind"]="photo_mask_set";return;
    }catch(const std::exception &e){event(db.db,"mask_set.cache_rejected",job["job_id"].toString(),{{"artifact_id",id},{"error",QString::fromUtf8(e.what())}});}
    durableWriteJson(output+"/mask-set.json",{{"schema_version",1},{"coordinate_frame",frame},{"images",images}});
    durableWriteJson(output+"/operation.json",{{"operation",operation},{"parameters",params},{"content_identity",identity}});
    const auto pm=parent["manifest"].toObject();QJsonObject manifest{{"name",params["name"].toString(pm["name"].toString("Photo masks"))},
        {"coordinate_frame",frame},{"convention","255 keep / 0 ignore"},{"mapping_policy",policy},{"content_sha256",content},{"image_count",images.size()},
        {"revision",pm["revision"].toInt()+1},{"parent_artifact_id",parent["artifact_id"]},{"parent_manifest_sha256",parent["manifest_sha256"]},{"entries_path","mask-set.json"}};
    outcome.result=publish(project,job,output,manifest,tree);
}

QJsonObject pinPhotoMaskInputs(const QString &project,const QJsonObject &maskReference,const QString &mode) {
    check((mode=="full"&&!maskReference.isEmpty())||(mode=="unmasked"&&maskReference.isEmpty()),"MASK_MODE_EXPLICIT_REQUIRED");
    const auto photos=photoMap(project);check(photos.size()>=3,"MASK_INSUFFICIENT_PHOTOS");
    QJsonArray images;QJsonObject ref;QString content;
    if(mode=="full") {
        const auto d=registeredSet(project,maskReference);images=setData(d)["images"].toArray();ref=reference(maskReference);
        content=d["manifest"].toObject()["content_sha256"].toString();
        check(images.size()==photos.size(),"MASK_SET_PHOTO_COLLECTION_CHANGED");QSet<QString> seen;
        for(const auto &v:images) {const auto e=v.toObject();const auto id=e["image_id"].toString();
            check(!seen.contains(id)&&photos.contains(id),"MASK_SET_IMAGE_BINDING_INVALID");seen.insert(id);const auto p=photos[id].toObject();
            for(const QString key:{"sha256","file","raw_width","raw_height","width","height","qt_orientation"})check(e[key]==p[key],"MASK_SET_IMAGE_BINDING_CHANGED: "+key);
        }
    }else for(auto i=photos.begin();i!=photos.end();++i){auto e=i.value().toObject();e.remove("display_path");e.remove("thumbnail_path");e.remove("sources");e["state"]="unmasked";images.append(e);}
    QJsonArray identity;
    for(const auto &v:images){const auto e=v.toObject();check(sha256(canonicalAllowed(project+"/"+e["file"].toString(),{project}))==e["sha256"],"PHOTO_CHANGED_AT_ENQUEUE");
        QJsonObject p;for(const QString key:{"image_id","sha256","raw_width","raw_height","width","height","qt_orientation"})p[key]=e[key];identity.append(p);}
    QJsonObject result{{"schema_version",1},{"mode",mode},{"coordinate_frame",frame},{"mapping_policy",policy},{"mask_set",ref},
        {"mask_content_sha256",content},{"images",images},{"image_count",images.size()},{"photo_bindings_sha256",jsonHash(QJsonObject{{"images",identity}})}};
    result["dependency_sha256"]=jsonHash(QJsonObject{{"mode",mode},{"mapping_policy",policy},{"mask_content_sha256",content},{"photo_bindings_sha256",result["photo_bindings_sha256"]}});
    return result;
}
QJsonObject stagePhotoMaskInputs(const QString &project,const QJsonObject &pinned,const QString &maskDirectory) {
    check(pinned["schema_version"]==1&&pinned["mapping_policy"]==policy,"MASK_PIN_POLICY_CHANGED");
    QJsonObject d;if(pinned["mode"]=="full")d=registeredSet(project,pinned["mask_set"].toObject());
    else check(pinned["mode"]=="unmasked","MASK_PIN_MODE_INVALID");
    QJsonObject files;QJsonArray images;int allBlack=0,allWhite=0,mixed=0;
    check(QDir().mkpath(maskDirectory),"MASK_STAGE_DIRECTORY_FAILED");
    for(const auto &v:pinned["images"].toArray()) {
        const auto e=v.toObject();const auto original=canonicalAllowed(project+"/"+e["file"].toString(),{project});
        check(sha256(original)==e["sha256"],"PINNED_PHOTO_CHANGED");
        const QSize size(e["width"].toInt(),e["height"].toInt()),raw(e["raw_width"].toInt(),e["raw_height"].toInt());
        QImage image;
        if(e["state"]=="masked") {check(!d.isEmpty(),"MASK_PIN_REFERENCE_MISSING");image=binaryPng(canonicalAllowed(d["directory"].toString()+"/"+e["path"].toString(),{d["directory"].toString()}),e["mask_sha256"].toString(),"strict",128,size);}
        else {check(e["state"]=="unmasked","MASK_PIN_STATE_INVALID");image=white(size);}
        image=obliq::photo_masks::uprightMaskToRaw(image,e["qt_orientation"].toInt(-1),raw);
        qint64 kept=0;for(int y=0;y<image.height();++y)for(int x=0;x<image.width();++x)kept+=image.constScanLine(y)[x]==255;
        if(!kept)++allBlack;else if(kept==qint64(raw.width())*raw.height())++allWhite;else ++mixed;
        const auto name=QFileInfo(original).fileName()+".png";savePng(image,maskDirectory+"/"+name);files[name]=sha256(maskDirectory+"/"+name);
        images.append(QJsonObject{{"image_id",e["image_id"]},{"computational_image",QFileInfo(original).fileName()},{"mask",name},{"sha256",files[name]},
            {"qt_orientation",e["qt_orientation"]},{"width",raw.width()},{"height",raw.height()},{"kept_pixels",kept},{"source_state",e["state"]}});
    }
    durableWriteJson(maskDirectory+"/orientation.json",{{"schema_version",1},{"source_frame",frame},{"target_frame","computational-raw-v1"},
        {"policy",policy},{"method","Exact inverse Qt6.8.5 EXIF display transform; original RGB bytes retained"},{"images",images}});
    return {{"mode",pinned["mode"]},{"mask_set",pinned["mask_set"]},{"dependency_sha256",pinned["dependency_sha256"]},{"mapping_policy",policy},
        {"directory",maskDirectory},{"files",files},{"all_black_images",allBlack},{"all_white_images",allWhite},{"mixed_images",mixed},
        {"orientation_report_sha256",sha256(maskDirectory+"/orientation.json")}};
}
