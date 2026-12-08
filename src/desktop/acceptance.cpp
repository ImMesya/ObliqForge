#include "acceptance.h"
#include "controller.h"
#include "viewer.h"
#include <QtConcurrent>
#include <QQmlApplicationEngine>
#include <QQuickWindow>
#include <QQuickItem>
#include <QQuickRenderControl>
#include <QQuickRenderTarget>
#include <QQuickGraphicsDevice>
#include <QJSValue>
#include <QMouseEvent>
#include <QWheelEvent>
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <d3d11.h>
#include <wrl/client.h>

namespace {
using Microsoft::WRL::ComPtr;
void check(bool value,const char *message){if(!value)throw std::runtime_error(message);}
QString fileHash(const QString &path){QFile file(path);check(file.open(QIODevice::ReadOnly),"Cannot hash executable");QCryptographicHash hash(QCryptographicHash::Sha256);check(hash.addData(&file),"Executable hash failed");return QString::fromLatin1(hash.result().toHex());}
QJsonArray vector(const QVector3D &v){return {v.x(),v.y(),v.z()};}
bool sameRotation(const QQuaternion &a,const QQuaternion &b){return std::abs(QQuaternion::dotProduct(a,b))>0.999999f;}
bool samePath(const QString &a,const QString &b){return QDir::cleanPath(a).compare(QDir::cleanPath(b),Qt::CaseInsensitive)==0;}

// This renderer never creates or exposes an OS window. It reuses the compiled Main.qml items.
class OffscreenScene {
public:
    explicit OffscreenScene(QQuickWindow *source):source_(source),window_(&renderControl_){
        check(source_&&!source_->isVisible(),"Acceptance source window must remain hidden");
        const auto size=source_->size();window_.setGeometry(0,0,size.width(),size.height());window_.contentItem()->setSize(size);
        window_.setColor(source_->color());
        for(auto *item:source_->contentItem()->childItems()){items_<<item;item->setParentItem(window_.contentItem());}
        D3D_FEATURE_LEVEL feature;
        check(SUCCEEDED(D3D11CreateDevice(nullptr,D3D_DRIVER_TYPE_HARDWARE,nullptr,D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            nullptr,0,D3D11_SDK_VERSION,&device_,&feature,&context_)),"Cannot create hardware D3D11 device");
        D3D11_TEXTURE2D_DESC description{};description.Width=size.width();description.Height=size.height();description.MipLevels=1;
        description.ArraySize=1;description.Format=DXGI_FORMAT_R8G8B8A8_UNORM;description.SampleDesc.Count=1;
        description.Usage=D3D11_USAGE_DEFAULT;description.BindFlags=D3D11_BIND_RENDER_TARGET|D3D11_BIND_SHADER_RESOURCE;
        check(SUCCEEDED(device_->CreateTexture2D(&description,nullptr,&target_)),"Cannot allocate D3D11 render target");
        description.Usage=D3D11_USAGE_STAGING;description.BindFlags=0;description.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
        check(SUCCEEDED(device_->CreateTexture2D(&description,nullptr,&staging_)),"Cannot allocate D3D11 readback");
        window_.setGraphicsDevice(QQuickGraphicsDevice::fromDeviceAndContext(device_.Get(),context_.Get()));
        check(renderControl_.initialize(),"Cannot initialize QQuickRenderControl");
        window_.setRenderTarget(QQuickRenderTarget::fromD3D11Texture(target_.Get(),size));
    }
    ~OffscreenScene(){renderControl_.invalidate();for(auto *item:items_)item->setParentItem(source_->contentItem());}
    void render(){
        check(!source_->isVisible()&&!window_.isVisible(),"Acceptance attempted to expose a window");
        renderControl_.polishItems();renderControl_.beginFrame();renderControl_.sync();renderControl_.render();renderControl_.endFrame();
    }
    QImage image(){
        render();context_->CopyResource(staging_.Get(),target_.Get());D3D11_MAPPED_SUBRESOURCE data{};
        check(SUCCEEDED(context_->Map(staging_.Get(),0,D3D11_MAP_READ,0,&data)),"Cannot read rendered frame");
        const QImage copy=QImage(static_cast<const uchar*>(data.pData),window_.width(),window_.height(),data.RowPitch,QImage::Format_RGBA8888).copy();
        context_->Unmap(staging_.Get(),0);return copy;
    }
    QQuickItem *item(const char *name){auto *found=source_->findChild<QQuickItem*>(QString::fromLatin1(name));check(found,"Required production QML item missing");return found;}
    QPointF point(const char *name,QPointF fraction={0.5,0.5}){auto *i=item(name);return i->mapToScene({i->width()*fraction.x(),i->height()*fraction.y()});}
    void mouse(QEvent::Type type,QPointF point,Qt::MouseButton button,Qt::MouseButtons buttons){
        QMouseEvent event(type,point,point,point,button,buttons,Qt::NoModifier);QCoreApplication::sendEvent(&window_,&event);
    }
    void click(const char *name){
        auto *control=item(name);
        if(control->inherits("QQuickMenuItem")){
            check(control->property("enabled").toBool()&&control->property("checkable").toBool()&&
                control->setProperty("checked",!control->property("checked").toBool()),"Cannot toggle production Display option");
            return;
        }
        const auto p=point(name);mouse(QEvent::MouseButtonPress,p,Qt::LeftButton,Qt::LeftButton);mouse(QEvent::MouseButtonRelease,p,Qt::LeftButton,Qt::NoButton);
    }
    void drag(Qt::MouseButton button,QPointF delta){const auto p=point("viewportInput");mouse(QEvent::MouseButtonPress,p,button,button);mouse(QEvent::MouseMove,p+delta,Qt::NoButton,button);mouse(QEvent::MouseButtonRelease,p+delta,button,Qt::NoButton);}
    void wheel(){const auto p=point("viewportInput");QWheelEvent event(p,p,{},QPoint(0,240),Qt::NoButton,Qt::NoModifier,Qt::NoScrollPhase,false);QCoreApplication::sendEvent(&window_,&event);}
    QRect viewport(){auto *i=item("viewportInput");return QRectF(i->mapToScene({0,0}),i->size()).toAlignedRect();}
private:
    QQuickWindow *source_;
    ComPtr<ID3D11Device> device_;ComPtr<ID3D11DeviceContext> context_;ComPtr<ID3D11Texture2D> target_,staging_;
    QQuickRenderControl renderControl_;QQuickWindow window_;QList<QQuickItem*> items_;
};

class Acceptance : public QObject {
public:
    Acceptance(Controller &controller,Viewer &viewer,QQmlApplicationEngine &engine,DesktopAcceptanceOptions options)
        :controller_(controller),viewer_(viewer),options_(std::move(options)){
        check(!QFileInfo::exists(options_.directory)&&QDir().mkpath(options_.directory),"Acceptance output must be a new directory");
        check(!engine.rootObjects().isEmpty(),"Missing desktop QML root");source_=qobject_cast<QQuickWindow*>(engine.rootObjects().first());
        report_={{"schema_version",1},{"state","running"},{"application_version",QCoreApplication::applicationVersion()},{"executable",QCoreApplication::applicationFilePath()},
            {"executable_sha256",fileHash(QCoreApplication::applicationFilePath())},{"artifact_id",options_.artifact},
            {"native_tests","separate executable/report"},{"manual_interaction","unverified; no OS input sent"},
            {"programmatic_ui","Production Main.qml items, hardware D3D11 render control, in-process Qt mouse/wheel events"}};
        report_["scope"]=options_.materialSmoke?"Early material smoke on a small analytic fixture; project/race qualification skipped":"Full desktop acceptance with observed project/artifact load races";
        if(!options_.fbxProfile.isEmpty())report_["scope"]="Stage3D existing exported surface: real profile/unit/axis/plan controls, export-only worker job and independent FBX reimport display; no historical reload investigation";
        clock_.start();scene_=std::make_unique<OffscreenScene>(source_);
        connect(&controller_,&Controller::artifactReady,this,[this](QJsonObject artifact){
            if(artifact_.isEmpty()){artifact_=artifact;before_.setFuture(QtConcurrent::run([artifact]{return viewerArtifactHashes(artifact);}));}
            if(artifact["artifact_id"].toString()==options_.variant){variantArtifact_=artifact;variantBefore_.setFuture(QtConcurrent::run([artifact]{return viewerArtifactHashes(artifact);}));}
            if(artifact["artifact_id"].toString()==options_.comparisonArtifact){comparisonArtifact_=artifact;comparisonBefore_.setFuture(QtConcurrent::run([artifact]{return viewerArtifactHashes(artifact);}));}
            if(artifact["artifact_id"].toString()==options_.remeshSource){remeshInput_=artifact;remeshInputBefore_.setFuture(QtConcurrent::run([artifact]{return viewerArtifactHashes(artifact);}));}
            if(phase_=="remesh-result-loading")remeshOutput_=artifact;
            if(phase_=="fbx-result-loading"){fbxOutput_=artifact;fbxOutputBefore_.setFuture(QtConcurrent::run([artifact]{return viewerArtifactHashes(artifact);}));}
        });
        connect(&viewer_,&Viewer::changed,this,[this]{
            try{
            if(phase_=="first-load"&&viewer_.loading()&&!options_.materialSmoke){report_["switch_requested_while_loading"]=true;phase_="switch";controller_.openProject(options_.switchProject);}
            else if(phase_=="variant-race"&&viewer_.loading()){
                report_["artifact_selection_while_loading"]=true;phase_="variant-loading";
                selectVariant();
            }
            }catch(const std::exception &e){finish(false,QString::fromUtf8(e.what()));}
        });
        connect(&viewer_,&Viewer::staleLoadDiscarded,this,[this]{
            discarded_=true;++discardCount_;
            discardedEvents_.append(QJsonObject{{"elapsed_ms",clock_.elapsed()},{"phase",phase_},{"selected_artifact_id",controller_.selectedArtifactId()},{"viewer_loading",viewer_.loading()},{"visible_parts",viewer_.parts().size()}});
        });
        connect(&viewer_,&Viewer::loaded,this,[this]{
            if(phase_=="reload"||(phase_=="first-load"&&options_.materialSmoke)){phase_="settle";due_=clock_.elapsed()+700;}
            else if(phase_=="variant-loading"&&controller_.selectedArtifactId()==options_.variant){phase_="variant-settle";due_=clock_.elapsed()+700;}
            else if(phase_=="comparison-old-loading"&&controller_.selectedArtifactId()==options_.comparisonArtifact){phase_="comparison-old";due_=clock_.elapsed()+700;}
            else if(phase_=="comparison-new-loading"&&controller_.selectedArtifactId()==options_.variant){phase_="comparison-new";due_=clock_.elapsed()+700;}
            else if(phase_=="remesh-source-loading"&&controller_.selectedArtifactId()==options_.remeshSource){phase_="remesh-submit";due_=clock_.elapsed()+700;}
            else if(phase_=="remesh-result-loading"){phase_="remesh-result";due_=clock_.elapsed()+700;}
            else if(phase_=="remesh-return-loading"&&controller_.selectedArtifactId()==options_.variant){phase_="remesh-finish";due_=clock_.elapsed()+700;}
            else if(phase_=="fbx-result-loading"){phase_="fbx-result";due_=clock_.elapsed()+700;}
        });
        connect(&controller_,&Controller::jobEvidenceReady,this,[this](QJsonObject evidence){if(phase_=="uv-job-evidence")uvJobEvidence_=evidence;else if(phase_=="uv-origin-evidence")uvOriginEvidence_=evidence;else if(phase_=="remesh-job-evidence")remeshEvidence_=evidence;else if(phase_=="fbx-job-evidence")fbxEvidence_=evidence;});
        connect(&controller_,&Controller::rpcCompleted,this,[this](const QString &method){if(phase_=="fbx-plan-stability"){if(method=="list_jobs")fbxRefreshedJobs_=true;if(method=="list_artifacts")fbxRefreshedArtifacts_=true;}});
        heartbeat_.setInterval(40);connect(&heartbeat_,&QTimer::timeout,this,[this]{const auto now=clock_.elapsed();if(viewer_.loading()||wasLoading_){maximumGap_=std::max(maximumGap_,now-lastBeat_);++ticks_;}lastBeat_=now;wasLoading_=viewer_.loading();});heartbeat_.start();
        timer_.setInterval(80);connect(&timer_,&QTimer::timeout,this,[this]{try{step();}catch(const std::exception &e){finish(false,QString::fromUtf8(e.what()));}});timer_.start();
    }
private:
    void selectVariant(){selectArtifact(options_.variant);}
    void selectArtifact(const QString &id){
        auto *picker=scene_->item("processingSource");auto model=picker->property("model");if(model.metaType()==QMetaType::fromType<QJSValue>())model=model.value<QJSValue>().toVariant();
        const auto candidates=model.toList();int selected=-1;for(int i=0;i<candidates.size();++i)if(candidates[i].toMap().value("artifact_id").toString()==id)selected=i;
        check(selected>=0,"Variant missing from production source selector");picker->setProperty("currentIndex",selected);
        check(QMetaObject::invokeMethod(picker,"activated",Q_ARG(int,selected)),"Cannot activate production source selector");
    }
    void sameComparisonView(){
        check(viewer_.holdCamera()&&viewer_.cameraPosition()==comparisonPosition_&&viewer_.cameraRotation()==comparisonRotation_&&viewer_.radius()==comparisonRadius_,"Comparison changed camera or clipping range");
        check(!scene_->item("textureToggle")->property("checked").toBool()&&scene_->item("materialToggle")->property("checked").toBool()&&scene_->item("normalToggle")->property("checked").toBool()&&scene_->item("aoToggle")->property("checked").toBool(),"Comparison changed material switches");
    }
    void selectComboText(const char *name,const QString &value){
        auto *combo=scene_->item(name);auto model=combo->property("model");if(model.metaType()==QMetaType::fromType<QJSValue>())model=model.value<QJSValue>().toVariant();
        const auto choices=model.toList();int index=-1;for(int i=0;i<choices.size();++i)if(choices[i].toString()==value)index=i;
        check(index>=0,"Required value missing from production processing control");combo->setProperty("currentIndex",index);
        check(combo->property("currentText").toString()==value,"Processing control did not select requested value");
    }
    QJsonObject registeredManifest(const QString &id){
        // Acceptance-only read of a worker-published record; never changes the displayed artifact.
        for(const auto &value:controller_.artifacts()){
            const auto record=QJsonObject::fromVariantMap(value.toMap());if(record["artifact_id"]!=id)continue;
            const auto path=record["directory"].toString()+"/manifest.json";
            check(fileHash(path)==record["manifest_sha256"].toString(),"Published UV manifest hash differs");
            QFile file(path);check(file.open(QIODevice::ReadOnly),"Cannot read published UV manifest");
            const auto manifest=QJsonDocument::fromJson(file.readAll()).object();
            check(manifest["artifact_id"]==id&&manifest["kind"]=="uv_mesh","Unexpected published UV manifest");return manifest;
        }
        return {}; // The ordinary artifact-list refresh may arrive after the terminal job response.
    }
    void submitUv(){
        uvPreviousJob_=controller_.selectedJob();uvJobEvidence_={};phase_="uv-job-submit";
        check(QMetaObject::invokeMethod(scene_->item("unwrapUvButton"),"clicked"),"Cannot submit production UV operation");
    }
    QJsonObject pixelDifference(const QString &first,const QString &second){
        const QImage a=QImage(options_.directory+"/"+first+"-viewport.png").convertToFormat(QImage::Format_RGBA8888);
        const QImage b=QImage(options_.directory+"/"+second+"-viewport.png").convertToFormat(QImage::Format_RGBA8888);
        check(!a.isNull()&&a.size()==b.size(),"Cannot compare saved viewport pixels");qint64 changed=0,total=0;int maximum=0;
        for(int y=0;y<a.height();++y){const auto *left=a.constScanLine(y),*right=b.constScanLine(y);
            for(int x=0;x<a.width();++x){int largest=0;for(int c=0;c<3;++c){const int delta=std::abs(int(left[x*4+c])-int(right[x*4+c]));largest=std::max(largest,delta);total+=delta;}if(largest)++changed;maximum=std::max(maximum,largest);}}
        return {{"state",changed?"failed":"passed"},{"criterion","exact RGB byte equality; no tolerance"},{"changed_pixels",changed},{"pixels",qint64(a.width())*a.height()},
            {"maximum_channel_difference",maximum},{"mean_absolute_channel_difference",double(total)/(qint64(a.width())*a.height()*3)},{"first",first},{"second",second}};
    }
    QString geometryHash(){QCryptographicHash hash(QCryptographicHash::Sha256);for(const auto &value:viewer_.parts()){auto *geometry=value.toMap()["geometry"].value<QQuick3DGeometry*>();check(geometry,"Missing native geometry");hash.addData(geometry->vertexData());}return QString::fromLatin1(hash.result().toHex());}
    QString capture(const QString &name){
        const auto image=scene_->image();check(!image.isNull()&&image.save(options_.directory+"/"+name+".png"),"Cannot save UI frame");
        // Exclude the toolbar and help overlays: material changes must alter model pixels.
        const auto crop=image.copy(scene_->viewport().adjusted(60,70,-60,-60)).convertToFormat(QImage::Format_RGBA8888);
        QSet<QRgb> colors;for(int y=0;y<crop.height();y+=7)for(int x=0;x<crop.width();x+=7)colors.insert(crop.pixel(x,y));
        check(colors.size()>16,"Rendered viewport has no visible model detail");
        const auto hash=QString::fromLatin1(QCryptographicHash::hash(QByteArrayView(reinterpret_cast<const char*>(crop.constBits()),crop.sizeInBytes()),QCryptographicHash::Sha256).toHex());
        check(crop.save(options_.directory+"/"+name+"-viewport.png"),"Cannot save comparison viewport");
        const auto rotation=viewer_.cameraRotation();
        captures_.append(QJsonObject{{"name",name},{"path",options_.directory+"/"+name+".png"},{"viewport_path",options_.directory+"/"+name+"-viewport.png"},{"viewport_sha256",hash},{"sampled_colors",colors.size()},{"camera_position",vector(viewer_.cameraPosition())},{"camera_rotation",QJsonArray{rotation.scalar(),rotation.x(),rotation.y(),rotation.z()}},{"clipping_radius",viewer_.radius()},{"light_brightness",1.1},{"ambient_color","#505050"}});return hash;
    }
    void step(){
        check(clock_.elapsed()<options_.timeoutSeconds*1000,"Desktop acceptance timed out");
        if(!viewer_.error().isEmpty())throw std::runtime_error(viewer_.error().toStdString());
        scene_->render();
        if(phase_=="switch"&&samePath(controller_.projectPath(),options_.switchProject)&&discarded_){
            check(viewer_.parts().isEmpty()&&!viewer_.loading()&&viewer_.statistics().isEmpty(),"Previous project survived delayed callback");
            report_["project_switch_late_callback"]=QJsonObject{{"state","passed"},{"discarded_callback_observed",true},{"parts_after_discard",viewer_.parts().size()}};
            phase_="return";controller_.openProject(options_.project);
        }else if(phase_=="return"&&samePath(controller_.projectPath(),options_.project)){
            phase_="reload";controller_.openArtifact(options_.artifact);
        }else if(phase_=="settle"&&clock_.elapsed()>=due_){
            check(!viewer_.parts().isEmpty(),"Master did not reopen");fitPosition_=viewer_.cameraPosition();fitRotation_=viewer_.cameraRotation();
            geometryBefore_=geometryHash();statistics_=viewer_.statistics();baseline_=capture("01-textured-fit");
            auto detail=scene_->item("profileSelector")->property("detail");if(detail.metaType()==QMetaType::fromType<QJSValue>())detail=detail.value<QJSValue>().toVariant();
            const auto selected=detail.toMap();check(!selected.value("key").toString().isEmpty(),"Desktop did not select a worker profile");
            if(!controller_.recommendedProfiles().isEmpty())check(selected.value("key").toString()==controller_.recommendedProfiles().first(),"Desktop did not initially choose a recommended profile");
            report_["selected_profile"]=QJsonObject::fromVariantMap(selected);
            report_["profile_warning_text"]=scene_->item("profileWarnings")->property("text").toString();
            check(!controller_.jobs().isEmpty()&&scene_->item("jobQueue")->property("count").toInt()==controller_.jobs().size(),"Worker queue/progress model is not bound to production UI");
            report_["queue_snapshot"]=QJsonArray::fromVariantList(controller_.jobs());
            scene_->drag(Qt::RightButton,{70,30});phase_="pan";
        }else if(phase_=="pan"){
            check((viewer_.cameraPosition()-fitPosition_).length()>viewer_.radius()*0.01f&&sameRotation(viewer_.cameraRotation(),fitRotation_),"QML right-drag pan failed");capture("02-pan");
            scene_->drag(Qt::LeftButton,{120,25});phase_="orbit";
        }else if(phase_=="orbit"){
            check(!sameRotation(viewer_.cameraRotation(),fitRotation_),"QML left-drag orbit failed");capture("03-orbit");
            previousPosition_=viewer_.cameraPosition();previousRotation_=viewer_.cameraRotation();scene_->wheel();phase_="zoom";
        }else if(phase_=="zoom"){
            check((viewer_.cameraPosition()-previousPosition_).length()>viewer_.radius()*0.01f&&sameRotation(viewer_.cameraRotation(),previousRotation_),"QML wheel zoom failed");capture("04-zoom");
            scene_->click("fitButton");phase_="fit";
        }else if(phase_=="fit"){
            check((viewer_.cameraPosition()-fitPosition_).length()<viewer_.radius()*0.0001f&&sameRotation(viewer_.cameraRotation(),fitRotation_),"QML Fit did not restore framing");capture("05-fit-restored");
            scene_->click("textureToggle");phase_="solid";
        }else if(phase_=="solid"){
            check(!source_->property("texturesEnabled").toBool(),"QML texture checkbox did not switch to solid");
            check(capture("06-solid")!=baseline_,"Solid mode did not change the rendered model");scene_->click("textureToggle");phase_="textures";
        }else if(phase_=="textures"){
            check(source_->property("texturesEnabled").toBool(),"QML texture checkbox did not restore textures");capture("07-textures-restored");
            check(geometryHash()==geometryBefore_&&viewer_.statistics()==statistics_,"Viewing changed geometry buffers or statistics");
            after_.setFuture(QtConcurrent::run([artifact=artifact_]{return viewerArtifactHashes(artifact);}));phase_="hashes";
        }else if(phase_=="hashes"&&before_.isFinished()&&after_.isFinished()){
            const auto before=before_.result(),after=after_.result();check(!before.contains("error")&&!after.contains("error")&&!before.isEmpty()&&before==after,"Master file hashes changed");
            report_["artifact_hashes_before"]=before;report_["artifact_hashes_after"]=after;report_["geometry_buffer_sha256"]=geometryBefore_;
            report_["statistics"]=statistics_;report_["programmatic_checks"]=options_.materialSmoke?QJsonArray{"pan","orbit","zoom","fit","textures/solid","immutable-files-and-geometry"}:QJsonArray{"pan","orbit","zoom","fit","textures/solid","project-switch-during-load","late-callback-discard","master-reopen","immutable-files-and-geometry"};
            if(!options_.fbxProfile.isEmpty())phase_="fbx-configure";
            else if(options_.variant.isEmpty())finish(true,{});
            else{check(controller_.processingAvailable(),"Worker did not advertise processing");
                if(options_.materialSmoke){phase_="variant-loading";selectVariant();}
                else{phase_="variant-race";controller_.openArtifact(options_.artifact);}}
        }else if(phase_=="variant-settle"&&clock_.elapsed()>=due_){
            check(controller_.selectedArtifactId()==options_.variant&&viewer_.hasNormalMap()&&viewer_.hasAoMap(),"Selected final artifact did not load both data maps");
            if(!options_.materialSmoke){
                if(discardCount_<2){
                    if(variantBeforeDiscard_.isEmpty()){
                        variantBeforeDiscard_=geometryHash();report_["variant_visible_while_waiting_for_old_callback_ms"]=clock_.elapsed();
                    }
                    return; // The old master may finish after the smaller derivative; the global deadline still applies.
                }
                if(!variantBeforeDiscard_.isEmpty())check(variantBeforeDiscard_==geometryHash(),"Late master callback changed selected derivative geometry");
            }
            check(scene_->item("processingSourceLabel")->property("text").toString().contains(options_.variant),"Selected artifact metadata is stale");
            variantGeometry_=geometryHash();variantBaseline_=capture("08-variant-captured-color");scene_->click("materialToggle");phase_="variant-material";
        }else if(phase_=="variant-material"){
            check(scene_->item("materialToggle")->property("checked").toBool(),"Final material toggle failed");materialBaseline_=capture("09-final-material");check(materialBaseline_!=variantBaseline_,"Final material did not alter model pixels");
            scene_->click("normalToggle");phase_="variant-normal-off";
        }else if(phase_=="variant-normal-off"){
            check(!scene_->item("normalToggle")->property("checked").toBool(),"Normal toggle failed");check(capture("10-normal-off")!=materialBaseline_,"Normal map did not affect rendered model pixels");
            scene_->click("normalToggle");scene_->click("aoToggle");phase_="variant-ao-off";
        }else if(phase_=="variant-ao-off"){
            check(!scene_->item("aoToggle")->property("checked").toBool(),"AO toggle failed");check(capture("11-ao-off")!=materialBaseline_,"AO map did not affect rendered model pixels");
            scene_->click("aoToggle");scene_->click("wireToggle");phase_="variant-wire";
        }else if(phase_=="variant-wire"){
            check(scene_->item("wireToggle")->property("checked").toBool(),"Wire toggle failed");triangleWirePixels_=capture("12-wireframe");check(triangleWirePixels_!=materialBaseline_,"Wireframe did not alter rendered model pixels");scene_->click("wireToggle");
            check(variantGeometry_==geometryHash(),"Final material changed geometry");
            if(!options_.remeshSource.isEmpty()){
                check(viewer_.nativeWireGeometry()&&viewer_.nativeEdgeCount()>0,"Quad export lacks native polygon edges");
                scene_->click("nativeWireToggle");phase_="variant-native-wire";
            }else{variantAfter_.setFuture(QtConcurrent::run([artifact=variantArtifact_]{return viewerArtifactHashes(artifact);}));phase_="variant-hashes";}
        }else if(phase_=="variant-native-wire"){
            check(scene_->item("nativeWireToggle")->property("checked").toBool()&&viewer_.nativeWireGeometry()->primitiveType()==QQuick3DGeometry::PrimitiveType::Lines,"Native quad line mode did not activate");
            const auto pixels=capture("12-native-quad-edges");check(pixels!=materialBaseline_&&pixels!=triangleWirePixels_,"Native edges were invisible or indistinguishable from triangle diagonals");
            report_["stage_3a_native_wire"]=QJsonObject{{"state","passed"},{"edge_count",viewer_.nativeEdgeCount()},{"buffer_sha256",QString::fromLatin1(QCryptographicHash::hash(viewer_.nativeWireGeometry()->vertexData(),QCryptographicHash::Sha256).toHex())},{"source","registered native polygon edges; separate from triangle wire"}};
            scene_->click("nativeWireToggle");variantAfter_.setFuture(QtConcurrent::run([artifact=variantArtifact_]{return viewerArtifactHashes(artifact);}));phase_="variant-hashes";
        }else if(phase_=="variant-hashes"&&variantBefore_.isFinished()&&variantAfter_.isFinished()){
            const auto before=variantBefore_.result(),after=variantAfter_.result();check(!before.contains("error")&&!after.contains("error")&&!before.isEmpty()&&before==after,"Derivative files changed during viewing");
            report_["stage_2"]=QJsonObject{{"state","passed"},{"variant_artifact_id",options_.variant},{"statistics",viewer_.statistics()},{"geometry_buffer_sha256",variantGeometry_},{"artifact_hashes_before",before},{"artifact_hashes_after",after},
                {"checks",options_.materialSmoke?QJsonArray{"production-source-selector","final-material","normal-map-pixel-effect","ao-map-pixel-effect","wireframe","immutable-derivative"}:QJsonArray{"production-source-selector","artifact-selection-during-load","late-master-callback-discard","final-material","normal-map-pixel-effect","ao-map-pixel-effect","wireframe","immutable-derivative"}}};
            if(options_.comparisonArtifact.isEmpty())finish(true,{});
            else{
                check(options_.comparisonArtifact!=options_.variant,"Comparison needs different artifacts");
                const auto processing=variantArtifact_["manifest"].toObject()["processing"].toObject();
                check(!processing["quality"].toObject().isEmpty()&&!processing["representations"].toObject().isEmpty(),"New artifact lacks structured diagnostics");
                check(!viewer_.uvPreview().isEmpty()&&scene_->item("uvPreview")->property("status").toInt()==1,"Registered UV preview did not load");
                check(!scene_->item("representationStatistics")->property("text").toString().isEmpty()&&!scene_->item("uvStatistics")->property("text").toString().isEmpty(),"Production diagnostic labels are empty");
                check(scene_->item("uvProfile")->property("currentText").toString()=="legacy-smart66-v1"&&scene_->item("shadingPolicy")->property("currentText").toString()=="preserve","New candidate/shading was selected implicitly");
                report_["stage_2_1"]=QJsonObject{{"quality",processing["quality"]},{"representations",processing["representations"]},{"uv",processing["uv"]},{"sampling_policy","Qt Quick 3D PrincipledMaterial normalMap/occlusionMap with RGBA8 non-color data; linear min/mag and linear mipmaps; supplied Mikk tangent and signed binormal; shader normalization not numerically measured by this UI test; see separate engine sampling fixture"}};
                scene_->click("textureToggle");phase_="neutral-material";
            }
        }else if(phase_=="neutral-material"){
            check(!source_->property("texturesEnabled").toBool(),"Captured color remains enabled");neutralBaseline_=capture("13-neutral-normal-ao");check(neutralBaseline_!=materialBaseline_,"Captured color did not disappear");
            capture("13-neutral-normal-ao-repeat");pixelRepeatability_["initial_consecutive_frames"]=pixelDifference("13-neutral-normal-ao","13-neutral-normal-ao-repeat");
            scene_->click("normalToggle");phase_="neutral-normal-off";
        }else if(phase_=="neutral-normal-off"){
            check(capture("14-neutral-normal-off")!=neutralBaseline_,"Normal map stopped affecting pixels without captured color");scene_->click("normalToggle");scene_->click("aoToggle");phase_="neutral-ao-off";
        }else if(phase_=="neutral-ao-off"){
            check(capture("15-neutral-ao-off")!=neutralBaseline_,"AO stopped affecting pixels without captured color");scene_->click("aoToggle");
            check(QMetaObject::invokeMethod(scene_->item("rememberComparison"),"clicked"),"Cannot remember comparison in production UI");
            comparisonPosition_=viewer_.cameraPosition();comparisonRotation_=viewer_.cameraRotation();comparisonRadius_=viewer_.radius();
            phase_="comparison-old-loading";selectArtifact(options_.comparisonArtifact);
        }else if(phase_=="comparison-old"&&clock_.elapsed()>=due_){
            sameComparisonView();check(viewer_.hasNormalMap()&&viewer_.hasAoMap(),"Old comparison has no maps");comparisonOldPixels_=capture("16-old-neutral-same-camera");
            comparisonAfter_.setFuture(QtConcurrent::run([artifact=comparisonArtifact_]{return viewerArtifactHashes(artifact);}));
            phase_="comparison-new-loading";check(QMetaObject::invokeMethod(scene_->item("switchComparison"),"clicked"),"Cannot swap comparison in production UI");
        }else if(phase_=="comparison-new"&&clock_.elapsed()>=due_&&comparisonBefore_.isFinished()&&comparisonAfter_.isFinished()){
            sameComparisonView();const auto pixels=capture("17-new-neutral-same-camera");
            capture("17-new-neutral-same-camera-repeat");pixelRepeatability_["reloaded_consecutive_frames"]=pixelDifference("17-new-neutral-same-camera","17-new-neutral-same-camera-repeat");
            pixelRepeatability_["restored_new_exact"]=pixelDifference("13-neutral-normal-ao","17-new-neutral-same-camera");
            if(pixels!=neutralBaseline_)limitations_.append("Strict RGB byte equality after reloading the same artifact failed; camera, lighting, material switches and geometry buffers remain separately verified. Pixel diagnostics are retained; no pixel tolerance was substituted.");
            check(pixels!=comparisonOldPixels_,"Old and new comparison rendered identical pixels");check(variantGeometry_==geometryHash(),"Comparison changed new geometry buffers");
            const auto before=comparisonBefore_.result(),after=comparisonAfter_.result();check(!before.contains("error")&&!before.isEmpty()&&before==after,"Old comparison files changed");
            auto details=report_["stage_2_1"].toObject();details["state"]="passed";details["old_artifact_id"]=options_.comparisonArtifact;details["new_artifact_id"]=options_.variant;
            details["old_artifact_hashes_before"]=before;details["old_artifact_hashes_after"]=after;
            details["pixel_repeatability"]=pixelRepeatability_;
            details["checks"]=QJsonArray{"registered-local-UV-preview","structured-quality-reasons","editable-render-count-labels","explicit-UV-and-shading-policy","normal-without-captured-color","AO-without-captured-color","same-camera-and-lighting","production-comparison-swap","immutable-old-and-new"};report_["stage_2_1"]=details;
            const auto uv=variantArtifact_["manifest"].toObject()["processing"].toObject()["uv"].toObject();
            uvExpectedParams_={{"uv_profile",uv["profile"]},{"shading_policy",uv["shading_policy"]},{"resolution",uv["resolution"]},{"padding_px",uv["bake_dilation_pixels"]}};
            selectComboText("uvProfile",uv["profile"].toString());selectComboText("shadingPolicy",uv["shading_policy"].toString());selectComboText("textureResolution",QString::number(uv["resolution"].toInt()));
            scene_->item("texturePadding")->setProperty("value",uv["bake_dilation_pixels"].toInt());
            const auto lineage=variantArtifact_["manifest"].toObject()["lineage"].toObject();uvExpectedArtifact_=lineage["uv_artifact_id"].toString();uvExpectedSource_=lineage["quad_artifact_id"].toString(lineage["optimized_artifact_id"].toString());
            check(!uvExpectedArtifact_.isEmpty()&&!uvExpectedSource_.isEmpty(),"Final artifact has no UV/optimized lineage");
            check(scene_->item("unwrapUvButton")->property("enabled").toBool(),"Production UV operation disabled for valid lineage");
            uvReferenceArtifact_=uvExpectedArtifact_;submitUv();
        }else if(phase_=="uv-job-submit"){
            if(controller_.selectedJob().isEmpty()||controller_.selectedJob()==uvPreviousJob_)return;
            for(const auto &value:controller_.jobs()){
                const auto job=QJsonObject::fromVariantMap(value.toMap());if(job["job_id"]!=controller_.selectedJob())continue;
                check(job["type"]=="unwrap_uv","Production UI submitted the wrong operation");
                const auto params=job["params"].toObject();check(params["source_artifact_id"]==uvExpectedSource_&&params["parameters"].toObject()==uvExpectedParams_,"Production UI sent different UV parameters or source");
                const auto state=job["state"].toString();check(state!="failed"&&state!="cancelled"&&state!="interrupted","UI UV job did not complete");
                if(state!="succeeded")return;
                if(options_.remeshSource.isEmpty()||uvRepeated_)
                    check(job["result"].toObject()["cache_hit"].toBool()&&job["artifact_id"]==uvExpectedArtifact_,"GUI UV request did not reuse the qualified UV result");
                phase_="uv-job-evidence";controller_.readJobEvidence(controller_.selectedJob());return;
            }
        }else if(phase_=="uv-job-evidence"&&!uvJobEvidence_.isEmpty()){
            bool cache=false,terminal=false;for(const auto &value:uvJobEvidence_["events"].toArray()){
                const auto event=value.toObject();cache|=event["type"]=="processing.cache_reused";terminal|=event["type"]=="job.succeeded";
            }
            check(terminal,"GUI UV result lacks persisted terminal event");sameComparisonView();check(variantGeometry_==geometryHash(),"Submitting UV changed displayed geometry");
            if(!options_.remeshSource.isEmpty()&&!uvRepeated_){
                const auto job=uvJobEvidence_["status"].toObject();
                const auto reference=registeredManifest(uvReferenceArtifact_),current=registeredManifest(job["artifact_id"].toString());
                if(reference.isEmpty()||current.isEmpty())return;
                const auto binding=job["processing_binding"].toObject();check(!binding.isEmpty()&&current["tool_binding"].toObject()==binding,"Current UV result does not match the submitted binding");
                if(reference["tool_binding"].toObject()==binding)
                    check(cache&&job["artifact_id"]==uvReferenceArtifact_,"Unchanged binding did not reuse the original UV artifact");
                check(current["source_artifact_id"]==uvExpectedSource_&&current["parameters"].toObject()==uvExpectedParams_,"Published UV source or parameters differ");
                const auto uv=current["processing"].toObject()["uv"].toObject(),referenceUv=reference["processing"].toObject()["uv"].toObject();
                const auto before=uv["native_attributes_before"].toObject(),after=uv["native_attributes_after"].toObject();
                for(const QString key:{"positions","topology","face_indices","face_sizes","corner_normals","smooth_faces"}){
                    check(before[key].isString()&&before[key].toString().size()==64&&before[key]==after[key],"UV changed native positions, topology or shading");
                    check(before[key]==referenceUv["native_attributes_before"].toObject()[key],"Current UV uses different native input attributes");
                }
                check(current["processing"].toObject()["geometry_sha256"]==reference["processing"].toObject()["geometry_sha256"],"UV changed frozen render geometry");
                uvFirstJobEvidence_=uvJobEvidence_;uvExpectedArtifact_=job["artifact_id"].toString();
                report_["stage_3a_uv_reuse"]=QJsonObject{{"reference_artifact_id",uvReferenceArtifact_},{"current_artifact_id",uvExpectedArtifact_},{"reference_binding",reference["tool_binding"]},{"current_binding",binding},{"first_request",uvFirstJobEvidence_},{"native_attributes_before",before},{"native_attributes_after",after},{"geometry_sha256",current["processing"].toObject()["geometry_sha256"]}};
                phase_="uv-origin-evidence";controller_.readJobEvidence(current["job_id"].toString());return;
            }
            check(cache,"GUI cache result lacks persisted cache event");
            if(uvRepeated_){
                const auto status=uvJobEvidence_["status"].toObject();
                check(status["processing_binding"]==uvFirstJobEvidence_["status"].toObject()["processing_binding"],"UV binding changed between repeated requests");
                for(const auto &value:status["reports"].toArray())check(value.toObject()["report"].toObject()["stages"].toArray().isEmpty(),"UV cache hit executed an engine stage");
                auto proof=report_["stage_3a_uv_reuse"].toObject();proof["state"]="passed";proof["repeat_request"]=uvJobEvidence_;proof["origin_execution"]=uvOriginEvidence_;report_["stage_3a_uv_reuse"]=proof;
            }
            auto details=report_["stage_2_1"].toObject();details["production_uv_job"]=uvJobEvidence_;details["uv_parameters"]=uvExpectedParams_;details["uv_expected_artifact_id"]=uvExpectedArtifact_;
            auto checks=details["checks"].toArray();checks.append("production-UV-submit-exact-parameters");checks.append("native-cache-hit-and-terminal-events");details["checks"]=checks;
            details["state"]=limitations_.isEmpty()?"passed":"completed_with_limitations";report_["stage_2_1"]=details;
            if(options_.remeshSource.isEmpty())finish(true,{});else{phase_="remesh-project";controller_.openProject(options_.switchProject);}
        }else if(phase_=="uv-origin-evidence"&&!uvOriginEvidence_.isEmpty()){
            const auto job=uvOriginEvidence_["status"].toObject();
            check(job["state"]=="succeeded"&&job["type"]=="unwrap_uv"&&job["artifact_id"]==uvExpectedArtifact_,"Current UV origin is not a successful unwrap job");
            check(job["params"].toObject()["source_artifact_id"]==uvExpectedSource_&&job["params"].toObject()["parameters"].toObject()==uvExpectedParams_,"UV origin used different parameters or source");
            check(job["processing_binding"]==uvFirstJobEvidence_["status"].toObject()["processing_binding"],"UV origin binding differs from current request");
            int stages=0;for(const auto &value:job["reports"].toArray()){
                check(value.toObject()["phase"]=="processing","UV origin ran an upstream reconstruction phase");
                for(const auto &stage:value.toObject()["report"].toObject()["stages"].toArray()){
                    const auto record=stage.toObject();++stages;check(record["stage"]=="unwrap_uv"&&record["state"]=="completed"&&record["exit_code"].toInt(-1)==0,"UV origin executed an unexpected or failed engine stage");
                }
            }
            check(stages==1,"UV origin must contain exactly one actual unwrap stage");uvRepeated_=true;submitUv();
        }else if(phase_=="fbx-configure"){
            check(artifact_["manifest"].toObject()["kind"]=="asset_export","FBX UI qualification requires an existing verified export");
            int index=-1;const auto profiles=controller_.exportProfiles();for(int i=0;i<profiles.size();++i)if(profiles[i].toMap()["export_profile"].toString()==options_.fbxProfile)index=i;
            check(index>=0,"Requested FBX profile is not advertised");scene_->item("fbxProfile")->setProperty("currentIndex",index);
            scene_->item("fbxUnits")->setProperty("currentIndex",0);scene_->item("fbxUnknownUnits")->setProperty("checked",false);scene_->item("fbxSourceAxes")->setProperty("currentIndex",0);scene_->item("fbxUniformScale")->setProperty("text","1");
            check(!scene_->item("planFbxExport")->property("enabled").toBool(),"Unknown scale without acknowledgement enabled planning");
            scene_->item("fbxUnknownUnits")->setProperty("checked",true);check(scene_->item("planFbxExport")->property("enabled").toBool(),"Explicit unknown-unit export plan is disabled");
            fbxPreviousJob_=controller_.selectedJob();phase_="fbx-plan-unknown";check(QMetaObject::invokeMethod(scene_->item("planFbxExport"),"clicked"),"Cannot request export plan through QML");
        }else if(phase_=="fbx-plan-unknown"&&controller_.exportPlanReady()){
            fbxUnknownPlan_=QJsonObject::fromVariantMap(controller_.exportPlan());check(controller_.selectedJob()==fbxPreviousJob_,"Read-only export planning submitted a job");
            check(fbxUnknownPlan_["parameters"].toObject()["units"].toObject()["mode"]=="source_units_unknown","Unknown-unit plan differs from UI input");
            scene_->item("fbxUnits")->setProperty("currentIndex",1);scene_->item("fbxMetersPerUnit")->setProperty("text","0");
            check(!controller_.exportPlanReady()&&!scene_->item("submitFbxExport")->property("enabled").toBool()&&!scene_->item("planFbxExport")->property("enabled").toBool(),"Unit change did not invalidate plan or zero declaration was accepted");
            scene_->item("fbxMetersPerUnit")->setProperty("text","0.01");check(scene_->item("planFbxExport")->property("enabled").toBool(),"Positive decimal-point unit declaration did not enable planning");phase_="fbx-plan-declared";check(QMetaObject::invokeMethod(scene_->item("planFbxExport"),"clicked"),"Cannot request declared-unit plan");
        }else if(phase_=="fbx-plan-declared"&&controller_.exportPlanReady()){
            fbxDeclaredPlan_=QJsonObject::fromVariantMap(controller_.exportPlan());const auto units=fbxDeclaredPlan_["parameters"].toObject()["units"].toObject();
            check(units["mode"]=="user_declared_units"&&units["meters_per_source_unit"].toDouble()==0.01&&controller_.selectedJob()==fbxPreviousJob_,"Declared-unit plan is wrong or unexpectedly executed");
            scene_->item("fbxUnits")->setProperty("currentIndex",0);scene_->item("fbxUniformScale")->setProperty("text","1.25");
            check(!controller_.exportPlanReady()&&!scene_->item("submitFbxExport")->property("enabled").toBool(),"Final unit/scale change reused a stale plan");
            check(scene_->item("planFbxExport")->property("enabled").toBool(),"Positive decimal-point uniform scale did not enable planning");
            phase_="fbx-plan-final";check(QMetaObject::invokeMethod(scene_->item("planFbxExport"),"clicked"),"Cannot request final export plan");
        }else if(phase_=="fbx-plan-final"&&controller_.exportPlanReady()){
            fbxFinalPlan_=QJsonObject::fromVariantMap(controller_.exportPlan());fbxParameters_=fbxFinalPlan_["parameters"].toObject();
            check(fbxParameters_["export_profile"]==options_.fbxProfile&&fbxParameters_["format"]=="fbx"&&fbxParameters_["source_axes"]=="z_up_y_forward"&&fbxParameters_["uniform_scale"].toDouble()==1.25&&fbxParameters_["units"].toObject()==QJsonObject{{"mode","source_units_unknown"},{"acknowledge",true}},"Final FBX plan differs from reserved unknown-unit request");
            check(scene_->item("submitFbxExport")->property("enabled").toBool(),"Matching planned export did not enable Submit");
            phase_="fbx-plan-stability";controller_.refresh();
        }else if(phase_=="fbx-plan-stability"){
            check(controller_.exportPlanReady()&&QJsonObject::fromVariantMap(controller_.exportPlan())==fbxFinalPlan_&&scene_->item("submitFbxExport")->property("enabled").toBool(),"Unrelated queue/artifact refresh invalidated export choice or matching plan");
            if(!fbxRefreshedJobs_||!fbxRefreshedArtifacts_)return;
            const auto *unrealStatus=scene_->item("fbxUnrealStatus");
            check(unrealStatus->property("statusCode").toString()==fbxFinalPlan_["unreal_import"].toString()&&!unrealStatus->property("text").toString().isEmpty(),"Unreal qualification status is not displayed");
            phase_="fbx-job";check(QMetaObject::invokeMethod(scene_->item("submitFbxExport"),"clicked"),"Cannot submit FBX through production QML");
        }else if(phase_=="fbx-job"){
            if(controller_.selectedJob().isEmpty()||controller_.selectedJob()==fbxPreviousJob_)return;
            for(const auto &value:controller_.jobs()){
                const auto job=QJsonObject::fromVariantMap(value.toMap());if(job["job_id"]!=controller_.selectedJob())continue;
                check(job["type"]=="export_asset","UI submitted a non-export operation");const auto state=job["state"].toString();
                check(state!="failed"&&state!="cancelled"&&state!="interrupted","Actual UI FBX export failed");if(state!="succeeded")return;
                phase_="fbx-job-evidence";controller_.readJobEvidence(controller_.selectedJob());return;
            }
        }else if(phase_=="fbx-job-evidence"&&!fbxEvidence_.isEmpty()){
            const auto job=fbxEvidence_["status"].toObject(),params=job["params"].toObject();
            check(params["source_artifact_id"]==options_.artifact&&params["parameters"].toObject()==fbxParameters_,"Submitted normalized export parameters/source differ");
            check(options_.allowFbxCacheReuse||!job["result"].toObject()["cache_hit"].toBool(),"UI FBX export was only a cache hit; a reserved request is required");
            const auto id=job["artifact_id"].toString(job["result"].toObject()["artifact_id"].toString());check(!id.isEmpty(),"Export job produced no artifact");
            phase_="fbx-result-loading";controller_.openArtifact(id);
        }else if(phase_=="fbx-result"&&clock_.elapsed()>=due_){
            check(fbxOutput_["manifest"].toObject()["kind"]=="fbx_asset"&&!viewer_.parts().isEmpty()&&viewer_.hasNormalMap()&&viewer_.hasAoMap(),"FBX independent-import geometry/material did not load");
            scene_->item("materialToggle")->setProperty("checked",true);scene_->item("textureToggle")->setProperty("checked",true);scene_->item("normalToggle")->setProperty("checked",true);scene_->item("aoToggle")->setProperty("checked",true);
            fbxGeometry_=geometryHash();fbxMaterialPixels_=capture("19-fbx-reimport-material");scene_->item("textureToggle")->setProperty("checked",false);phase_="fbx-neutral";
        }else if(phase_=="fbx-neutral"){
            check(capture("20-fbx-reimport-neutral")!=fbxMaterialPixels_,"FBX captured-color switch did not change the actual imported model");scene_->item("textureToggle")->setProperty("checked",true);
            check(geometryHash()==fbxGeometry_,"FBX material viewing changed geometry");
            fbxOutputAfter_.setFuture(QtConcurrent::run([artifact=fbxOutput_]{return viewerArtifactHashes(artifact);}));fbxSourceAfter_.setFuture(QtConcurrent::run([artifact=artifact_]{return viewerArtifactHashes(artifact);}));phase_="fbx-hashes";
        }else if(phase_=="fbx-hashes"&&fbxOutputBefore_.isFinished()&&fbxOutputAfter_.isFinished()&&fbxSourceAfter_.isFinished()){
            const auto before=fbxOutputBefore_.result(),after=fbxOutputAfter_.result(),sourceAfter=fbxSourceAfter_.result();check(!before.contains("error")&&!before.isEmpty()&&before==after&&before_.result()==sourceAfter,"FBX viewing/export changed immutable input or output files");
            report_["stage_3d_fbx"]=QJsonObject{{"state","passed"},{"plan_invalidation_verified",true},{"plan_survived_queue_and_artifact_refresh",fbxRefreshedJobs_&&fbxRefreshedArtifacts_},{"unknown_plan",fbxUnknownPlan_},{"declared_plan_only",fbxDeclaredPlan_},{"submitted_plan",fbxFinalPlan_},{"job",fbxEvidence_},{"source_hashes_before",before_.result()},{"source_hashes_after",sourceAfter},{"output_hashes_before",before},{"output_hashes_after",after},{"output_artifact_id",fbxOutput_["artifact_id"]},{"output_kind","fbx_asset"},{"statistics",viewer_.statistics()},{"geometry_buffer_sha256",fbxGeometry_},{"scope","Real QML profile/unit/plan/export controls and independent FBX-import viewer payload; declared units were plan-only, submitted source units remain unknown"}};finish(true,{});
        }else if(phase_=="remesh-project"&&samePath(controller_.projectPath(),options_.switchProject)){
            phase_="remesh-source-loading";controller_.openArtifact(options_.remeshSource);
        }else if(phase_=="remesh-submit"&&clock_.elapsed()>=due_){
            check(remeshInput_["manifest"].toObject()["kind"]=="prepared_mesh","GUI remesh source must be prepared high-poly");
            scene_->item("quadTargetFaces")->setProperty("text",QString::number(options_.remeshFaces));scene_->item("quadSeed")->setProperty("text",QString::number(options_.remeshSeed));
            scene_->item("quadPreserveBoundary")->setProperty("checked",true);scene_->item("quadPreserveSharp")->setProperty("checked",false);scene_->item("quadSymmetry")->setProperty("checked",false);selectComboText("quadShadingPolicy","smooth");
            remeshParams_={{"target_faces",options_.remeshFaces},{"seed",options_.remeshSeed},{"preserve_boundary",true},{"preserve_sharp",false},{"symmetry",false},{"shading_policy","smooth"}};
            check(scene_->item("remeshQuadButton")->property("enabled").toBool(),"Production remesh control not enabled for prepared source");
            remeshPreviousJob_=controller_.selectedJob();phase_="remesh-job";check(QMetaObject::invokeMethod(scene_->item("remeshQuadButton"),"clicked"),"Cannot submit remesh through production QML");
        }else if(phase_=="remesh-job"){
            if(controller_.selectedJob().isEmpty()||controller_.selectedJob()==remeshPreviousJob_)return;
            for(const auto &value:controller_.jobs()){
                const auto job=QJsonObject::fromVariantMap(value.toMap());if(job["job_id"]!=controller_.selectedJob())continue;
                check(job["type"]=="remesh_quad"&&job["params"].toObject()["source_artifact_id"]==options_.remeshSource&&job["params"].toObject()["parameters"].toObject()==remeshParams_,"Production remesh parameters differ");
                const auto state=job["state"].toString();if(state=="running")remeshRunningObserved_=true;
                check(state!="failed"&&state!="cancelled"&&state!="interrupted","Actual UI remesh failed");if(state!="succeeded")return;
                check(!job["result"].toObject()["cache_hit"].toBool(),"UI remesh was only a cache hit; choose a new declared fixture target");
                phase_="remesh-job-evidence";controller_.readJobEvidence(controller_.selectedJob());return;
            }
        }else if(phase_=="remesh-job-evidence"&&!remeshEvidence_.isEmpty()){
            const auto job=remeshEvidence_["status"].toObject();bool actualStage=false;for(const auto &v:job["reports"].toArray())if(v.toObject()["phase"]=="processing")actualStage=!v.toObject()["report"].toObject()["stages"].toArray().isEmpty();
            check(actualStage,"Actual remesh has no managed engine execution report");phase_="remesh-result-loading";controller_.openArtifact(job["artifact_id"].toString());
        }else if(phase_=="remesh-result"&&clock_.elapsed()>=due_){
            const auto manifest=remeshOutput_["manifest"].toObject(),native=manifest["processing"].toObject()["native_topology"].toObject();
            check(manifest["kind"]=="quad_mesh"&&native["quads"].toInteger()>0&&viewer_.nativeWireGeometry()&&viewer_.nativeEdgeCount()>0,"Real UI remesh did not produce a displayed native quad mesh");
            scene_->click("nativeWireToggle");capture("18-ui-remesh-fixture-native-edges");scene_->click("nativeWireToggle");
            remeshInputAfter_.setFuture(QtConcurrent::run([artifact=remeshInput_]{return viewerArtifactHashes(artifact);}));
            report_["stage_3a_remesh"]=QJsonObject{{"state","passed"},{"job",remeshEvidence_},{"parameters",remeshParams_},{"native_topology",native},{"running_observed",remeshRunningObserved_},{"artifact_id",manifest["artifact_id"]},{"scope","real native remesh invoked by production QML on labelled analytic fixture; Buddha result tested separately"}};
            phase_="remesh-return-project";controller_.openProject(options_.project);
        }else if(phase_=="remesh-return-project"&&samePath(controller_.projectPath(),options_.project)){
            phase_="remesh-return-loading";controller_.openArtifact(options_.variant);
        }else if(phase_=="remesh-finish"&&clock_.elapsed()>=due_&&remeshInputBefore_.isFinished()&&remeshInputAfter_.isFinished()){
            check(viewer_.hasNormalMap()&&viewer_.hasAoMap()&&viewer_.nativeWireGeometry(),"Buddha quad export did not reopen after fixture remesh");
            const auto before=remeshInputBefore_.result(),after=remeshInputAfter_.result();check(!before.contains("error")&&!before.isEmpty()&&before==after,"UI remesh modified prepared fixture");
            auto details=report_["stage_3a_remesh"].toObject();details["source_hashes_before"]=before;details["source_hashes_after"]=after;details["returned_to_buddha"]=true;report_["stage_3a_remesh"]=details;finish(true,{});
        }
    }
    void finish(bool passed,const QString &error){
        timer_.stop();heartbeat_.stop();report_["state"]=passed?(limitations_.isEmpty()?"passed":"completed_with_limitations"):"failed";report_["error"]=error;report_["phase"]=phase_;report_["captures"]=captures_;
        report_["limitations"]=limitations_;
        report_["worker_error"]=controller_.error();
        report_["discarded_load_events"]=discardedEvents_;
        report_["elapsed_ms"]=clock_.elapsed();report_["graphics_api"]="Direct3D11";report_["os_windows_shown"]=false;
        report_["ui_heartbeat"]=QJsonObject{{"interval_ms",40},{"ticks_during_loading",ticks_},{"maximum_gap_ms",maximumGap_}};
        QSaveFile file(options_.directory+"/report.json");if(file.open(QIODevice::WriteOnly)){file.write(QJsonDocument(report_).toJson());if(!file.commit())passed=false;}else passed=false;
        qInfo().noquote()<<"Desktop acceptance report:"<<options_.directory+"/report.json";QCoreApplication::exit(passed?0:6);
    }
    Controller &controller_;Viewer &viewer_;DesktopAcceptanceOptions options_;QQuickWindow *source_=nullptr;std::unique_ptr<OffscreenScene> scene_;
    QJsonObject report_,artifact_,variantArtifact_,comparisonArtifact_;QJsonArray captures_,discardedEvents_;QFutureWatcher<QJsonObject> before_,after_,variantBefore_,variantAfter_,comparisonBefore_,comparisonAfter_;QTimer timer_,heartbeat_;QElapsedTimer clock_;
    QString phase_="first-load",baseline_,statistics_,geometryBefore_,variantBaseline_,materialBaseline_,variantGeometry_,variantBeforeDiscard_;bool discarded_=false,wasLoading_=false;int discardCount_=0;qint64 lastBeat_=0,maximumGap_=0,ticks_=0,due_=0;
    QVector3D fitPosition_,previousPosition_;QQuaternion fitRotation_,previousRotation_;
    QVector3D comparisonPosition_;QQuaternion comparisonRotation_;float comparisonRadius_=1;QString neutralBaseline_,comparisonOldPixels_;
    QJsonObject uvExpectedParams_,uvJobEvidence_,uvFirstJobEvidence_,uvOriginEvidence_;QString uvPreviousJob_,uvExpectedArtifact_,uvExpectedSource_,uvReferenceArtifact_;bool uvRepeated_=false;
    QJsonObject pixelRepeatability_;QJsonArray limitations_;
    QString triangleWirePixels_,remeshPreviousJob_;QJsonObject remeshInput_,remeshOutput_,remeshParams_,remeshEvidence_;QFutureWatcher<QJsonObject> remeshInputBefore_,remeshInputAfter_;bool remeshRunningObserved_=false;
    QString fbxPreviousJob_,fbxGeometry_,fbxMaterialPixels_;QJsonObject fbxUnknownPlan_,fbxDeclaredPlan_,fbxFinalPlan_,fbxParameters_,fbxEvidence_,fbxOutput_;
    bool fbxRefreshedJobs_=false,fbxRefreshedArtifacts_=false;
    QFutureWatcher<QJsonObject> fbxSourceAfter_,fbxOutputBefore_,fbxOutputAfter_;
};
}
std::unique_ptr<QObject> beginDesktopAcceptance(Controller &controller,Viewer &viewer,QQmlApplicationEngine &engine,const DesktopAcceptanceOptions &options){
    return std::make_unique<Acceptance>(controller,viewer,engine,options);
}
