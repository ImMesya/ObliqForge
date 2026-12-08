#include "reload_diagnostics.h"
#include "controller.h"
#include "viewer.h"
#include <QtConcurrent>
#include <QQmlApplicationEngine>
#include <QQmlListReference>
#include <QQuickWindow>
#include <QQuickItem>
#include <QQuickRenderControl>
#include <QQuickRenderTarget>
#include <QQuickGraphicsDevice>
#include <QMatrix4x4>
#include <QSGRendererInterface>
#include <algorithm>
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <d3d11.h>
#include <dxgi.h>
#include <wrl/client.h>

namespace {
using Microsoft::WRL::ComPtr;
void require(bool valid,const char *message){if(!valid)throw std::runtime_error(message);}
QString hash(QByteArrayView bytes){return QString::fromLatin1(QCryptographicHash::hash(bytes,QCryptographicHash::Sha256).toHex());}
QString imageHash(const QImage &image){return hash(QByteArrayView(reinterpret_cast<const char*>(image.constBits()),image.sizeInBytes()));}
QString fileHash(const QString &path){QFile file(path);require(file.open(QIODevice::ReadOnly),"Cannot read diagnostic input");QCryptographicHash h(QCryptographicHash::Sha256);require(h.addData(&file),"Cannot hash diagnostic input");return QString::fromLatin1(h.result().toHex());}
QJsonArray matrix(const QMatrix4x4 &m){QJsonArray rows;for(int r=0;r<4;++r){QJsonArray row;for(int c=0;c<4;++c)row.append(m(r,c));rows.append(row);}return rows;}
QJsonValue json(const QVariant &v){
    if(v.metaType()==QMetaType::fromType<QMatrix4x4>())return matrix(v.value<QMatrix4x4>());
    if(v.metaType()==QMetaType::fromType<QVector3D>()){const auto n=v.value<QVector3D>();return QJsonArray{n.x(),n.y(),n.z()};}
    if(v.metaType()==QMetaType::fromType<QQuaternion>()){const auto q=v.value<QQuaternion>();return QJsonArray{q.scalar(),q.x(),q.y(),q.z()};}
    if(v.metaType()==QMetaType::fromType<QColor>())return v.value<QColor>().name(QColor::HexArgb);
    return QJsonValue::fromVariant(v);
}
QJsonObject properties(QObject *object,const QStringList &names){QJsonObject out;for(const auto &name:names){const auto v=object->property(name.toLatin1());require(v.isValid(),"Missing production diagnostic property");out[name]=json(v);}return out;}
QJsonObject dataOnly(QJsonObject snapshot){
    snapshot.remove("sync");auto parts=snapshot["parts"].toArray();
    for(int i=0;i<parts.size();++i){auto part=parts[i].toObject();part.remove("frontend");auto textures=part["textures"].toObject();
        for(auto it=textures.begin();it!=textures.end();++it)if(it.value().isObject()){auto t=it.value().toObject();t.remove("frontend");it.value()=t;}
        part["textures"]=textures;parts[i]=part;
    }snapshot["parts"]=parts;return snapshot;
}
QJsonObject difference(const QImage &a,const QImage &b,QImage *absolute=nullptr){
    require(!a.isNull()&&a.size()==b.size()&&a.format()==QImage::Format_RGBA8888&&b.format()==a.format(),"Diagnostic images have different formats or dimensions");
    qint64 changed=0,sum=0,squares=0;int maximum=0,minX=a.width(),minY=a.height(),maxX=-1,maxY=-1;
    QList<qint64> histogram(256,0),tiles(16*16,0);QJsonArray examples;
    if(absolute)*absolute=QImage(a.size(),QImage::Format_RGBA8888);
    for(int y=0;y<a.height();++y){const auto *left=a.constScanLine(y),*right=b.constScanLine(y);auto *diff=absolute?absolute->scanLine(y):nullptr;
        for(int x=0;x<a.width();++x){int largest=0;for(int c=0;c<3;++c){const int delta=std::abs(int(left[x*4+c])-int(right[x*4+c]));sum+=delta;squares+=delta*delta;largest=std::max(largest,delta);if(diff)diff[x*4+c]=uchar(delta);}if(diff)diff[x*4+3]=255;
            ++histogram[largest];if(largest){++changed;maximum=std::max(maximum,largest);minX=std::min(minX,x);maxX=std::max(maxX,x);minY=std::min(minY,y);maxY=std::max(maxY,y);++tiles[std::min(15,y*16/a.height())*16+std::min(15,x*16/a.width())];if(examples.size()<32)examples.append(QJsonArray{x,y,largest});}
        }
    }
    const double channels=double(a.width())*a.height()*3;QJsonArray bins,grid;for(auto n:histogram)bins.append(n);for(auto n:tiles)grid.append(n);
    return {{"state",changed?"failed":"passed"},{"criterion","Exact full viewport RGB byte equality; no excluded area or tolerance"},{"changed_pixels",changed},{"pixels",qint64(a.width())*a.height()},{"maximum_channel_difference",maximum},{"mean_absolute_channel_difference",sum/channels},{"rms_channel_difference",std::sqrt(squares/channels)},{"difference_bounds_xyxy",changed?QJsonArray{minX,minY,maxX,maxY}:QJsonArray{}},{"max_channel_histogram_0_to_255",bins},{"changed_pixel_grid_16x16",grid},{"first_32_changed_xy_max",examples}};
}

// Same production QML/D3D11 capture path as acceptance, with explicit completion observation.
class DiagnosticScene {
public:
    explicit DiagnosticScene(QQuickWindow *source):source_(source),window_(&control_){
        require(source&&!source->isVisible(),"Diagnostic source window must be hidden");const auto size=source->size();
        window_.setGeometry(0,0,size.width(),size.height());window_.contentItem()->setSize(size);window_.setColor(source->color());
        for(auto *item:source->contentItem()->childItems()){items_<<item;item->setParentItem(window_.contentItem());}
        D3D_FEATURE_LEVEL feature;require(SUCCEEDED(D3D11CreateDevice(nullptr,D3D_DRIVER_TYPE_HARDWARE,nullptr,D3D11_CREATE_DEVICE_BGRA_SUPPORT,nullptr,0,D3D11_SDK_VERSION,&device_,&feature,&context_)),"D3D11 device creation failed");
        D3D11_TEXTURE2D_DESC desc{};desc.Width=size.width();desc.Height=size.height();desc.MipLevels=1;desc.ArraySize=1;desc.Format=DXGI_FORMAT_R8G8B8A8_UNORM;desc.SampleDesc.Count=1;desc.Usage=D3D11_USAGE_DEFAULT;desc.BindFlags=D3D11_BIND_RENDER_TARGET|D3D11_BIND_SHADER_RESOURCE;
        require(SUCCEEDED(device_->CreateTexture2D(&desc,nullptr,&target_)),"D3D11 target creation failed");desc.Usage=D3D11_USAGE_STAGING;desc.BindFlags=0;desc.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
        require(SUCCEEDED(device_->CreateTexture2D(&desc,nullptr,&staging_)),"D3D11 staging creation failed");D3D11_QUERY_DESC query{D3D11_QUERY_EVENT,0};require(SUCCEEDED(device_->CreateQuery(&query,&completion_)),"D3D11 completion query failed");
        window_.setGraphicsDevice(QQuickGraphicsDevice::fromDeviceAndContext(device_.Get(),context_.Get()));require(control_.initialize(),"Render control initialization failed");window_.setRenderTarget(QQuickRenderTarget::fromD3D11Texture(target_.Get(),size));
        QObject::connect(&window_,&QQuickWindow::afterSynchronizing,&window_,[this]{++syncs_;},Qt::DirectConnection);
        QObject::connect(&window_,&QQuickWindow::afterFrameEnd,&window_,[this]{++frameEnds_;},Qt::DirectConnection);
        ComPtr<IDXGIDevice> dxgi;ComPtr<IDXGIAdapter> adapter;DXGI_ADAPTER_DESC adapterDesc{};
        require(SUCCEEDED(device_.As(&dxgi))&&SUCCEEDED(dxgi->GetAdapter(&adapter))&&SUCCEEDED(adapter->GetDesc(&adapterDesc)),"Cannot identify renderer device");
        deviceInfo_={{"backend","Direct3D11"},{"adapter",QString::fromWCharArray(adapterDesc.Description)},{"vendor_id",int(adapterDesc.VendorId)},{"device_id",int(adapterDesc.DeviceId)},{"feature_level",int(feature)},{"render_target",QJsonArray{size.width(),size.height()}},{"target_samples",1},{"qt_version",qVersion()},{"source_device_pixel_ratio",source->devicePixelRatio()},{"render_window_device_pixel_ratio",window_.devicePixelRatio()},{"render_target_device_pixel_ratio",window_.renderTarget().devicePixelRatio()}};
    }
    ~DiagnosticScene(){control_.invalidate();for(auto *item:items_)item->setParentItem(source_->contentItem());}
    QObject *object(const char *name){auto *o=source_->findChild<QObject*>(QString::fromLatin1(name));require(o,"Diagnostic production object missing");return o;}
    QList<QObject*> objects(const char *name){return source_->findChildren<QObject*>(QString::fromLatin1(name));}
    QList<QQuickItem*> visualObjects(const char *name){
        QList<QQuickItem*> found,pending{window_.contentItem()};
        while(!pending.isEmpty()){auto *item=pending.takeLast();if(item->objectName()==QString::fromLatin1(name))found.append(item);pending.append(item->childItems());}return found;
    }
    QRect viewport(){auto *item=qobject_cast<QQuickItem*>(object("runtimeViewport"));require(item,"View3D is not an item");return QRectF(item->mapToScene({0,0}),item->size()).toAlignedRect();}
    QImage frame(){
        require(!source_->isVisible()&&!window_.isVisible(),"Diagnostic window became visible");
        control_.polishItems();control_.beginFrame();control_.sync();control_.render();control_.endFrame();
        context_->CopyResource(staging_.Get(),target_.Get());context_->End(completion_.Get());context_->Flush();
        QElapsedTimer wait;wait.start();BOOL done=FALSE;HRESULT status=S_FALSE;
        while((status=context_->GetData(completion_.Get(),&done,sizeof done,D3D11_ASYNC_GETDATA_DONOTFLUSH))==S_FALSE&&wait.elapsed()<5000)Sleep(1);
        require(status==S_OK&&done,"GPU frame/resource completion deadline exceeded");
        D3D11_MAPPED_SUBRESOURCE data{};require(SUCCEEDED(context_->Map(staging_.Get(),0,D3D11_MAP_READ,D3D11_MAP_FLAG_DO_NOT_WAIT,&data)),"Completed GPU readback was not ready");
        auto image=QImage(static_cast<const uchar*>(data.pData),window_.width(),window_.height(),data.RowPitch,QImage::Format_RGBA8888).copy();context_->Unmap(staging_.Get(),0);
        lastFrame_={{"frame",++frames_},{"after_synchronizing_count",syncs_},{"after_frame_end_count",frameEnds_},{"gpu_completion_query","D3D11_QUERY_EVENT after render and staging CopyResource"},{"gpu_complete",true},{"completion_wait_ms",wait.elapsed()}};return image;
    }
    QJsonObject lastFrame() const{return lastFrame_;}
    QJsonObject device() const{return deviceInfo_;}
private:
    QQuickWindow *source_;QQuickRenderControl control_;QQuickWindow window_;QList<QQuickItem*> items_;
    ComPtr<ID3D11Device> device_;ComPtr<ID3D11DeviceContext> context_;ComPtr<ID3D11Texture2D> target_,staging_;ComPtr<ID3D11Query> completion_;
    qint64 frames_=0,syncs_=0,frameEnds_=0;QJsonObject lastFrame_,deviceInfo_;
};

class ReloadDiagnostics : public QObject {
public:
    ReloadDiagnostics(Controller &controller,Viewer &viewer,QQmlApplicationEngine &engine,ReloadDiagnosticOptions options):controller_(controller),viewer_(viewer),options_(std::move(options)){
        require(options_.cycles>=1&&options_.cycles<=3,"Reload cycles must be 1..3");require(!QFileInfo::exists(options_.directory)&&QDir().mkpath(options_.directory),"Diagnostics require a new directory");
        require(!engine.rootObjects().isEmpty(),"QML root is missing");scene_=std::make_unique<DiagnosticScene>(qobject_cast<QQuickWindow*>(engine.rootObjects().first()));
        viewer_.setDiagnosticsEnabled(true);viewer_.setHoldCamera(true);clock_.start();
        report_={{"schema_version",1},{"state","running"},{"artifact_id",options_.artifact},{"executable",QCoreApplication::applicationFilePath()},{"executable_sha256",fileHash(QCoreApplication::applicationFilePath())},{"renderer",scene_->device()},{"maximum_reload_cycles",options_.cycles},{"os_windows_shown",false},{"os_input_sent",false},{"configuration","Unchanged production QML materials/lights/MSAA/mipmaps; opt-in resource synchronization observation"},{"readiness_policy","Expected requested/applied generation and QML resource bindings; spatial-node updates; after-sync/end-frame and completed D3D event/readback; 3 consecutive exact frames, at most12 per mode and bounded global deadline"},{"hypotheses",QJsonArray{
            QJsonObject{{"id","H1"},{"hypothesis","Input/decoded resource data or generation differs after reload"},{"prediction","Buffer semantic, decoded texture or file SHA differs, or requested/applied identity differs"}},
            QJsonObject{{"id","H2"},{"hypothesis","CPU loaded precedes current resource synchronization/upload completion"},{"prediction","Early frames or bindings differ and converge after observed spatial sync/GPU completion"}},
            QJsonObject{{"id","H3"},{"hypothesis","Stable renderer/material-path residual with identical data and state"},{"prediction","After readiness, exact residual persists in a bounded subset of solid/captured/normal/AO/wire modes while hashes and camera/settings match"}}}}};
        connect(&controller_,&Controller::artifactReady,this,[this](QJsonObject artifact){if(artifact["artifact_id"]!=options_.artifact){finish(false,"Unexpected artifact callback");return;}currentArtifact_=artifact;hashes_.setFuture(QtConcurrent::run([artifact]{return viewerArtifactHashes(artifact);}));});
        connect(&viewer_,&Viewer::loaded,this,[this]{loaded_=true;});
        connect(&viewer_,&Viewer::diagnosticLoadEvent,this,[this](QJsonObject event){event["elapsed_ms"]=clock_.elapsed();loadEvents_.append(event);});
        connect(&viewer_,&Viewer::staleLoadDiscarded,this,[this]{discarded_.append(QJsonObject{{"elapsed_ms",clock_.elapsed()},{"cycle",cycle_},{"generation",qint64(viewer_.generation())}});});
        timer_.setInterval(40);connect(&timer_,&QTimer::timeout,this,[this]{try{step();}catch(const std::exception &e){finish(false,QString::fromUtf8(e.what()));}});save();timer_.start();
    }
private:
    void save(){report_["generations"]=generations_;report_["cycles"]=cycles_;report_["stale_callbacks"]=discarded_;report_["load_events"]=loadEvents_;report_["elapsed_ms"]=clock_.elapsed();QSaveFile file(options_.directory+"/report.json");file.setDirectWriteFallback(false);require(file.open(QIODevice::WriteOnly),"Cannot write diagnostic receipt");const auto bytes=QJsonDocument(report_).toJson();require(file.write(bytes)==bytes.size()&&file.commit(),"Cannot commit diagnostic receipt");}
    void finish(bool okay,const QString &error){if(finished_)return;finished_=true;timer_.stop();report_["state"]=okay?(allEqual_?"passed":"unresolved"):"failed";report_["error"]=error;report_["strict_equality"]=cycles_.isEmpty()?"not_evaluated":allEqual_?"passed":"failed";report_["cause"]=okay&&allEqual_?"No strict residual reproduced in these bounded cycles; historical failures remain":"unresolved; hypotheses and measurements are retained without assigning fault";report_["incomplete_generation"]=currentGeneration_;report_["pending_frames"]=modeFrames_;report_["last_resource_snapshot"]=viewer_.diagnosticSnapshot();try{save();}catch(const std::exception &e){qCritical()<<e.what();okay=false;}qInfo().noquote()<<"Reload diagnostic report:"<<options_.directory+"/report.json";QCoreApplication::exit(okay?0:7);}
    void mode(){
        const bool captured=mode_==1,finalMaterial=mode_>=2,normal=mode_>=3,ao=mode_>=2&&mode_!=4;
        for(const auto &value:QList<QPair<const char*,bool>>{{"textureToggle",captured},{"materialToggle",finalMaterial},{"normalToggle",normal},{"aoToggle",ao},{"nativeWireToggle",mode_==5},{"wireToggle",mode_==6}})require(scene_->object(value.first)->setProperty("checked",value.second),"Cannot set diagnostic mode");
        modeFrames_={};frames_.clear();lastPixels_.clear();stable_=0;
    }
    bool bindingsReady(){
        if(controller_.selectedArtifactId()!=options_.artifact||viewer_.loadedArtifactId()!=options_.artifact||viewer_.loading()||viewer_.appliedGeneration()!=expectedGeneration_)return false;
        const auto surfaces=scene_->objects("runtimeSurface");if(surfaces.size()!=viewer_.parts().size())return false;
        for(const auto &value:viewer_.parts()){
            const auto part=value.toMap();const auto *geometry=part["geometry"].value<QQuick3DGeometry*>();bool found=false;
            for(auto *surface:surfaces)if(surface->property("geometry").value<QQuick3DGeometry*>()==geometry){
                found=true;auto *material=surface->findChild<QObject*>("runtimeMaterial");if(!material)return false;
                for(const auto &binding:QList<QPair<const char*,const char*>>{{"baseColorMap","capturedTexture"},{"normalMap","normalTexture"},{"occlusionMap","aoTexture"}}){
                    const bool wanted=QString::fromLatin1(binding.first)=="baseColorMap"?mode_==1:QString::fromLatin1(binding.first)=="normalMap"?mode_>=3:mode_>=2&&mode_!=4;
                    auto *expected=wanted?surface->findChild<QObject*>(binding.second):nullptr;if(material->property(binding.first).value<QObject*>()!=expected)return false;
                }
            }if(!found)return false;
            for(const auto &binding:QList<QPair<const char*,QString>>{{"capturedTexture","textureData"},{"normalTexture","normalData"},{"aoTexture","aoData"}}){
                const auto data=part[binding.second].value<QQuick3DTextureData*>();bool match=false;for(auto *texture:scene_->objects(binding.first))if(texture->property("textureData").value<QQuick3DTextureData*>()==data)match=true;if(!match)return false;
            }
        }return true;
    }
    QJsonObject state(){
        auto *camera=scene_->object("runtimeCamera");auto *viewport=qobject_cast<QQuickItem*>(scene_->object("runtimeViewport"));const auto world=camera->property("sceneTransform").value<QMatrix4x4>();QMatrix4x4 projection;projection.perspective(camera->property("fieldOfView").toFloat(),float(viewport->width()/viewport->height()),camera->property("clipNear").toFloat(),camera->property("clipFar").toFloat());
        QJsonArray materials,textures,models;for(auto *model:scene_->objects("runtimeSurface"))models.append(properties(model,{"sceneTransform","visible","opacity"}));for(auto *material:scene_->objects("runtimeMaterial"))materials.append(properties(material,{"baseColor","lighting","roughness","metalness","specularAmount","normalStrength","occlusionAmount","occlusionChannel","cullMode","opacity","alphaMode"}));
        for(const char *name:{"capturedTexture","normalTexture","aoTexture"})for(auto *texture:scene_->objects(name)){auto record=properties(texture,{"autoOrientation","generateMipmaps","minFilter","magFilter","mipFilter","mappingMode","tilingModeHorizontal","tilingModeVertical","scaleU","scaleV","positionU","positionV","rotationUV","flipU","flipV"});record["role"]=name;textures.append(record);}
        const auto rect=scene_->viewport();auto *environment=scene_->object("runtimeEnvironment");const QQmlListReference effects(environment,"effects");
        return {{"camera",properties(camera,{"position","rotation","sceneTransform","clipNear","clipFar","fieldOfView","fieldOfViewOrientation"})},{"view_matrix",matrix(world.inverted())},{"projection_matrix",matrix(projection)},{"projection_scope","Derived public perspective camera matrix before backend clip correction; shader uniforms not read"},{"viewport",QJsonArray{rect.x(),rect.y(),rect.width(),rect.height()}},{"light",properties(scene_->object("runtimeLight"),{"rotation","sceneTransform","brightness","color","ambientColor","castsShadow","visible"})},{"environment",properties(environment,{"antialiasingMode","antialiasingQuality","temporalAAEnabled","specularAAEnabled","aoEnabled","aoStrength","tonemapMode","depthTestEnabled","depthPrePassEnabled","backgroundMode","clearColor"})},{"post_effect_count",effects.isValid()?effects.count():-1},{"triangle_wire",scene_->object("runtimeDebugSettings")->property("wireframeEnabled").toBool()},{"native_wire",scene_->object("nativeWireOverlay")->property("visible").toBool()},{"models",models},{"materials",materials},{"textures",textures}};
    }
    void step(){
        require(clock_.elapsed()<options_.timeoutSeconds*1000,"Bounded reload diagnostic deadline exceeded");require(viewer_.error().isEmpty(),"Viewer rejected diagnostic artifact");
        if(!capturing_){
            if(!loaded_||!hashes_.isFinished())return;const auto files=hashes_.result();require(!files.isEmpty()&&!files.contains("error"),"Diagnostic artifact inventory failed");
            if(cycle_==0)originalFiles_=files;else require(files==originalFiles_,"Artifact files changed between reload generations");
            expectedGeneration_=viewer_.generation();require(viewer_.appliedGeneration()==expectedGeneration_&&viewer_.loadedArtifactId()==options_.artifact,"Loaded generation identity mismatch");
            currentGeneration_={{"cycle",cycle_},{"generation",qint64(expectedGeneration_)},{"file_sha256",files},{"manifest_sha256",currentArtifact_["manifest_sha256"]},{"display_binding",currentArtifact_["manifest"].toObject()["display"]},{"integrity",currentArtifact_["integrity"]},{"modes",QJsonArray{}}};mode_=0;capturing_=true;mode();
        }
        const auto full=scene_->frame(),pixels=full.copy(scene_->viewport()).convertToFormat(QImage::Format_RGBA8888);const bool ready=bindingsReady()&&viewer_.diagnosticResourceSync()["all_spatial_nodes_synchronized"].toBool();
        const auto pixelHash=imageHash(pixels);auto frame=scene_->lastFrame();frame["elapsed_ms"]=clock_.elapsed();frame["generation"]=qint64(viewer_.generation());frame["request_identity"]=controller_.diagnosticIdentity();frame["ready"]=ready;frame["resource_sync"]=viewer_.diagnosticResourceSync();frame["viewport_rgba_sha256"]=pixelHash;modeFrames_.append(frame);frames_.append(pixels);
        if(frames_.size()==1)require(pixels.save(options_.directory+QString("/generation-%1-%2-first-frame.png").arg(cycle_).arg(names_[mode_])),"Cannot save first generation frame");
        if(ready&&lastPixels_==pixelHash)++stable_;else stable_=ready?1:0;lastPixels_=pixelHash;
        require(frames_.size()<=12,"Mode failed to reach 3 consecutive exact frames within12 observed frames");if(stable_<3)return;
        const auto name=names_[mode_],prefix=QString("generation-%1-%2").arg(cycle_).arg(name);const auto stableState=state(),resources=viewer_.diagnosticSnapshot();
        require(full.save(options_.directory+"/"+prefix+"-window.png")&&pixels.save(options_.directory+"/"+prefix+"-viewport.png"),"Cannot save diagnostic capture");
        QJsonArray transitions;for(int i=0;i<frames_.size();++i){auto delta=difference(frames_[i],pixels);delta["frame_index"]=i;delta["ready"]=modeFrames_[i].toObject()["ready"];transitions.append(delta);if(i==0||delta["state"]=="failed")require(frames_[i].save(options_.directory+QString("/%1-frame-%2.png").arg(prefix).arg(i)),"Cannot save transition capture");}
        QJsonObject record{{"mode",name},{"renderer_state",stableState},{"resources",resources},{"frames",modeFrames_},{"transitions_to_settled",transitions},{"stable_consecutive_frames",stable_},{"viewport_png",prefix+"-viewport.png"}};
        if(cycle_>0){QImage absolute;auto delta=difference(previousPixels_[mode_],pixels,&absolute);delta["mode"]=name;delta["resources_equal"]=previousResources_[mode_]==dataOnly(resources);delta["renderer_state_equal"]=previousStates_[mode_]==stableState;inputMismatch_|=!delta["resources_equal"].toBool()||!delta["renderer_state_equal"].toBool();
            if(delta["state"]=="failed")allEqual_=false;require(absolute.save(options_.directory+"/"+prefix+"-absolute-difference.png"),"Cannot save absolute difference");cycleDiffs_.append(delta);record["reload_difference"]=delta;
        }
        previousPixels_[mode_]=pixels;previousResources_[mode_]=dataOnly(resources);previousStates_[mode_]=stableState;
        auto modes=currentGeneration_["modes"].toArray();modes.append(record);currentGeneration_["modes"]=modes;
        if(inputMismatch_){finish(false,"Reload changed resource bytes or fixed render state; captured evidence retained");return;}
        if(++mode_<names_.size()){mode();return;}
        generations_.append(currentGeneration_);if(cycle_>0){cycles_.append(QJsonObject{{"reload_cycle",cycle_},{"modes",cycleDiffs_}});cycleDiffs_={};}save();
        if(cycle_==options_.cycles){finish(true,{});return;}
        ++cycle_;capturing_=false;loaded_=false;controller_.openArtifact(options_.artifact);
    }
    Controller &controller_;Viewer &viewer_;ReloadDiagnosticOptions options_;std::unique_ptr<DiagnosticScene> scene_;QTimer timer_;QElapsedTimer clock_;QFutureWatcher<QJsonObject> hashes_;
    QJsonObject report_,currentArtifact_,currentGeneration_,originalFiles_;QJsonArray generations_,cycles_,discarded_,modeFrames_,cycleDiffs_,loadEvents_;QList<QImage> frames_;
    const QStringList names_{"solid","captured-unlit","neutral-normal-off","neutral-normal-on","neutral-ao-off","native-wire","triangle-wire"};
    QImage previousPixels_[7];QJsonObject previousResources_[7],previousStates_[7];QString lastPixels_;int cycle_=0,mode_=0,stable_=0;quint64 expectedGeneration_=0;bool loaded_=false,capturing_=false,finished_=false,allEqual_=true,inputMismatch_=false;
};

// Separate small-project UI regression; it does not consume a Buddha reload cycle.
class IntegrityAcceptance : public QObject {
public:
    IntegrityAcceptance(Controller &controller,Viewer &viewer,QQmlApplicationEngine &engine,IntegrityAcceptanceOptions options):controller_(controller),viewer_(viewer),options_(std::move(options)){
        require(!options_.corruptArtifacts.isEmpty()&&options_.corruptArtifacts.size()<=3,"Integrity acceptance needs1..3 corrupt test copies");require(!QFileInfo::exists(options_.directory)&&QDir().mkpath(options_.directory),"Integrity acceptance needs a new output directory");
        require(!engine.rootObjects().isEmpty(),"Missing integrity QML root");scene_=std::make_unique<DiagnosticScene>(qobject_cast<QQuickWindow*>(engine.rootObjects().first()));clock_.start();
        report_={{"schema_version",1},{"state","running"},{"executable_sha256",fileHash(QCoreApplication::applicationFilePath())},{"good_artifact_id",options_.goodArtifact},{"corrupt_artifact_ids",QJsonArray::fromStringList(options_.corruptArtifacts)},{"scope","Production controller and QML Verify action, real worker integrity results, hidden D3D11; isolated test copies only"},{"os_input_sent",false},{"os_windows_shown",false}};
        connect(&controller_,&Controller::artifactReady,this,[this](QJsonObject artifact){if(artifact["artifact_id"]==options_.goodArtifact)goodArtifact_=artifact;else finish(false,"Worker exposed a corrupt artifact descriptor");});
        connect(&viewer_,&Viewer::loaded,this,[this]{loaded_=true;});
        connect(&controller_,&Controller::rpcFailed,this,[this](QString method,QJsonObject error){if(phase_=="blocked-open"&&method=="artifact_info")blockedError_=error;});
        timer_.setInterval(80);connect(&timer_,&QTimer::timeout,this,[this]{try{step();}catch(const std::exception &e){finish(false,QString::fromUtf8(e.what()));}});timer_.start();
    }
private:
    QJsonObject artifactRecord(const QString &id){for(const auto &value:controller_.artifacts()){const auto record=QJsonObject::fromVariantMap(value.toMap());if(record["artifact_id"]==id)return record;}return {};}
    QObject *row(const QString &id){
        scene_->object("studioActivity")->setProperty("expanded",true);
        scene_->object("workspaceTabs")->setProperty("currentIndex",1);auto *list=scene_->object("artifactList");require(QMetaObject::invokeMethod(list,"showArtifact",Q_ARG(QVariant,QVariant(id))),"Cannot position production artifact list");scene_->frame();
        QJsonArray visualIds;QObject *found=nullptr;for(auto *candidate:scene_->visualObjects("artifactRowDelegate")){const auto actual=candidate->property("artifactId").toString();visualIds.append(actual);if(actual==id)found=candidate;}
        report_["artifact_list_diagnostics"]=QJsonObject{{"requested_id",id},{"visual_artifact_ids",visualIds},{"list",properties(list,{"count","width","height","visible","contentHeight","currentIndex"})},{"QObject_row_count",scene_->objects("artifactRowDelegate").size()}};return found;
    }
    void verify(const QString &id,const QString &phase){auto *item=row(id);if(!item)return;auto *button=item->findChild<QObject*>("verifyArtifactButton");require(button&&button->property("enabled").toBool(),"Production integrity button is disabled");previousJob_=controller_.selectedJob();phase_=phase;require(QMetaObject::invokeMethod(button,"clicked"),"Cannot invoke production Verify integrity action");}
    QJsonObject terminalJob(){if(controller_.selectedJob().isEmpty()||controller_.selectedJob()==previousJob_)return {};for(const auto &value:controller_.jobs()){const auto job=QJsonObject::fromVariantMap(value.toMap());if(job["job_id"]!=controller_.selectedJob())continue;require(job["type"]=="verify_artifact","UI submitted a different integrity operation");const auto state=job["state"].toString();require(state!="failed"&&state!="cancelled"&&state!="interrupted","Integrity inspection job failed");if(state=="succeeded")return job;}return {};}
    void step(){
        require(clock_.elapsed()<options_.timeoutSeconds*1000,"Integrity UI acceptance timed out");
        if(phase_=="initial"&&loaded_){require(viewer_.loadedArtifactId()==options_.goodArtifact&&!viewer_.parts().isEmpty(),"Good initial artifact was not loaded");originalData_=dataOnly(viewer_.diagnosticSnapshot());before_=viewerArtifactHashes(goodArtifact_);require(!before_.isEmpty()&&!before_.contains("error"),"Good input inventory failed");phase_="select-bad";}
        if(phase_=="select-bad"){
            loaded_=false;blockedError_={};phase_="blocked-open";controller_.openArtifact(options_.corruptArtifacts[index_]);require(viewer_.parts().isEmpty()&&controller_.selectedArtifactId().isEmpty(),"Selecting an unchecked artifact retained the previous model");
        }else if(phase_=="blocked-open"&&!blockedError_.isEmpty()){
            require(QJsonDocument(blockedError_).toJson().contains("ARTIFACT_INTEGRITY_BLOCKED"),"Unexpected worker error for corrupt artifact");require(viewer_.parts().isEmpty()&&controller_.selectedArtifactId().isEmpty(),"Failed artifact open displayed an old model");phase_="verify-bad";
        }else if(phase_=="verify-bad"){
            const auto record=artifactRecord(options_.corruptArtifacts[index_]);if(record.isEmpty()||record["integrity"].toObject()["state"]!="corrupt")return;
            require(record["state"]=="ready"&&record["effective_usability"].isBool()&&!record["effective_usability"].toBool(),"Integrity overwrote publication history or did not block use");
            auto *item=row(options_.corruptArtifacts[index_]);if(!item)return;auto *open=item->findChild<QObject*>("openArtifactButton");auto *label=item->findChild<QObject*>("artifactIntegrityStatus");require(open&&!open->property("enabled").toBool()&&label&&label->property("text").toString().contains("corrupt"),"Corrupt artifact is not visibly blocked by production UI");verify(options_.corruptArtifacts[index_],"bad-job");
        }else if(phase_=="bad-job"){
            const auto job=terminalJob();if(job.isEmpty())return;const auto integrity=job["result"].toObject()["integrity"].toObject();require(integrity["state"]=="corrupt"&&integrity["effective_usability"].isBool()&&!integrity["effective_usability"].toBool(),"Verify action did not report unusable corrupt files");
            cases_.append(QJsonObject{{"artifact_id",options_.corruptArtifacts[index_]},{"open_error",blockedError_},{"previous_model_cleared",true},{"publication_state_preserved","ready"},{"verify_job",job},{"state","passed"}});
            const auto frame=scene_->frame();require(frame.save(options_.directory+QString("/corrupt-%1-ui.png").arg(index_)),"Cannot save integrity UI capture");loaded_=false;phase_="restore";controller_.openArtifact(options_.goodArtifact);
        }else if(phase_=="restore"&&loaded_){
            require(viewer_.loadedArtifactId()==options_.goodArtifact&&dataOnly(viewer_.diagnosticSnapshot())==originalData_,"Restored good artifact differs from original");if(++index_<options_.corruptArtifacts.size())phase_="select-bad";else phase_="verify-good";
        }else if(phase_=="verify-good")verify(options_.goodArtifact,"good-job");
        else if(phase_=="good-job"){
            const auto job=terminalJob();if(job.isEmpty())return;const auto integrity=job["result"].toObject()["integrity"].toObject();require(integrity["state"]=="passed"&&integrity["effective_usability"].toBool(),"Good artifact verification failed");
            const auto after=viewerArtifactHashes(goodArtifact_);require(after==before_,"UI verification modified good source files");report_["good_verify_job"]=job;report_["good_hashes_before"]=before_;report_["good_hashes_after"]=after;finish(true,{});
        }
    }
    void finish(bool okay,const QString &error){if(finished_)return;finished_=true;timer_.stop();report_["state"]=okay?"passed":"failed";report_["error"]=error;report_["phase"]=phase_;report_["cases"]=cases_;report_["elapsed_ms"]=clock_.elapsed();report_["last_worker_error"]=controller_.error();report_["last_viewer_error"]=viewer_.error();report_["request_identity"]=controller_.diagnosticIdentity();report_["last_blocked_error"]=blockedError_;report_["visible_parts"]=viewer_.parts().size();report_["last_artifacts"]=QJsonArray::fromVariantList(controller_.artifacts());QSaveFile file(options_.directory+"/report.json");file.setDirectWriteFallback(false);const auto bytes=QJsonDocument(report_).toJson();if(!file.open(QIODevice::WriteOnly)||file.write(bytes)!=bytes.size()||!file.commit())okay=false;qInfo().noquote()<<"Integrity UI acceptance report:"<<options_.directory+"/report.json";QCoreApplication::exit(okay?0:8);}
    Controller &controller_;Viewer &viewer_;IntegrityAcceptanceOptions options_;std::unique_ptr<DiagnosticScene> scene_;QTimer timer_;QElapsedTimer clock_;
    QJsonObject report_,goodArtifact_,originalData_,before_,blockedError_;QJsonArray cases_;QString phase_="initial",previousJob_;int index_=0;bool loaded_=false,finished_=false;
};
}
std::unique_ptr<QObject> beginReloadDiagnostics(Controller &controller,Viewer &viewer,QQmlApplicationEngine &engine,const ReloadDiagnosticOptions &options){return std::make_unique<ReloadDiagnostics>(controller,viewer,engine,options);}
std::unique_ptr<QObject> beginIntegrityAcceptance(Controller &controller,Viewer &viewer,QQmlApplicationEngine &engine,const IntegrityAcceptanceOptions &options){return std::make_unique<IntegrityAcceptance>(controller,viewer,engine,options);}
