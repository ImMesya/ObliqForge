#include "lod_view.h"
#include <QtConcurrent>
#include <QSGRendererInterface>
#ifdef Q_OS_WIN
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <d3d11.h>
#include <wrl/client.h>
#else
#include <QOpenGLContext>
#include <QOpenGLFunctions>
#endif

struct LodView::Gpu {
    QMutex mutex;
#ifdef Q_OS_WIN
    Microsoft::WRL::ComPtr<ID3D11Query> query;
    quint64 generation=0;
    QElapsedTimer clock;
#endif
};

LodView::LodView(Viewer &camera,QObject *parent):QObject(parent),gpu_(std::make_unique<Gpu>()),camera_(camera){
    connect(&camera_,&Viewer::cameraChanged,this,&LodView::updateSelection);
    timer_.setInterval(16);connect(&timer_,&QTimer::timeout,this,&LodView::pump);
}
LodView::~LodView(){if(window_)disconnect(window_,nullptr,this,nullptr);}
void LodView::clear(){
    ++generation_;armedGeneration_=0;completionQueued_=false;timer_.stop();queuedPath_.clear();queuedRegistered_={};
    ready_=false;loading_=false;auto_=false;current_=-1;completedGpuGeneration_=0;error_.clear();parts_.clear();metadata_={};hashes_={};registered_={};lastFailure_={};directory_.clear();unitDescription_.clear();bytes_=0;projection_={};
    for(auto *view:views_)view->deleteLater();views_.clear();emit changed();
}
void LodView::fail(const QString &error){auto before=evidence();before.remove("last_failure");clear();lastFailure_=before;error_=error;emit changed();}
void LodView::request(QString path,QJsonObject registered){clear();loading_=true;queuedPath_=std::move(path);queuedRegistered_=std::move(registered);emit changed();startPending();}
void LodView::openPortable(const QString &path){camera_.clear();request(path,{});}
void LodView::openRegistered(const QJsonObject &artifact){
    const auto relative=artifact["manifest"].toObject()["lods_path"].toString();
    const auto kind=artifact["manifest"].toObject()["kind"].toString();
    if((kind!="lod_set"||relative!="lods.json")&&(kind!="fbx_lod_set"||relative!="fbxlods.json")){fail("Registered LOD set has no supported portable manifest");return;}
    request(QDir(artifact["directory"].toString()).absoluteFilePath(relative),artifact);
}
void LodView::startPending(){
    if(watcher_||queuedPath_.isEmpty())return;
    const auto path=queuedPath_;const auto registered=queuedRegistered_;queuedPath_.clear();queuedRegistered_={};const auto generation=generation_;
    watcher_=new QFutureWatcher<LodBundleData>(this);auto *watcher=watcher_;
    connect(watcher,&QFutureWatcher<LodBundleData>::finished,this,[this,watcher,generation,registered]{
        auto bundle=watcher->result();watcher_=nullptr;watcher->deleteLater();
        if(generation!=generation_){++discarded_;emit staleLoadDiscarded();startPending();return;}
        if(!bundle.error.isEmpty()){fail(bundle.error);return;}
        metadata_=bundle.metadata;hashes_=bundle.hashes;directory_=bundle.directory;registered_=registered;minimum_=bundle.minimum;maximum_=bundle.maximum;
        thresholds_.clear();const auto switching=metadata_["switching"].toObject();const auto thresholds=switching["thresholds"].toArray();for(int i=0;i<bundle.scenes.size()-1;++i)thresholds_.append(thresholds[i].toDouble());hysteresis_=switching["hysteresis"].toDouble();
        for(int index=0;index<bundle.scenes.size();++index){
            auto *view=new Viewer(this);view->setDiagnosticsEnabled(true);view->setPreparedScene(bundle.scenes[index]);views_.append(view);bytes_+=view->residentBytes();
            for(const auto &part:view->parts()){auto record=part.toMap();record["lodIndex"]=index;record["nativeWire"]=QVariant::fromValue(view->nativeWireGeometry());parts_.append(record);}
        }
        if(bytes_>LodResidentLimit){fail("Actual decoded LOD resources exceed 512 MiB resident limit");return;}
        auto shared=bundle.scenes[0];unitDescription_=shared.unitDescription;shared.minimum=minimum_;shared.maximum=maximum_;camera_.initializeSharedCamera(shared);
        preparationClock_.start();timer_.start();emit changed();if(window_)window_->update();
    });
    watcher->setFuture(QtConcurrent::run([path,registered]{return loadLodBundle(path,registered);}));
}
QString LodView::statistics() const{
    if(!hasSet())return {};
    if(!ready_)return QString("LOD resources preparing · %1 MiB decoded geometry/maps (512 MiB limit)").arg(bytes_/1048576.0,0,'f',1);
    const auto level=metadata_["levels"].toArray()[current_].toObject();
    return QString("LOD%1 · %2 actual triangles / %3 requested · %4 geometry vertices / %5 render vertices · %6² maps · %7 · screen height %8 · %9 MiB resident CPU resource bytes")
        .arg(current_).arg(level["actual_triangles"].toInteger()).arg(metadata_["kind"]=="obliqforge_fbx_lod_set"?"frozen source":current_?QString::number(level["requested_triangles"].toInteger()):"source reuse")
        .arg(level["geometry_vertices"].toInteger()).arg(level["render_vertices"].toInteger()).arg(level["texture_resolution"].toInt()).arg(level["quality_status"].toString()).arg(projection_.height,0,'f',3).arg(bytes_/1048576.0,0,'f',1)
        +(metadata_["kind"]=="obliqforge_fbx_lod_set"?" · "+unitDescription_:QString());
}
void LodView::selectLevel(int index){if(!ready_||index<0||index>=views_.size())return;auto_=false;if(current_!=index){current_=index;emit switched(index);}emit changed();}
void LodView::setAutoMode(bool enabled){if(auto_==enabled)return;auto_=enabled;if(enabled&&ready_){const auto next=selectLod(projection_.height,thresholds_,hysteresis_,-1);if(next!=current_){current_=next;emit switched(next);}}updateSelection();emit changed();}
void LodView::setSwitching(const QVariantList &values,double hysteresis){
    if(!hasSet()||values.size()!=views_.size()-1||!std::isfinite(hysteresis)||hysteresis<0||hysteresis>0.25)return;
    QList<double> thresholds;double previous=2;for(const auto &v:values){bool okay=false;const double n=v.toDouble(&okay);if(!okay||!std::isfinite(n)||n<=0||n>1||n>=previous)return;thresholds<<n;previous=n;}thresholds_=thresholds;hysteresis_=hysteresis;updateSelection();emit changed();
}
void LodView::updateSelection(){
    if(!hasSet())return;projection_=projectedSourceHeight(minimum_,maximum_,camera_.cameraPosition(),camera_.cameraRotation(),camera_.radius()*0.001,camera_.orthographic(),camera_.orthographicHeight());
    if(ready_&&auto_&&projection_.valid){const auto next=selectLod(projection_.height,thresholds_,hysteresis_,current_);if(next!=current_){current_=next;emit switched(next);}}
    emit changed();
}
void LodView::attachViewport(QQuickItem *viewport){
    if(viewport_==viewport)return;if(viewport_)disconnect(viewport_,nullptr,this,nullptr);viewport_=viewport;
    if(viewport){connect(viewport,&QQuickItem::windowChanged,this,&LodView::attachWindow);attachWindow(viewport->window());}
}
void LodView::attachWindow(QQuickWindow *window){
    if(window_==window)return;if(window_)disconnect(window_,nullptr,this,nullptr);window_=window;++windowBindings_;
#ifdef Q_OS_WIN
    {QMutexLocker lock(&gpu_->mutex);gpu_->query.Reset();gpu_->generation=0;}
#endif
    if(window)connect(window,&QQuickWindow::afterFrameEnd,this,&LodView::renderFrameEnded,Qt::DirectConnection);
}
void LodView::pump(){
    if(!hasSet()||ready_){timer_.stop();return;}
    // Qt 6.8.5 View3D overrides itemChange without forwarding windowChanged.
    // Reconcile the public current window; the render-control host can differ.
    if(viewport_&&viewport_->window()!=window_)attachWindow(viewport_->window());
    if(preparationClock_.elapsed()>30000){fail("LOD ResourceLoader/GPU preparation deadline exceeded; no unready level displayed");return;}
    bool synchronized=!views_.isEmpty();for(auto *view:views_)synchronized&=view->diagnosticResourceSync()["all_spatial_nodes_synchronized"].toBool();
    if(synchronized&&!armedGeneration_.load()&&!completionQueued_.load())armedGeneration_=generation_;
    if(window_)window_->update();
}
void LodView::renderFrameEnded(){
    ++renderedFrames_;
    const auto generation=armedGeneration_.load();if(!generation||completionQueued_.load())return;
    QMutexLocker lock(&gpu_->mutex);auto *window=qobject_cast<QQuickWindow*>(sender());if(!window)return;
    auto *graphicsInterface=window->rendererInterface();
    auto failure=[this,generation](const QString &message){completionQueued_=true;armedGeneration_=0;QMetaObject::invokeMethod(this,[this,generation,message]{if(generation==generation_)fail(message);},Qt::QueuedConnection);};
#ifdef Q_OS_WIN
    if(graphicsInterface->graphicsApi()!=QSGRendererInterface::Direct3D11){failure("LOD preload completion is qualified only on Direct3D11");return;}
    auto *device=static_cast<ID3D11Device*>(graphicsInterface->getResource(window,QSGRendererInterface::DeviceResource));
    auto *context=static_cast<ID3D11DeviceContext*>(graphicsInterface->getResource(window,QSGRendererInterface::DeviceContextResource));
    if(!device||!context){failure("LOD D3D11 device/context unavailable");return;}
    if(gpu_->generation!=generation){
        gpu_->query.Reset();gpu_->generation=generation;D3D11_QUERY_DESC desc{D3D11_QUERY_EVENT,0};
        if(FAILED(device->CreateQuery(&desc,&gpu_->query))){failure("Cannot create LOD upload completion event");return;}
        context->End(gpu_->query.Get());context->Flush();gpu_->clock.start();return;
    }
    BOOL done=FALSE;const auto status=context->GetData(gpu_->query.Get(),&done,sizeof done,D3D11_ASYNC_GETDATA_DONOTFLUSH);
    if(status==S_OK&&done){completionQueued_=true;armedGeneration_=0;gpu_->query.Reset();QMetaObject::invokeMethod(this,[this,generation]{gpuCompleted(generation);},Qt::QueuedConnection);}
    else if(FAILED(status)||gpu_->clock.elapsed()>10000)failure("LOD GPU preparation did not complete within the bounded deadline");
#else
    auto *context = QOpenGLContext::currentContext();
    if (graphicsInterface->graphicsApi() != QSGRendererInterface::OpenGL || !context || !context->isValid()) {
        failure("LOD preparation requires an active OpenGL context");
        return;
    }
    context->functions()->glFinish();
    completionQueued_ = true;
    armedGeneration_ = 0;
    QMetaObject::invokeMethod(this, [this, generation] { gpuCompleted(generation); }, Qt::QueuedConnection);
#endif
}
void LodView::gpuCompleted(quint64 generation){
    if(generation!=generation_||!hasSet()){++discarded_;emit staleLoadDiscarded();return;}
    for(auto *view:views_)if(!view->diagnosticResourceSync()["all_spatial_nodes_synchronized"].toBool()){fail("LOD resources changed before switch");return;}
    completionQueued_=false;completedGpuGeneration_=generation;ready_=true;loading_=false;current_=0;timer_.stop();updateSelection();emit loaded();emit switched(current_);emit changed();
}
QJsonObject LodView::evidence() const{
    QJsonArray resources;for(auto *view:views_)resources.append(view->diagnosticSnapshot());
    return {{"portable_manifest",directory_+"/"+(metadata_["kind"]=="obliqforge_fbx_lod_set"?"fbxlods.json":"lods.json")},{"bundle_kind",metadata_["kind"]},{"generation",qint64(generation_)},{"completed_gpu_generation",qint64(completedGpuGeneration_)},{"armed_gpu_generation",qint64(armedGeneration_.load())},{"completion_queued",completionQueued_.load()},{"observed_frame_ends",qint64(renderedFrames_.load())},{"window_bindings",qint64(windowBindings_)},{"attached_window",QString::number(reinterpret_cast<quintptr>(window_.data()),16)},{"viewport_window",QString::number(reinterpret_cast<quintptr>(viewport_?viewport_->window():nullptr),16)},{"ready",ready_},{"active_level",currentLevel()},{"auto",auto_},{"screen_height",projection_.height},{"near_intersection",projection_.nearIntersection},{"behind",projection_.behind},{"resident_bytes",bytes_},{"resident_limit",LodResidentLimit},{"resources",resources},{"file_hashes",hashes_},{"stale_discard_count",qint64(discarded_)},{"switching_metric","source_bbox_projected_height"},{"hysteresis",hysteresis_},{"last_failure",lastFailure_},{"integrity_scope",registered_.isEmpty()?"Portable internal checksum consistency; no independent authenticity anchor":"Original registered worker artifact inventory plus portable inventory"}};
}
