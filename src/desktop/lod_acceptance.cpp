#include "lod_acceptance.h"
#include "controller.h"
#include "lod_view.h"
#include <QQmlApplicationEngine>
#include <QJSValue>
#include <QQuickRenderControl>
#include <QQuickRenderTarget>
#include <QQuickGraphicsDevice>
#include <QtConcurrent>
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <d3d11.h>
#include <wrl/client.h>

namespace {
using Microsoft::WRL::ComPtr;
void check(bool okay,const QString &message){if(!okay)throw std::runtime_error(message.toStdString());}
QString hashFile(const QString &path){QFile f(path);check(f.open(QIODevice::ReadOnly),"Cannot read acceptance evidence");QCryptographicHash h(QCryptographicHash::Sha256);check(h.addData(&f),"Cannot hash acceptance evidence");return QString::fromLatin1(h.result().toHex());}
QJsonArray vector(const QVector3D &v){return {v.x(),v.y(),v.z()};}
QJsonArray quaternion(const QQuaternion &q){return {q.scalar(),q.x(),q.y(),q.z()};}
QJsonObject cameraState(const Viewer &viewer){return {{"position",vector(viewer.cameraPosition())},{"rotation",quaternion(viewer.cameraRotation())},{"radius",viewer.radius()},{"orthographic",viewer.orthographic()},{"orthographic_height",viewer.orthographicHeight()}};}
QJsonObject savedBuddhaReference(int index){
    const QStringList ids{"b762aa44-2184-49ec-b1f1-9b27bf239055","cceec07f-2d1f-4559-ac32-ba28d5921d8a","34b82432-42aa-4fe1-8547-2392221ef8e3"};
    const QStringList hashes{"966e4a996743efa02b95a62b8da4ca7d50737c31a0ee6828060145b12e0278f6","c0791935b6a56d1c83b6add0fe531441bbbd6ca52c466eb4db3ec4a402eb0ff3","a46397de34468d315cb89f2321ff14adb099bb1e6f67831ca2888735d4d1bc1f"};
    return {{"artifact_id",ids[index-1]},{"manifest_sha256",hashes[index-1]}};
}
QVariantList model(QObject *object){auto value=object->property("model");if(value.metaType()==QMetaType::fromType<QJSValue>())value=value.value<QJSValue>().toVariant();return value.toList();}

class LodScene {
public:
    explicit LodScene(QQuickWindow *source):source_(source),window_(&control_){
        check(source&&!source->isVisible(),"LOD acceptance source window must remain hidden");const auto size=source->size();window_.setGeometry(0,0,size.width(),size.height());window_.contentItem()->setSize(size);window_.setColor(source->color());
        for(auto *item:source->contentItem()->childItems()){items_<<item;item->setParentItem(window_.contentItem());}
        D3D_FEATURE_LEVEL feature;check(SUCCEEDED(D3D11CreateDevice(nullptr,D3D_DRIVER_TYPE_HARDWARE,nullptr,D3D11_CREATE_DEVICE_BGRA_SUPPORT,nullptr,0,D3D11_SDK_VERSION,&device_,&feature,&context_)),"LOD D3D11 device creation failed");
        D3D11_TEXTURE2D_DESC d{};d.Width=size.width();d.Height=size.height();d.MipLevels=1;d.ArraySize=1;d.Format=DXGI_FORMAT_R8G8B8A8_UNORM;d.SampleDesc.Count=1;d.Usage=D3D11_USAGE_DEFAULT;d.BindFlags=D3D11_BIND_RENDER_TARGET|D3D11_BIND_SHADER_RESOURCE;
        check(SUCCEEDED(device_->CreateTexture2D(&d,nullptr,&target_)),"LOD render target failed");d.Usage=D3D11_USAGE_STAGING;d.BindFlags=0;d.CPUAccessFlags=D3D11_CPU_ACCESS_READ;check(SUCCEEDED(device_->CreateTexture2D(&d,nullptr,&staging_)),"LOD readback target failed");
        D3D11_QUERY_DESC q{D3D11_QUERY_EVENT,0};check(SUCCEEDED(device_->CreateQuery(&q,&completion_)),"LOD readback completion query failed");window_.setGraphicsDevice(QQuickGraphicsDevice::fromDeviceAndContext(device_.Get(),context_.Get()));check(control_.initialize(),"LOD render control initialization failed");window_.setRenderTarget(QQuickRenderTarget::fromD3D11Texture(target_.Get(),size));
    }
    ~LodScene(){control_.invalidate();for(auto *item:items_)item->setParentItem(source_->contentItem());}
    QObject *item(const QString &name){if(auto *object=source_->findChild<QObject*>(name))return object;QList<QQuickItem*> pending{window_.contentItem()};while(!pending.isEmpty()){auto *i=pending.takeLast();if(i->objectName()==name)return i;pending.append(i->childItems());}throw std::runtime_error(("Missing production QML control "+name).toStdString());}
    QList<QObject*> objects(const QString &name){return source_->findChildren<QObject*>(name);}
    void click(const QString &name){auto *button=item(name);check(button->property("enabled").toBool(),"Disabled production QML control "+name);check(QMetaObject::invokeMethod(button,"clicked"),"Cannot activate production QML control");}
    void toggle(const QString &name,bool value){auto *button=item(name);check(button->setProperty("checked",value),"Cannot set QML toggle");check(QMetaObject::invokeMethod(button,"toggled"),"Cannot emit QML toggle");}
    void comboValue(const QString &name,const QString &value){auto *combo=item(name);const auto choices=model(combo);int found=-1;for(int i=0;i<choices.size();++i)if(choices[i].toString()==value)found=i;check(found>=0,"Required QML option absent");combo->setProperty("currentIndex",found);}
    bool comboArtifact(const QString &name,const QString &id){auto *combo=item(name);const auto choices=model(combo);for(int i=0;i<choices.size();++i)if(choices[i].toMap()["artifact_id"].toString()==id){combo->setProperty("currentIndex",i);return true;}return false;}
    QImage frame(){
        check(!source_->isVisible()&&!window_.isVisible(),"LOD acceptance showed an OS window");control_.polishItems();control_.beginFrame();control_.sync();control_.render();control_.endFrame();context_->CopyResource(staging_.Get(),target_.Get());context_->End(completion_.Get());context_->Flush();
        QElapsedTimer wait;wait.start();BOOL done=FALSE;HRESULT status=S_FALSE;while((status=context_->GetData(completion_.Get(),&done,sizeof done,D3D11_ASYNC_GETDATA_DONOTFLUSH))==S_FALSE&&wait.elapsed()<5000)Sleep(1);check(status==S_OK&&done,"LOD frame GPU completion failed");D3D11_MAPPED_SUBRESOURCE data{};check(SUCCEEDED(context_->Map(staging_.Get(),0,D3D11_MAP_READ,D3D11_MAP_FLAG_DO_NOT_WAIT,&data)),"LOD GPU readback failed");auto image=QImage(static_cast<const uchar*>(data.pData),window_.width(),window_.height(),data.RowPitch,QImage::Format_RGBA8888).copy();context_->Unmap(staging_.Get(),0);return image;
    }
private:
    QQuickWindow *source_;QQuickRenderControl control_;QQuickWindow window_;QList<QQuickItem*> items_;
    ComPtr<ID3D11Device> device_;ComPtr<ID3D11DeviceContext> context_;ComPtr<ID3D11Texture2D> target_,staging_;ComPtr<ID3D11Query> completion_;
};

class LodAcceptance final : public QObject {
public:
    LodAcceptance(Controller &controller,Viewer &camera,LodView &lod,QQmlApplicationEngine &engine,LodAcceptanceOptions options):controller_(controller),camera_(camera),lod_(lod),options_(std::move(options)){
        check(!QFileInfo::exists(options_.directory)&&QDir().mkpath(options_.directory),"LOD acceptance needs a new output directory");
        check(!engine.rootObjects().isEmpty(),"Missing QML root");scene_=std::make_unique<LodScene>(qobject_cast<QQuickWindow*>(engine.rootObjects().first()));
        connect(&controller_,&Controller::jobEvidenceReady,this,[this](const QJsonObject &e){if(e["status"].toObject()["job_id"]==job_)jobEvidence_=e;});
        report_={{"schema_version",1},{"state","running"},{"os_input_sent",false},{"os_windows_shown",false},{"executable",QCoreApplication::applicationFilePath()},{"executable_sha256",hashFile(QCoreApplication::applicationFilePath())},{"scope","Production QML LOD request/manual/Auto switching and resource guards. No strict reload investigation or equality gate between different LODs."}};
        phase_="qml-request";clock_.start();timer_.setInterval(40);connect(&timer_,&QTimer::timeout,this,[this]{try{const auto before=phase_;step();if(!finished_&&phase_!=before){report_["phase"]=phase_;report_["elapsed_ms"]=clock_.elapsed();report_["manual_switches"]=manual_;report_["auto_samples"]=autoSamples_;report_["lod_evidence"]=lod_.evidence();save();}}catch(const std::exception &e){finish(false,QString::fromUtf8(e.what()));}});save();timer_.start();
    }
private:
    void save(){QSaveFile file(options_.directory+"/report.json");file.setDirectWriteFallback(false);const auto data=QJsonDocument(report_).toJson();check(file.open(QIODevice::WriteOnly)&&file.write(data)==data.size()&&file.commit(),"Cannot save LOD acceptance receipt");}
    void finish(bool okay,const QString &error){if(finished_)return;finished_=true;timer_.stop();report_["state"]=okay?"passed":"failed";report_["phase"]=phase_;report_["error"]=error;report_["elapsed_ms"]=clock_.elapsed();report_["lod_evidence"]=lod_.evidence();report_["manual_switches"]=manual_;report_["auto_samples"]=autoSamples_;report_["job_evidence"]=jobEvidence_;report_["worker_error"]=controller_.error();try{save();}catch(...){okay=false;}qInfo().noquote()<<"LOD desktop receipt:"<<options_.directory+"/report.json";QCoreApplication::exit(okay?0:9);}
    void visibleLevel(){
        check(lod_.ready()&&lod_.activeViewer(),"LOD switch exposed an unready scene");QSet<int> visible;int parts=0;qint64 triangles=0;
        for(auto *surface:scene_->objects("runtimeSurface"))if(surface->property("visible").toBool()){
            const int level=surface->property("lodIndex").toInt();visible.insert(level);++parts;auto *geometry=surface->property("geometry").value<QQuick3DGeometry*>();check(geometry&&geometry->stride()>0,"Visible LOD has no geometry");triangles+=geometry->vertexData().size()/geometry->stride()/3;
            QVariantMap active;for(const auto &part:lod_.activeViewer()->parts())if(part.toMap()["geometry"].value<QQuick3DGeometry*>()==geometry)active=part.toMap();check(!active.isEmpty(),"Visible geometry belongs to a stale LOD");
            auto *material=surface->findChild<QObject*>("runtimeMaterial");check(material,"Visible LOD material is absent");
            const bool finalMaterial=scene_->item("materialToggle")->property("checked").toBool();
            for(const auto &binding:QList<QStringList>{{"baseColorMap","capturedTexture","textureData","textureToggle"},{"normalMap","normalTexture","normalData","normalToggle"},{"occlusionMap","aoTexture","aoData","aoToggle"}}){
                auto *texture=surface->findChild<QObject*>(binding[1]);check(texture&&texture->property("textureData").value<QQuick3DTextureData*>()==active[binding[2]].value<QQuick3DTextureData*>(),"Visible LOD texture data belongs to a stale material");
                const bool wanted=scene_->item(binding[3])->property("checked").toBool()&&(binding[0]=="baseColorMap"||finalMaterial);
                check(material->property(binding[0].toLatin1()).value<QObject*>()==(wanted?texture:nullptr),"Active LOD material map binding is wrong");
            }
        }
        check(visible.size()==1&&visible.contains(lod_.currentLevel())&&parts==lod_.activeViewer()->parts().size(),"More than one LOD visible or active geometry missing");
        check(triangles==lod_.levels()[lod_.currentLevel()].toMap()["actual_triangles"].toLongLong(),"Visible runtime triangle count differs from selected level");
        check(lod_.residentBytes()<=LodResidentLimit,"LOD residency exceeded cap");
    }
    void autoSample(const QString &label){visibleLevel();autoSamples_.append(QJsonObject{{"phase",label},{"level",lod_.currentLevel()},{"height",lod_.screenHeight()},{"orthographic",camera_.orthographic()}});}
    void prepareManual(){
        check(lod_.levels().size()>=2,"LOD set has no derived level");baseline_=lod_.evidence();bundlePath_=baseline_["portable_manifest"].toString();baselineCamera_=cameraState(camera_);level_=0;
        if(options_.fullBuddha3b1){
            const auto levels=lod_.levels();check(levels.size()==4,"Iteration3B.1 requires all four original Buddha levels");
            const QList<int> triangles{35812,17999,8999,4500},resolution{4096,2048,1024,1024},geometry{17997,9041,4526,2268},requested{0,18000,9000,4500};
            QJsonArray measured;
            for(int i=0;i<4;++i){
                const auto level=QJsonObject::fromVariantMap(levels[i].toMap());check(level["index"].toInt(-1)==i&&level["actual_triangles"].toInt()==triangles[i]&&level["texture_resolution"].toInt()==resolution[i]&&level["geometry_vertices"].toInt()==geometry[i],"Full Buddha level/count/resolution identity mismatch");
                if(i){const auto ref=savedBuddhaReference(i),reuse=level["reuse"].toObject();check(level["requested_triangles"].toInt()==requested[i]&&reuse["artifact_id"]==ref["artifact_id"]&&reuse["manifest_sha256"]==ref["manifest_sha256"],"Full Buddha reused input binding mismatch");if(i!=2)check(level["artifact_id"]==ref["artifact_id"],"Saved Buddha export was replaced");}
                else check(level["artifact_id"]=="c50ab4c5-91a9-4900-bbad-d71f453fef13"&&level["requested_triangles"].isNull(),"Full Buddha LOD0 was replaced");
                measured.append(level);
            }
            const auto uv=measured[2].toObject()["uv"].toObject(),clearance=uv["clearance"].toObject(),serialization=uv["serialization"].toObject();
            check(uv["profile"]=="smart66-clearance-v1"&&clearance["required_padding_px"].toInt()==10&&clearance["bake_dilation_px"].toInt()==10&&clearance["packing_guard_px"].toInt()==1,"Full Buddha LOD2 clearance policy differs from declared10/10/1");
            check(clearance["required_gap_pixels"].toDouble()==20&&clearance["floating_tolerance_pixels"].toDouble()==0.05&&clearance["observed_minimum_gap_pixels"].toDouble(-1)>=19.95&&clearance["scope"]=="all_boundary_segments"&&serialization["status"]=="passed","Full Buddha lacks the required final serialized clearance evidence");
            report_["full_buddha_3b1"]=QJsonObject{{"state","passed"},{"levels",measured},{"scope","Original four indices, source/reuse manifest bindings, declared clearance and post-serialization evidence; fidelity quality remains separate"}};
        }
        scene_->item("textureToggle")->setProperty("checked",false);scene_->item("materialToggle")->setProperty("checked",true);scene_->item("normalToggle")->setProperty("checked",true);scene_->item("aoToggle")->setProperty("checked",true);phase_="manual-select";
    }
    QJsonObject qmlRequest(){
        QVariant value;check(QMetaObject::invokeMethod(scene_->item("lodPanel"),"request",Q_RETURN_ARG(QVariant,value)),"Cannot inspect production QML LOD request");
        if(value.metaType()==QMetaType::fromType<QJSValue>())value=value.value<QJSValue>().toVariant();
        const auto result=QJsonObject::fromVariantMap(value.toMap());check(!result.isEmpty(),"Production QML LOD request is empty");return result;
    }
    void setReference(int index,int mode){
        const auto ref=savedBuddhaReference(index);scene_->item(QString("lodReuseMode%1").arg(index))->setProperty("currentIndex",mode);
        scene_->item(QString("lodReuseArtifact%1").arg(index))->setProperty("text",mode?ref["artifact_id"].toString():QString());
        scene_->item(QString("lodReuseSha%1").arg(index))->setProperty("text",mode?ref["manifest_sha256"].toString():QString());
    }
    void checkQmlRequest(){
        const auto inherited=qmlRequest();const auto originalLevels=inherited["levels"].toArray();check(originalLevels.size()==3,"Default LOD request lost levels");
        for(const auto &level:originalLevels)check(!level.toObject().contains("uv"),"Inherited UV unexpectedly creates a per-level override");
        scene_->comboValue("lodUv2","smart66-concave-v2");scene_->item("lodPadding2")->setProperty("text","10");
        const auto overridden=qmlRequest();const auto levels=overridden["levels"].toArray();
        check(levels[0]==originalLevels[0]&&levels[2]==originalLevels[2],"One UV override changed another LOD");
        check(levels[1].toObject()["uv"].toObject()==QJsonObject{{"uv_profile","smart66-concave-v2"},{"padding_px",10}},"Production controls did not produce the explicit LOD2 profile/padding");
        scene_->item("lodPadding1")->setProperty("text","12");const auto paddingOnly=qmlRequest()["levels"].toArray()[0].toObject()["uv"].toObject();
        check(paddingOnly==QJsonObject{{"uv_profile",inherited["uv"].toObject()["uv_profile"]},{"padding_px",12}},"Padding-only override did not retain the inherited profile");
        scene_->item("lodPadding1")->setProperty("text","");scene_->item("lodUv2")->setProperty("currentIndex",0);scene_->item("lodPadding2")->setProperty("text","");
        check(qmlRequest()==inherited,"Clearing overrides did not restore the exact inherited request");
        scene_->comboValue("lodUv2","smart66-clearance-v1");scene_->item("lodPadding2")->setProperty("text","10");scene_->item("lodBakeDilation2")->setProperty("text","10");scene_->item("lodPackingGuard2")->setProperty("text","1");
        setReference(1,1);setReference(2,2);setReference(3,1);const auto clearanceRequest=qmlRequest();const auto clearanceLevels=clearanceRequest["levels"].toArray();
        const QJsonObject expectedUv{{"uv_profile","smart66-clearance-v1"},{"padding_px",10},{"required_padding_px",10},{"bake_dilation_px",10},{"packing_guard_px",1}};
        check(clearanceRequest["uv"]==inherited["uv"]&&clearanceLevels[1].toObject()["uv"].toObject()==expectedUv,"New clearance policy did not preserve legacy global parameters or independent10/10/1");
        for(int i=1;i<=3;++i){const auto level=clearanceLevels[i-1].toObject();check(level["index"].toInt()==i&&level[i==2?"source_geometry":"reuse_export"].toObject()==savedBuddhaReference(i)&&!level.contains(i==2?"reuse_export":"source_geometry"),"Production QML reused source is missing or ambiguous");if(i!=2)check(!level.contains("uv"),"Saved export request includes a forbidden UV override");}
        check(scene_->item("lodPanel")->property("validRequest").toBool(),"Valid clearance/reuse request was blocked by QML");
        scene_->item("lodPackingGuard2")->setProperty("text","2");auto changedUv=qmlRequest()["levels"].toArray()[1].toObject()["uv"].toObject();auto expectedGuard=expectedUv;expectedGuard["packing_guard_px"]=2;check(changedUv==expectedGuard,"Changing guard also changed required padding or bake dilation");
        scene_->item("lodPackingGuard2")->setProperty("text","17");check(!scene_->item("lodPanel")->property("validRequest").toBool(),"Out-of-range guard enabled Build");scene_->item("lodPackingGuard2")->setProperty("text","1");
        scene_->item("lodBakeDilation2")->setProperty("text","11");check(!scene_->item("lodPanel")->property("validRequest").toBool(),"Dilation above required padding enabled Build");scene_->item("lodBakeDilation2")->setProperty("text","10");
        scene_->item("lodReuseSha2")->setProperty("text","invalid");check(!scene_->item("lodPanel")->property("validRequest").toBool(),"Invalid saved-geometry SHA enabled Build");setReference(2,2);
        for(int i=1;i<=3;++i)setReference(i,0);scene_->item("lodUv2")->setProperty("currentIndex",0);for(const auto &name:{"lodPadding2","lodBakeDilation2","lodPackingGuard2"})scene_->item(name)->setProperty("text","");
        check(qmlRequest()==inherited,"Clearance/reuse controls changed the restored legacy request");
        report_["qml_request_controls"]=QJsonObject{{"state","passed"},{"inherited",inherited},{"explicit_lod2",overridden},{"padding_only",paddingOnly},{"clearance_reuse",clearanceRequest},{"guard_only",changedUv},{"invalid_guard_dilation_sha_rejected",true},{"backend_submissions",0},{"scope","Production QML parameter serialization; saved references are not validated by this non-submitting check"}};
    }
    void step(){
        check(clock_.elapsed()<options_.timeoutSeconds*1000,"Bounded LOD acceptance deadline exceeded");check(lod_.error().isEmpty(),lod_.error());
        const auto image=scene_->frame();
        if(phase_=="qml-request"){checkQmlRequest();phase_=options_.submitSource.isEmpty()?"wait-set":"submit";return;}
        if(phase_=="submit"){
            if(!controller_.connected()||controller_.projectId().isEmpty()||!scene_->comboArtifact("lodSource",options_.submitSource))return;
            scene_->item("lodLevelCount")->setProperty("currentIndex",0);scene_->item("lodBudget1")->setProperty("text",QString::number(options_.budget));scene_->comboValue("lodMap1",QString::number(options_.resolution));scene_->comboValue("lodBakeDevice","gpu_required");scene_->item("lodSamples")->setProperty("text","16");scene_->item("lodPadding")->setProperty("text","4");
            previousJob_=controller_.selectedJob();scene_->click("lodBuild");phase_="job-submit";return;
        }
        if(phase_=="job-submit"){
            if(controller_.selectedJob().isEmpty()||controller_.selectedJob()==previousJob_)return;job_=controller_.selectedJob();report_["submitted_job_id"]=job_;report_["submit_control"]="lodBuild clicked, real production QML parameter construction";phase_="job-wait";return;
        }
        if(phase_=="job-wait"){
            for(const auto &value:controller_.jobs()){
                const auto job=value.toMap();if(job["job_id"].toString()!=job_)continue;const auto state=job["state"].toString();check(state!="failed"&&state!="cancelled"&&state!="interrupted","UI LOD job did not succeed: "+state);
                if(state=="succeeded"&&jobEvidence_.isEmpty())controller_.readJobEvidence(job_);
            }
            if(jobEvidence_.isEmpty())return;const auto status=jobEvidence_["status"].toObject();check(status["kind"]=="lod_generate"&&status["state"]=="succeeded","Unexpected UI job evidence");
            const auto parameters=status["params"].toObject();report_["submitted_parameters"]=parameters;
            const auto typed=parameters["parameters"].toObject(),bake=typed["bake"].toObject();const auto levels=typed["levels"].toArray();
            check(parameters["source_artifact_id"]==options_.submitSource&&levels.size()==1&&levels[0].toObject()["target_triangles"].toInt()==options_.budget&&levels[0].toObject()["texture_resolution"].toInt()==options_.resolution&&bake["device_policy"]=="gpu_required"&&bake["samples"].toInt()==16&&typed["uv"].toObject()["padding_px"].toInt()==4,"Production QML submitted different LOD parameters");
            for(const auto &value:controller_.artifacts()){const auto record=value.toMap();if(record["job_id"].toString()==job_&&record["kind"]=="lod_set"&&record["state"]=="ready"){
                if(!scene_->comboArtifact("lodResult",record["artifact_id"].toString()))return;scene_->click("lodOpenResult");phase_="wait-set";return;}}
            return;
        }
        if(phase_=="wait-set"){if(!lod_.ready())return;prepareManual();return;}
        if(phase_=="manual-select"){scene_->click(QString("lodSelect%1").arg(level_));phase_="manual-capture";return;}
        if(phase_=="manual-capture"){
            visibleLevel();check(lod_.currentLevel()==level_&&cameraState(camera_)==baselineCamera_,"Manual LOD switch changed level/camera/shared clipping");
            check(!scene_->item("textureToggle")->property("checked").toBool()&&scene_->item("materialToggle")->property("checked").toBool()&&scene_->item("normalToggle")->property("checked").toBool()&&scene_->item("aoToggle")->property("checked").toBool(),"LOD switch changed material controls");
            const auto name=QString("LOD%1-neutral-normal.png").arg(level_);check(image.save(options_.directory+"/"+name),"Cannot save LOD screenshot");
            manual_.append(QJsonObject{{"index",level_},{"camera_equal",true},{"capture",name},{"level",QJsonObject::fromVariantMap(lod_.levels()[level_].toMap())},{"active_resources",lod_.activeViewer()->diagnosticSnapshot()}});
            scene_->item("textureToggle")->setProperty("checked",true);phase_="manual-captured";return;
        }
        if(phase_=="manual-captured"){
            visibleLevel();check(cameraState(camera_)==baselineCamera_,"Captured-color mode changed the common camera");
            check(scene_->item("textureToggle")->property("checked").toBool()&&scene_->item("materialToggle")->property("checked").toBool()&&scene_->item("normalToggle")->property("checked").toBool()&&scene_->item("aoToggle")->property("checked").toBool(),"Captured-color material controls are wrong");
            const auto name=QString("LOD%1-captured.png").arg(level_);check(image.save(options_.directory+"/"+name),"Cannot save captured-color LOD screenshot");
            auto record=manual_.last().toObject();record["captured_color_capture"]=name;record["captured_color_binding_verified"]=true;manual_[manual_.size()-1]=record;
            scene_->item("textureToggle")->setProperty("checked",false);
            if(++level_<lod_.levels().size()){phase_="manual-select";return;}
            scene_->toggle("orthographicToggle",false);camera_.fit();scene_->toggle("lodAuto",true);steps_=0;phase_="perspective-far";return;
        }
        if(phase_=="perspective-far"||phase_=="orthographic-far"){
            autoSample(phase_);check(++steps_<40,"Auto did not reach far LOD");if(lod_.currentLevel()==lod_.levels().size()-1){steps_=0;phase_=camera_.orthographic()?"orthographic-near":"perspective-near";}else camera_.zoom(-240);return;
        }
        if(phase_=="perspective-near"||phase_=="orthographic-near"){
            autoSample(phase_);check(++steps_<40,"Auto did not return to LOD0");if(lod_.currentLevel()==0){
                if(!camera_.orthographic()){camera_.zoom(100000);phase_="near-plane";}else{camera_.zoom(std::log(0.5/lod_.screenHeight())*1000);jitterLevel_=lod_.currentLevel();steps_=0;phase_="jitter";}
            }else camera_.zoom(240);return;
        }
        if(phase_=="near-plane"){
            visibleLevel();check(lod_.currentLevel()==0&&lod_.evidence()["near_intersection"].toBool(),"Near-plane crossing did not conservatively retain LOD0");report_["near_plane_passed"]=true;
            scene_->toggle("orthographicToggle",true);camera_.fit();steps_=0;phase_="orthographic-far";return;
        }
        if(phase_=="jitter"){
            autoSample("orthographic-threshold-jitter");check(lod_.currentLevel()==jitterLevel_,"Auto chattered inside the hysteresis band");
            if(++steps_<12){const double target=steps_%2?0.495:0.505;camera_.zoom(std::log(target/lod_.screenHeight())*1000);return;}
            report_["jitter_samples"]=12;report_["resident_before_release"]=lod_.residentBytes();discardBefore_=lod_.evidence()["stale_discard_count"].toInteger();
            // Two ordinary open actions in one turn guarantee an actual obsolete asynchronous completion.
            scene_->item("lodPortablePath")->setProperty("text",bundlePath_);scene_->click("lodOpenPortable");scene_->click("lodOpenPortable");phase_="latest-request";return;
        }
        if(phase_=="latest-request"){
            if(!lod_.ready())return;visibleLevel();check(lod_.evidence()["stale_discard_count"].toInteger()>discardBefore_,"Obsolete LOD callback was not observed/discarded");report_["latest_request_wins"]=true;
            check(lod_.evidence()["file_hashes"]==baseline_["file_hashes"],"LOD files changed between selections");
            if(!options_.switchProject.isEmpty()&&controller_.connected()){
                originalProject_=controller_.projectId();scene_->item("projectPathInput")->setProperty("text",options_.switchProject);scene_->click("openProjectButton");phase_="project-release";
            }else{controller_.clearArtifactSelection();phase_="selection-release";}return;
        }
        if(phase_=="project-release"||phase_=="selection-release"){
            if(phase_=="project-release"&&controller_.projectId()==originalProject_)return;
            check(!lod_.hasSet()&&!lod_.ready()&&lod_.residentBytes()==0&&lod_.residentParts().isEmpty(),"Project/selection retained resident LOD resources");
            if(!lod_.findChildren<Viewer*>().isEmpty()||!scene_->objects("runtimeSurface").isEmpty())return;
            report_["release_scope"]=phase_;report_["resident_after_release"]=0;report_["source_file_hashes"]=baseline_["file_hashes"];report_["initial_lod_evidence"]=baseline_;
            finish(true,{});return;
        }
    }
    Controller &controller_;Viewer &camera_;LodView &lod_;LodAcceptanceOptions options_;std::unique_ptr<LodScene> scene_;
    QJsonObject report_,baseline_,baselineCamera_,jobEvidence_;QJsonArray manual_,autoSamples_;QTimer timer_;QElapsedTimer clock_;
    QString phase_,job_,previousJob_,bundlePath_,originalProject_;int level_=0,steps_=0,jitterLevel_=0;qint64 discardBefore_=0;bool finished_=false;
};
}
std::unique_ptr<QObject> beginLodAcceptance(Controller &controller,Viewer &viewer,LodView &lod,QQmlApplicationEngine &engine,const LodAcceptanceOptions &options){return std::make_unique<LodAcceptance>(controller,viewer,lod,engine,options);}
