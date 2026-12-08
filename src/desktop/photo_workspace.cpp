#include "photo_workspace.h"
#include "controller.h"
#include <QFutureWatcher>
#include <QSaveFile>
#include <QtConcurrent>

namespace {
QString localPath(const QString &value){const QUrl url(value);return url.isLocalFile()?url.toLocalFile():value;}
QJsonObject reference(const QJsonObject &set){return {{"artifact_id",set.value("artifact_id")},{"manifest_sha256",set.value("manifest_sha256")}};}
bool nextPage(const QJsonObject &result){return !result.value("next_offset").isNull()&&!result.value("next_offset").isUndefined();}
}
PhotoWorkspace::PhotoWorkspace(Controller &controller,QObject *parent):QObject(parent),controller_(controller){
    connect(&controller_,&Controller::projectChanged,this,[this]{reset();if(!controller_.projectId().isEmpty()){refreshPhotos();refreshSets();}});
    connect(&controller_,&Controller::importedPhotosChanged,this,[this]{
        if(loadingPhotos_) reloadPhotosAfterPage_=true; else refreshPhotos();
    });
    connect(&controller_,&Controller::photoMasksReply,this,&PhotoWorkspace::receive);
    connect(&controller_,&Controller::photoMasksFailed,this,[this](const QString &method,const QJsonObject &error){
        if(method=="list_photos"){loadingPhotos_=false;photosReady_=false;}
        if(method=="list_mask_sets")loadingSets_=false;
        if(method=="mask_set_info"){loadingEntries_=false;entries_.clear();selected_={};emit selectedSetChanged();}
        if(method=="plan_mask_import"){loadingImport_=false;importReady_=false;}
        fail(error.value("message").toString());
    });
    connect(&controller_,&Controller::changed,this,[this]{if(!controller_.connected()&&(loadingPhotos_||loadingSets_||loadingEntries_||loadingImport_)){loadingPhotos_=loadingSets_=loadingEntries_=loadingImport_=false;fail("Worker connection lost; published jobs continue independently");}});
}
void PhotoWorkspace::reset(){++generation_;reloadPhotosAfterPage_=false;photos_.clear();sets_.clear();preview_.clear();entries_.clear();drafts_.clear();selected_={};photosReady_=importReady_=false;loadingPhotos_=loadingSets_=loadingEntries_=loadingImport_=false;error_.clear();status_.clear();emit selectedSetChanged();emit changed();}
void PhotoWorkspace::fail(const QString &message){error_=message;emit changed();}
void PhotoWorkspace::request(const QString &method,const QVariantMap &parameters){if(!controller_.connected()){fail("Connect the worker first");return;}controller_.requestPhotoMasks(method,parameters);}
void PhotoWorkspace::refreshPhotos(){if(loadingPhotos_||controller_.projectId().isEmpty()||!controller_.connected())return;photos_.clear();photosReady_=false;loadingPhotos_=true;error_.clear();request("list_photos",{{"offset",0},{"limit",50}});emit changed();}
void PhotoWorkspace::refreshSets(){if(loadingSets_||controller_.projectId().isEmpty()||!controller_.connected())return;sets_.clear();loadingSets_=true;request("list_mask_sets",{{"offset",0},{"limit",50}});emit changed();}
bool PhotoWorkspace::knownPhoto(const QString &id)const{for(const auto &v:photos_)if(v.toMap().value("image_id").toString()==id)return true;return false;}
QVariantMap PhotoWorkspace::entry(const QString &id)const{return (drafts_.contains(id)?drafts_.value(id):entries_.value(id)).toVariantMap();}
int PhotoWorkspace::unresolvedCount()const{int count=0;for(const auto &photo:photos_)if(entry(photo.toMap().value("image_id").toString()).isEmpty())++count;return count;}
bool PhotoWorkspace::selectSet(const QString &id,const QString &sha){
    if(busy()){fail("Wait for the current mask metadata operation");return false;}if(hasDrafts()){fail("Publish or discard the current draft set before selecting another version");return false;}
    entries_.clear();selected_={};error_.clear();if(id.isEmpty()){emit selectedSetChanged();emit changed();return true;}
    selected_={{"artifact_id",id},{"manifest_sha256",sha}};loadingEntries_=true;request("mask_set_info",{{"artifact_id",id},{"manifest_sha256",sha},{"offset",0},{"limit",50}});emit selectedSetChanged();emit changed();return true;
}
void PhotoWorkspace::rememberDraft(const QVariantMap &descriptor){
    const auto id=descriptor.value("image_id").toString();if(!knownPhoto(id)||descriptor.value("state")!="masked"||descriptor.value("mask_path").toString().isEmpty()||descriptor.value("mask_sha256").toString().size()!=64){fail("Draft has no matching photo binding");return;}
    drafts_[id]={{"image_id",id},{"state","masked"},{"mask_path",descriptor.value("mask_path").toString()},{"mask_sha256",descriptor.value("mask_sha256").toString()},{"binary_policy","strict"}};status_="Draft saved in the temporary transfer directory; publish to create an immutable version.";emit changed();
}
void PhotoWorkspace::markUnmasked(const QString &id){if(!knownPhoto(id)){fail("Unknown image ID");return;}drafts_[id]={{"image_id",id},{"state","unmasked"}};status_="This frame is explicitly unmasked in the draft set.";emit changed();}
void PhotoWorkspace::startUnmaskedDraft(){
    if(!photosReady_||busy()){fail("Load all photo metadata first");return;}selected_={};entries_.clear();drafts_.clear();for(const auto &photo:photos_){const auto id=photo.toMap().value("image_id").toString();drafts_[id]={{"image_id",id},{"state","unmasked"}};}error_.clear();status_="Every frame is explicitly unmasked in this new draft; edit individual photographs before publishing.";emit selectedSetChanged();emit changed();
}
void PhotoWorkspace::discardDrafts(){drafts_.clear();error_.clear();status_="Draft mappings discarded. Temporary handoff files are retained; published versions are unchanged.";emit changed();}
void PhotoWorkspace::previewImport(const QString &directory){
    if(busy()){fail("Wait for the current mask metadata operation");return;}preview_.clear();importReady_=false;loadingImport_=true;importDirectory_=localPath(directory);error_.clear();request("plan_mask_import",{{"directory",importDirectory_},{"offset",0},{"limit",50}});emit changed();
}
void PhotoWorkspace::applyImportPreview(){
    if(!importReady_){fail("Preview the complete import mapping first");return;}
    for(const auto &value:preview_){const auto item=QJsonObject::fromVariantMap(value.toMap());const auto id=item.value("image_id").toString();if(!knownPhoto(id)){fail("Import mapping contains an unknown photo");return;}}
    for(const auto &value:preview_){const auto item=QJsonObject::fromVariantMap(value.toMap());const auto id=item.value("image_id").toString();
        if(item.value("mapping_status")=="matched")drafts_[id]={{"image_id",id},{"state","masked"},{"mask_path",item.value("mask_path")},{"mask_sha256",item.value("mask_sha256")},{"binary_policy","strict"}};
        // A missing import never silently becomes a white mask or replaces an existing binding.
    }status_="Matched masks added to the draft. Resolve missing/invalid mappings explicitly; no version has been published.";emit changed();
}
void PhotoWorkspace::publish(const QString &name){
    if(busy()||!photosReady_||photos_.isEmpty()){fail("Load photo and mask metadata before publishing");return;}if(unresolvedCount()){fail("Every photograph needs a mask or an explicit unmasked state");return;}
    QJsonArray images;QStringList ids;for(const auto &photo:photos_)ids<<photo.toMap().value("image_id").toString();std::sort(ids.begin(),ids.end());
    for(const auto &id:ids){const auto item=QJsonObject::fromVariantMap(entry(id));QJsonObject clean{{"image_id",id},{"state",item.value("state")}};if(item.value("state")=="masked"){clean["mask_path"]=item.value("mask_path");clean["mask_sha256"]=item.value("mask_sha256");clean["binary_policy"]="strict";}images.append(clean);}
    QJsonObject manifest{{"schema_version",1},{"coordinate_frame","exif-upright-v1"},{"name",name.trimmed()},{"images",images}};if(!selected_.isEmpty())manifest["parent"]=reference(selected_);
    const auto bytes=QJsonDocument(manifest).toJson(QJsonDocument::Compact);const auto root=controller_.maskTransferRoot();const auto requestGeneration=generation_;writing_=true;error_.clear();emit changed();
    auto *watcher=new QFutureWatcher<QJsonObject>(this);connect(watcher,&QFutureWatcher<QJsonObject>::finished,this,[this,watcher,requestGeneration]{const auto result=watcher->result();watcher->deleteLater();writing_=false;if(requestGeneration!=generation_){emit changed();return;}if(result.contains("error")){fail(result.value("error").toString());return;}request("import_mask_set",result.toVariantMap());status_="Publishing through the worker; the queued job owns this immutable transfer snapshot.";emit changed();});
    watcher->setFuture(QtConcurrent::run([root,bytes]{
        const QFileInfo info(root);if(!info.isAbsolute()||!info.isDir()||info.isSymLink()||info.isJunction())return QJsonObject{{"error","Worker transfer directory is unavailable or linked"}};
        const auto path=QDir(root).filePath("mask-set-"+QUuid::createUuid().toString(QUuid::WithoutBraces)+".json");QSaveFile file(path);file.setDirectWriteFallback(false);
        if(!file.open(QIODevice::WriteOnly)||file.write(bytes)!=bytes.size()||!file.commit())return QJsonObject{{"error","Cannot atomically write temporary transfer manifest"}};
        return QJsonObject{{"manifest_path",path},{"manifest_sha256",QString::fromLatin1(QCryptographicHash::hash(bytes,QCryptographicHash::Sha256).toHex())}};
    }));
}
void PhotoWorkspace::exportSet(const QString &directory){if(selected_.isEmpty()){fail("Select a published mask set to export");return;}auto args=reference(selected_).toVariantMap();args["output_directory"]=localPath(directory);request("export_mask_set",args);}
void PhotoWorkspace::receive(const QString &method,const QJsonObject &result){
    if(method=="list_photos"){
        for(const auto &value:result.value("photos").toArray()){auto object=value.toObject();const auto id=object.value("image_id").toString();if(id.size()!=64||knownPhoto(id)){loadingPhotos_=false;fail("Worker photo IDs are missing or duplicated");return;}object["name"]=object.value("display_name").toString(id.left(16));photos_.append(object.toVariantMap());}
        if(nextPage(result))request(method,{{"offset",result.value("next_offset").toInt()},{"limit",50}});else{loadingPhotos_=false;photosReady_=true;if(reloadPhotosAfterPage_){reloadPhotosAfterPage_=false;refreshPhotos();}}
    }else if(method=="list_mask_sets"){
        for(const auto &item:result.value("mask_sets").toArray())sets_.append(item.toObject().toVariantMap());if(nextPage(result))request(method,{{"offset",result.value("next_offset").toInt()},{"limit",50}});else loadingSets_=false;
    }else if(method=="mask_set_info"){
        if(result.value("artifact_id")!=selected_.value("artifact_id")||result.value("manifest_sha256")!=selected_.value("manifest_sha256")){loadingEntries_=false;entries_.clear();fail("Mask version response differs from the selected immutable reference");return;}
        for(const auto &item:result.value("images").toArray()){const auto object=item.toObject();entries_[object.value("image_id").toString()]=object;}
        for(const auto &key:{"revision","name","content_sha256","parent_artifact_id","coordinate_frame","integrity"})if(result.contains(key))selected_[key]=result.value(key);
        if(nextPage(result)){auto args=reference(selected_).toVariantMap();args["offset"]=result.value("next_offset").toInt();args["limit"]=50;request(method,args);}else{loadingEntries_=false;status_="Published version loaded. Editing creates a separate draft.";}
    }else if(method=="plan_mask_import"){
        for(const auto &item:result.value("images").toArray())preview_.append(item.toObject().toVariantMap());if(nextPage(result))request(method,{{"directory",importDirectory_},{"offset",result.value("next_offset").toInt()},{"limit",50}});else{loadingImport_=false;importReady_=true;}
    }else if(method=="import_mask_set"){
        status_="Mask publication accepted as job "+result.value("job_id").toString()+". Refresh versions when it succeeds; the editable draft remains separate.";emit draftPublished(result.value("job_id").toString());
    }else if(method=="export_mask_set")status_="Mask export accepted as job "+result.value("job_id").toString();
    emit changed();
}
QJsonObject PhotoWorkspace::diagnostics()const{return {{"photos",photos_.size()},{"mask_sets",sets_.size()},{"draft_entries",drafts_.size()},{"unresolved",unresolvedCount()},{"selected_set",reference(selected_)},{"generation",qint64(generation_)},{"busy",busy()},{"photos_ready",photosReady_},{"transfer_root",controller_.maskTransferRoot()}};}
