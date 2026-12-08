#include "photo_acceptance.h"
#include "controller.h"
#include "photo_workspace.h"
#include "mask_canvas.h"
#include <QQmlApplicationEngine>
#include <QJSValue>
#include <QQuickRenderControl>
#include <QQuickWindow>
#include <QQuickRenderTarget>
#include <QQuickGraphicsDevice>
#include <QMouseEvent>
#include <cmath>
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <d3d11.h>
#include <wrl/client.h>

namespace {
using Microsoft::WRL::ComPtr;
void check(bool okay,const QString &why){if(!okay)throw std::runtime_error(why.toStdString());}
QString hash(const QString &path){QFile file(path);check(file.open(QIODevice::ReadOnly),"Cannot read acceptance input");QCryptographicHash sha(QCryptographicHash::Sha256);check(sha.addData(&file),"Cannot hash acceptance input");return QString::fromLatin1(sha.result().toHex());}
QVariantList list(QObject *object){auto value=object->property("model");if(value.metaType()==QMetaType::fromType<QJSValue>())value=value.value<QJSValue>().toVariant();return value.toList();}
class PhotoScene {
public:
    explicit PhotoScene(QQuickWindow *source):source_(source),window_(&control_){
        check(source&&!source->isVisible(),"Photo acceptance must remain hidden");const auto size=source->size();window_.setGeometry(0,0,size.width(),size.height());window_.contentItem()->setSize(size);window_.setColor(source->color());
        for(auto *item:source->contentItem()->childItems()){items_.append(item);item->setParentItem(window_.contentItem());}
        D3D_FEATURE_LEVEL level;check(SUCCEEDED(D3D11CreateDevice(nullptr,D3D_DRIVER_TYPE_HARDWARE,nullptr,D3D11_CREATE_DEVICE_BGRA_SUPPORT,nullptr,0,D3D11_SDK_VERSION,&device_,&level,&context_)),"Hidden D3D11 device failed");
        D3D11_TEXTURE2D_DESC d{};d.Width=size.width();d.Height=size.height();d.MipLevels=1;d.ArraySize=1;d.Format=DXGI_FORMAT_R8G8B8A8_UNORM;d.SampleDesc.Count=1;d.Usage=D3D11_USAGE_DEFAULT;d.BindFlags=D3D11_BIND_RENDER_TARGET|D3D11_BIND_SHADER_RESOURCE;
        check(SUCCEEDED(device_->CreateTexture2D(&d,nullptr,&target_)),"Photo render target failed");d.Usage=D3D11_USAGE_STAGING;d.BindFlags=0;d.CPUAccessFlags=D3D11_CPU_ACCESS_READ;check(SUCCEEDED(device_->CreateTexture2D(&d,nullptr,&staging_)),"Photo readback target failed");D3D11_QUERY_DESC q{D3D11_QUERY_EVENT,0};check(SUCCEEDED(device_->CreateQuery(&q,&fence_)),"Photo completion query failed");window_.setGraphicsDevice(QQuickGraphicsDevice::fromDeviceAndContext(device_.Get(),context_.Get()));check(control_.initialize(),"Photo render control failed");window_.setRenderTarget(QQuickRenderTarget::fromD3D11Texture(target_.Get(),size));
    }
    ~PhotoScene(){control_.invalidate();for(auto *item:items_)item->setParentItem(source_->contentItem());}
    QObject *item(const QString &name)const{if(auto *item=source_->findChild<QObject*>(name))return item;QList<QQuickItem*> pending{window_.contentItem()};while(!pending.isEmpty()){auto *item=pending.takeLast();if(item->objectName()==name)return item;pending.append(item->childItems());}throw std::runtime_error(("Missing production control: "+name).toStdString());}
    QObject *title(const QString &text)const{for(auto *item:source_->findChildren<QObject*>())if(item->property("title").toString()==text)return item;throw std::runtime_error("Missing production dialog");}
    void click(const QString &name){auto *object=item(name);check(object->property("enabled").toBool(),"Disabled production control: "+name);check(QMetaObject::invokeMethod(object,"clicked"),"Cannot invoke control: "+name);}
    void text(const QString &name,const QString &value){check(item(name)->setProperty("text",value),"Cannot set text field");}
    void combo(const QString &name,int index){auto *object=item(name);check(object->setProperty("currentIndex",index),"Cannot select combo");check(QMetaObject::invokeMethod(object,"activated",Q_ARG(int,index)),"Cannot activate combo");}
    void capture(const QString &path){
        check(!source_->isVisible()&&!window_.isVisible(),"Acceptance exposed an OS window");control_.polishItems();control_.beginFrame();control_.sync();control_.render();control_.endFrame();context_->CopyResource(staging_.Get(),target_.Get());context_->End(fence_.Get());context_->Flush();
        QElapsedTimer wait;wait.start();BOOL done=FALSE;HRESULT status=S_FALSE;while((status=context_->GetData(fence_.Get(),&done,sizeof done,D3D11_ASYNC_GETDATA_DONOTFLUSH))==S_FALSE&&wait.elapsed()<5000)Sleep(1);check(status==S_OK&&done,"Photo GPU presentation completion failed");D3D11_MAPPED_SUBRESOURCE data{};check(SUCCEEDED(context_->Map(staging_.Get(),0,D3D11_MAP_READ,D3D11_MAP_FLAG_DO_NOT_WAIT,&data)),"Photo readback failed");auto image=QImage(static_cast<const uchar*>(data.pData),window_.width(),window_.height(),data.RowPitch,QImage::Format_RGBA8888).copy();context_->Unmap(staging_.Get(),0);check(image.save(path),"Cannot save local acceptance capture");
    }
private:
    QQuickWindow *source_;QQuickRenderControl control_;QQuickWindow window_;QList<QQuickItem*> items_;
    ComPtr<ID3D11Device> device_;ComPtr<ID3D11DeviceContext> context_;ComPtr<ID3D11Texture2D> target_,staging_;ComPtr<ID3D11Query> fence_;
};

class PhotoAcceptance final : public QObject {
public:
    PhotoAcceptance(Controller &controller,PhotoWorkspace &workspace,QQmlApplicationEngine &engine,PhotoAcceptanceOptions options):controller_(controller),workspace_(workspace),options_(std::move(options)){
        check(!QFileInfo::exists(options_.directory)&&QDir().mkpath(options_.directory),"Photo acceptance needs a new directory");check(!engine.rootObjects().isEmpty(),"Missing production QML root");scene_=std::make_unique<PhotoScene>(qobject_cast<QQuickWindow*>(engine.rootObjects().first()));
        panel_=scene_->item("photoMaskPanel");canvas_=qobject_cast<MaskCanvas*>(scene_->item("photoMaskCanvas"));check(canvas_,"Production CPU MaskCanvas is missing");
        connect(&workspace_,&PhotoWorkspace::draftPublished,this,[this](const QString &id){job_=id;evidence_={};});
        connect(&controller_,&Controller::photoMasksReply,this,[this](const QString &method,const QJsonObject &result){if(method=="export_mask_set"){job_=result.value("job_id").toString();evidence_={};}});
        connect(&controller_,&Controller::jobEvidenceReady,this,[this](const QJsonObject &value){if(value.value("status").toObject().value("job_id")==job_)evidence_=value.value("status").toObject();});
        report_={{"schema_version",1},{"state","running"},{"os_input_sent",false},{"os_windows_shown",false},{"executable",QCoreApplication::applicationFilePath()},{"executable_sha256",hash(QCoreApplication::applicationFilePath())},{"scope","Production QML photo editor, CPU image-pixel masks, local immutable worker publication/export and planning. No reconstruction is launched by this test; backend masking qualification is separate."}};
        clock_.start();timer_.setInterval(50);connect(&timer_,&QTimer::timeout,this,[this]{try{const auto previous=phase_;step();if(!done_&&phase_!=previous){report_["phase"]=phase_;report_["elapsed_ms"]=clock_.elapsed();report_["workspace"]=workspace_.diagnostics();report_["canvas"]=canvas_->diagnostics();save();}}catch(const std::exception &e){finish(false,QString::fromUtf8(e.what()));}});save();timer_.start();
    }
private:
    QString pixelHash()const{return canvas_->diagnostics().value("mask_pixels_sha256").toString();}
    void save(){QSaveFile file(options_.directory+"/report.json");file.setDirectWriteFallback(false);const auto bytes=QJsonDocument(report_).toJson();check(file.open(QIODevice::WriteOnly)&&file.write(bytes)==bytes.size()&&file.commit(),"Cannot preserve photo acceptance report");}
    void capture(const QString &name){scene_->capture(options_.directory+"/"+name);captures_.append(QJsonObject{{"path",name},{"sha256",hash(options_.directory+"/"+name)}});}
    void selectPhoto(int index){scene_->item("maskEditorTabs")->setProperty("currentIndex",0);check(QMetaObject::invokeMethod(panel_,"selectPhoto",Q_ARG(QVariant,index)),"Cannot invoke production photo selection");}
    void pointer(QPointF imagePoint){const auto local=canvas_->viewPoint(imagePoint.x(),imagePoint.y());QMouseEvent press(QEvent::MouseButtonPress,local,local,local,Qt::LeftButton,Qt::LeftButton,Qt::NoModifier);QCoreApplication::sendEvent(canvas_,&press);QMouseEvent release(QEvent::MouseButtonRelease,local,local,local,Qt::LeftButton,Qt::NoButton,Qt::NoModifier);QCoreApplication::sendEvent(canvas_,&release);++pointerPairs_;}
    void radius(int value){auto *control=scene_->item("maskRadius");check(control->setProperty("value",value)&&QMetaObject::invokeMethod(control,"valueModified"),"Cannot set production brush radius");check(canvas_->radiusPx()==value,"Brush control did not reach CPU editor");}
    bool jobDone(){
        if(job_.isEmpty())return false;
        if(clock_.elapsed()-lastPoll_>700){lastPoll_=clock_.elapsed();controller_.readJobEvidence(job_);}
        const auto state=evidence_.value("state").toString();if(state=="failed"||state=="cancelled"||state=="interrupted")throw std::runtime_error(("GUI-owned mask job "+state+": "+evidence_.value("error").toString()).toStdString());return state=="succeeded";
    }
    bool selectVersion(const QJsonObject &ref){scene_->item("maskEditorTabs")->setProperty("currentIndex",1);const auto items=list(scene_->item("maskVersion"));for(int i=0;i<items.size();++i)if(items[i].toMap().value("artifact_id").toString()==ref.value("artifact_id").toString()){scene_->combo("maskVersion",i);return true;}return false;}
    void collectJob(){jobs_.append(evidence_);report_["worker_jobs"]=jobs_;}
    void checkStageSupport(){
        const QSet<QString> expected{"feature_cpu","orientation_warp_cpu","dense_cpu","dense_cuda","texturing_cpu"};QSet<QString> found;QJsonArray rows;
        for(const auto &entry:controller_.maskStageSupport()){const auto row=entry.toMap();const auto id=row.value("id").toString(),status=row.value("execution_status").toString();check(expected.contains(id)&&!found.contains(id),"Unexpected or duplicate mask support stage");found.insert(id);check(row.value("implemented").toBool()&&QStringList{"unverified","passed","failed"}.contains(status),"Mask stage lacks an explicit execution status");const auto displayed=scene_->item("maskStageSupport_"+id)->property("text").toString();check(displayed.contains(row.value("label").toString())&&displayed.contains(status)&&displayed.contains(row.value("scope").toString()),"Production QML did not display the bounded stage status/scope");rows.append(QJsonObject::fromVariantMap(row));}
        check(found==expected&&!controller_.maskCameraLimits().isEmpty()&&scene_->item("maskCameraLimits")->property("text").toString()==controller_.maskCameraLimits(),"Stage support or camera-limit display is incomplete");report_["stage_support_controls"]=QJsonObject{{"state","passed"},{"rows",rows},{"camera_limits",controller_.maskCameraLimits()}};
    }
    void step(){
        check(clock_.elapsed()<options_.timeoutSeconds*1000,"Bounded photo editor acceptance deadline exceeded");
        if(phase_=="ready"){
            if(!controller_.connected()||!workspace_.photosReady()||workspace_.busy())return;check(workspace_.photos().size()>=2&&workspace_.photos().size()<=100,"Photo acceptance requires2..100 explicit fixture photos");
            const auto photos=workspace_.photos();first_=photos[0].toMap();second_=photos[1].toMap();check(first_.value("image_id")!=second_.value("image_id"),"Stable image IDs collide");
            report_["project_id"]=controller_.projectId();report_["photo_count"]=photos.size();report_["first_photo_id"]=first_.value("image_id").toString();report_["second_photo_id"]=second_.value("image_id").toString();
            scene_->click("openPhotoMasks");phase_="initialize-draft";
        }else if(phase_=="initialize-draft"){
            if(workspace_.busy())return;scene_->click("maskNewUnmasked");check(QMetaObject::invokeMethod(scene_->title("New explicitly unmasked draft"),"accept"),"Cannot confirm explicit unmasked fixture initialization");check(workspace_.unresolvedCount()==0,"Explicit unmasked initialization failed");selectPhoto(0);phase_="first-photo";
        }else if(phase_=="first-photo"){
            if(canvas_->busy())return;check(canvas_->imageId()==first_.value("image_id").toString()&&canvas_->error().isEmpty(),"First photo did not load: "+canvas_->error());const int w=canvas_->imageSize().width(),h=canvas_->imageSize().height();check(w>=32&&h>=24,"Photo fixture too small for declared edits");
            capture("00-editor-initial.png");check(canvas_->width()>100&&canvas_->height()>100,"Production editor layout has no viewport");brushPoint_={std::floor(w*.25)+.5,std::floor(h*.3)+.5};canvas_->zoomAt(1.7,canvas_->width()/2,canvas_->height()/2);canvas_->panBy(15.25,-9.5);scene_->combo("maskTool",0);scene_->combo("maskMode",0);radius(7);pointer(brushPoint_);
            check(canvas_->maskImage().constScanLine(int(brushPoint_.y()))[int(brushPoint_.x())]==0,"Production brush pointer did not exclude the intended image pixel");const auto brush=pixelHash();scene_->combo("maskTool",1);pointer({w*.55,h*.2});pointer({w*.8,h*.35});pointer({w*.65,h*.6});check(canvas_->polygonCount()==3,"Production polygon pointer mapping failed");scene_->click("maskFillPolygon");firstPaintHash_=pixelHash();check(firstPaintHash_!=brush,"Filled polygon made no new exclusion");
            scene_->click("maskUndo");check(pixelHash()==brush,"Production undo differs");scene_->click("maskRedo");check(pixelHash()==firstPaintHash_,"Production redo differs");scene_->click("maskInvert");scene_->click("maskUndo");check(pixelHash()==firstPaintHash_,"Invert undo differs");scene_->click("maskReset");scene_->click("maskUndo");check(pixelHash()==firstPaintHash_,"Reset undo differs");
            scene_->click("maskFit");capture("01-photo-overlay.png");auto *overlay=scene_->item("maskOverlay");overlay->setProperty("checked",false);QMetaObject::invokeMethod(overlay,"toggled");check(!canvas_->overlayVisible()&&pixelHash()==firstPaintHash_,"Overlay toggle changed mask pixels");capture("02-photo-no-overlay.png");overlay->setProperty("checked",true);QMetaObject::invokeMethod(overlay,"toggled");scene_->click("maskSaveDraft");phase_="first-saved";
        }else if(phase_=="first-saved"){
            if(canvas_->busy())return;check(!canvas_->dirty()&&workspace_.entry(canvas_->imageId()).value("state")=="masked","Frame draft was not handed off");firstDraft_=QJsonObject::fromVariantMap(workspace_.entry(canvas_->imageId()));check(hash(firstDraft_.value("mask_path").toString())==firstDraft_.value("mask_sha256"),"Draft handoff SHA mismatch");selectPhoto(1);phase_="dirty-switch";
        }else if(phase_=="dirty-switch"){
            if(canvas_->busy())return;check(canvas_->imageId()==second_.value("image_id").toString(),"Second photo failed");scene_->combo("maskTool",0);scene_->combo("maskMode",0);pointer({10.5,10.5});check(canvas_->dirty(),"Second frame did not become dirty");selectPhoto(0);check(canvas_->imageId()==second_.value("image_id").toString(),"Dirty photo switched without a decision");scene_->click("maskSwitchDiscard");phase_="returned-first";
        }else if(phase_=="returned-first"){
            if(canvas_->busy())return;check(canvas_->imageId()==first_.value("image_id").toString()&&pixelHash()==firstPaintHash_,"Saved first-frame draft was not restored after switching");check(hash(first_.value("display_path").toString())==first_.value("sha256").toString()&&hash(second_.value("display_path").toString())==second_.value("sha256").toString(),"Photo RGB bytes changed");scene_->text("maskSetName","3C production GUI version A");scene_->click("maskPublish");phase_="publish-a";
        }else if(phase_=="publish-a"){
            if(!jobDone())return;collectJob();firstSet_=evidence_.value("result").toObject();check(!firstSet_.value("artifact_id").toString().isEmpty(),"Publication produced no mask artifact");scene_->click("maskDiscardDraft");scene_->click("maskRefreshVersions");phase_="choose-a";
        }else if(phase_=="choose-a"){
            if(workspace_.busy())return;check(selectVersion(firstSet_),"Published mask version absent from production list");phase_="load-a";
        }else if(phase_=="load-a"){
            if(workspace_.busy())return;check(workspace_.selectedSet().value("artifact_id").toString()==firstSet_.value("artifact_id").toString(),"Published version selection failed");firstPublishedEntry_=QJsonObject::fromVariantMap(workspace_.entry(first_.value("image_id").toString()));selectPhoto(0);phase_="edit-child";
        }else if(phase_=="edit-child"){
            if(canvas_->busy())return;check(pixelHash()==firstPaintHash_,"Published version pixels differ from GUI draft");scene_->combo("maskTool",0);scene_->combo("maskMode",1);radius(1);pointer(brushPoint_);check(pixelHash()!=firstPaintHash_&&canvas_->maskImage().constScanLine(int(brushPoint_.y()))[int(brushPoint_.x())]==255,"Restore brush failed");childPaintHash_=pixelHash();scene_->click("maskSaveDraft");phase_="save-child";
        }else if(phase_=="save-child"){
            if(canvas_->busy())return;check(!canvas_->dirty(),"Child draft save failed");job_.clear();evidence_={};scene_->text("maskSetName","3C production GUI version B");scene_->click("maskPublish");phase_="publish-b";
        }else if(phase_=="publish-b"){
            if(!jobDone())return;collectJob();secondSet_=evidence_.value("result").toObject();check(secondSet_.value("artifact_id")!=firstSet_.value("artifact_id"),"Changed pixels reused an immutable parent identity");check(hash(firstPublishedEntry_.value("mask_path").toString())==firstPublishedEntry_.value("mask_sha256"),"Parent version was modified in place");scene_->click("maskDiscardDraft");scene_->click("maskRefreshVersions");phase_="choose-b";
        }else if(phase_=="choose-b"){
            if(workspace_.busy())return;check(selectVersion(secondSet_),"Child version absent");phase_="child-loaded";
        }else if(phase_=="child-loaded"){
            if(workspace_.busy())return;check(workspace_.selectedSet().value("parent_artifact_id").toString()==firstSet_.value("artifact_id").toString(),"Child version has no original parent binding");selectPhoto(0);phase_="child-pixels";
        }else if(phase_=="child-pixels"){
            if(canvas_->busy())return;check(pixelHash()==childPaintHash_,"Child published pixels differ");capture("03-child-version.png");scene_->click("maskClose");
            const auto profiles=list(scene_->item("profileSelector"));int index=-1;for(int i=0;i<profiles.size();++i)if(profiles[i].toMap().value("key")=="cuda-masks-v1")index=i;check(index>=0,"New mask profile is absent");scene_->combo("profileSelector",index);scene_->combo("reconstructionMaskMode",0);scene_->click("planReconstruction");phase_="plan";
        }else if(phase_=="plan"){
            if(controller_.pipelinePlan().isEmpty())return;const auto plan=QJsonDocument::fromJson(controller_.pipelinePlan().toUtf8()).object();check(plan.value("starts_computation")==false&&plan.value("profile")=="cuda-masks-v1","GUI planning did not use masks profile");const auto masking=plan.value("photo_masks").toObject();const auto pinned=masking.value("mask_set").toObject();check(masking.value("mode")=="full"&&pinned.value("artifact_id")==secondSet_.value("artifact_id")&&pinned.value("manifest_sha256")==secondSet_.value("manifest_sha256")&&masking.value("requires_new_sfm")==true&&!masking.contains("images"),"Actual plan did not pin the selected immutable version with bounded metadata");report_["actual_pipeline_plan"]=plan;checkStageSupport();
            scene_->click("openPhotoMasks");phase_="export-ready";
        }else if(phase_=="export-ready"){
            if(workspace_.busy())return;scene_->item("maskEditorTabs")->setProperty("currentIndex",1);exportPath_=QDir(controller_.maskExportRoot()).filePath("gui-"+QUuid::createUuid().toString(QUuid::WithoutBraces));check(!controller_.maskExportRoot().isEmpty(),"Worker has no export root");scene_->text("maskExportPath",exportPath_);job_.clear();evidence_={};scene_->click("maskExport");phase_="export";
        }else if(phase_=="export"){
            if(!jobDone())return;collectJob();check(evidence_.value("result").toObject().value("directory")==exportPath_,"Export path differs");scene_->text("maskImportPath",exportPath_);scene_->click("maskPreviewImport");phase_="import-preview";
        }else if(phase_=="import-preview"){
            if(workspace_.busy())return;check(workspace_.importReady()&&workspace_.importPreview().size()==workspace_.photos().size(),"Import preview is incomplete");int matched=0,missing=0;for(const auto &value:workspace_.importPreview()){const auto row=value.toMap();if(row.value("mapping_status")=="matched"){++matched;check(row.value("image_id")==first_.value("image_id"),"PNG import mapped to the wrong stable image ID");}else if(row.value("mapping_status")=="missing")++missing;else throw std::runtime_error("Exported binary mask failed strict import preview");}
            check(matched==1&&missing==workspace_.photos().size()-1,"Unmasked export semantics are not explicit");report_["import_mapping"]=QJsonObject{{"matched",matched},{"missing",missing},{"existing_published_unmasked_bindings_retained",true}};scene_->click("maskApplyImport");check(workspace_.unresolvedCount()==0,"Explicit unmasked bindings were lost");capture("04-import-mapping.png");scene_->click("maskDiscardDraft");scene_->click("maskClose");report_["first_set"]=firstSet_;report_["second_set"]=secondSet_;report_["export_directory"]=exportPath_;report_["pointer_event_pairs"]=pointerPairs_;report_["source_rgb_unchanged"]=true;report_["old_parent_mask_unchanged"]=true;finish(true,"");
        }
    }
    void finish(bool passed,const QString &error){if(done_)return;done_=true;timer_.stop();report_["state"]=passed?"passed":"failed";report_["phase"]=phase_;report_["error"]=error;report_["elapsed_ms"]=clock_.elapsed();report_["captures"]=captures_;report_["worker_jobs"]=jobs_;report_["canvas"]=canvas_->diagnostics();report_["workspace"]=workspace_.diagnostics();report_["pending_job_id"]=job_;save();qInfo().noquote()<<options_.directory+"/report.json";QCoreApplication::exit(passed?0:10);}
    Controller &controller_;PhotoWorkspace &workspace_;PhotoAcceptanceOptions options_;std::unique_ptr<PhotoScene> scene_;QObject *panel_=nullptr;MaskCanvas *canvas_=nullptr;
    QJsonObject report_,evidence_,firstDraft_,firstSet_,secondSet_,firstPublishedEntry_;QJsonArray captures_,jobs_;QVariantMap first_,second_;QPointF brushPoint_;
    QString phase_="ready",job_,firstPaintHash_,childPaintHash_,exportPath_;QElapsedTimer clock_;QTimer timer_;qint64 lastPoll_=0;int pointerPairs_=0;bool done_=false;
};
}
std::unique_ptr<QObject> beginPhotoAcceptance(Controller &controller,PhotoWorkspace &workspace,QQmlApplicationEngine &engine,PhotoAcceptanceOptions options){return std::make_unique<PhotoAcceptance>(controller,workspace,engine,std::move(options));}
