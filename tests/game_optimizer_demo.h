#pragma once
#include "../src/desktop/controller.h"
#include "../src/desktop/viewer.h"
#include "../src/qualification/run.h"
#include <QJSValue>
#include <QQuickItem>
#include <QQuickWindow>
#include <QSGRendererInterface>
#include <QtMath>
#include <algorithm>

inline int captureGameOptimizerComparison(QQuickWindow &window,Controller &controller,Viewer &viewer,
    const QJsonObject &request) {
    const auto output=request["output"].toString();
    const auto source=request["source"].toString(),optimized=request["optimized"].toString();
    check(!output.isEmpty()&&!QFileInfo::exists(output)&&QDir().mkpath(output),"Comparison requires a new output directory");
    const auto wait=[&](const auto &ready,const QString &message,int timeout=90000) {
        QElapsedTimer timer;timer.start();
        while(!ready()&&timer.elapsed()<timeout) {
            QCoreApplication::processEvents(QEventLoop::AllEvents,50);
            QThread::msleep(15);
        }
        check(ready(),message+" / "+controller.error()+" / "+viewer.error());
    };
    const auto controls=[&](const char *name) {
        auto *object=window.findChild<QObject *>(name);
        check(object,QString("Missing comparison control: ")+name);
        return object;
    };
    const auto loaded=[&](const QString &id) {
        return !viewer.loading()&&viewer.loadedArtifactId()==id&&!viewer.parts().isEmpty();
    };
    wait([&]{return window.isExposed()&&controller.connected()&&!controller.projectId().isEmpty();},"Project did not open");
    auto *inspectorTabs=controls("studioInspectorTabs");
    auto *sources=controls("studioSources");
    check(inspectorTabs->property("currentIndex").toInt()==0&&!sources->property("visible").toBool(),
          "A model project should open in Optimize without the source-photo sidebar");
    inspectorTabs->setProperty("currentIndex",1);
    check(sources->property("showPhotoControls").toBool(),"The Photos tab lost photo import controls");
    inspectorTabs->setProperty("currentIndex",0);
    controls("gameOptimizationPreset")->setProperty("currentIndex",request["preset_index"].toInt(2));
    auto *compare=controls("compareOptimizationSource");
    auto *viewport=qobject_cast<QQuickItem*>(controls("runtimeViewport"));
    wait([&]{return viewport&&viewport->height()>100&&viewport->width()>100;},"Comparison viewport unavailable",10000);
    controls("studioViewportGrid")->setProperty("checked",false);
    auto *material=controls("materialToggle");
    auto *wire=controls("wireToggle"),*texture=controls("textureToggle");
    QJsonArray frames;
    const auto capture=[&](const QString &name,bool withStudio=false) {
        QElapsedTimer settle;settle.start();
        while(settle.elapsed()<320) {
            QCoreApplication::processEvents(QEventLoop::AllEvents,40);
            QThread::msleep(10);
        }
        auto frame=window.grabWindow();
        check(!frame.isNull()&&window.rendererInterface()->graphicsApi()==QSGRendererInterface::Direct3D11,
              "Comparison requires a rendered Direct3D 11 frame");
        if(!withStudio) {
            const qreal dpi=frame.devicePixelRatio();
            const auto bounds=viewport->mapRectToScene(QRectF(0,0,viewport->width(),viewport->height()));
            const QRect rect=QRectF(bounds.x()*dpi,bounds.y()*dpi,bounds.width()*dpi,bounds.height()*dpi).toAlignedRect();
            check(frame.rect().contains(rect),"Invalid viewport bounds");
            frame=frame.copy(rect);
        }
        const auto namePath=name+".png";
        check(frame.save(output+"/"+namePath),"Could not save comparison frame");
        frames.append(QJsonObject{{"file",namePath},{"artifact_id",viewer.loadedArtifactId()},
            {"width",frame.width()},{"height",frame.height()}});
    };
    const auto position=[&]{const auto p=viewer.cameraPosition();return QJsonArray{p.x(),p.y(),p.z()};};
    const auto rotation=[&]{const auto q=viewer.cameraRotation();return QJsonArray{q.scalar(),q.x(),q.y(),q.z()};};
    const auto switchTo=[&](const QString &id) {
        const auto p=position(),r=rotation();
        const auto h=viewer.orthographicHeight();
        check(compare->property("visible").toBool()&&compare->property("enabled").toBool()
            &&QMetaObject::invokeMethod(compare,"clicked"),"Source comparison action unavailable");
        wait([&]{return loaded(id);},"Comparison mesh did not load");
        check(position()==p&&rotation()==r&&viewer.orthographic()&&viewer.orthographicHeight()==h,
              "The comparison changed camera framing");
    };
    controller.openArtifact(optimized);
    wait([&]{return loaded(optimized);},"Optimized asset did not open");
    const auto manifest=controller.selectedArtifact().value("manifest").toMap();
    check(manifest.value("lineage").toMap().value("master_artifact_id").toString()==source,"Comparison source is unrelated to the result");
    QJsonObject settingsCheck;
    if(request["check_game_settings"].toBool()) {
        check(material->property("checked").toBool()&&texture->property("checked").toBool(),
              "Imported assets should start with lit materials");
        auto *panel=controls("gameOptimizationPanel"),*preset=controls("gameOptimizationPreset");
        auto *limit=controls("gameTriangleLimit"),*maps=controls("gameTextureSize"),*device=controls("gameBakeDevice");
        auto *run=controls("runGameOptimizationButton"),*advanced=controls("gameSettingsToggle");
        auto *warning=controls("gamePreviousExport");
        wait([&]{return panel->property("sourceTriangles").toInt()>0 && !controller.jobs().isEmpty();},"Imported model data unavailable");
        const int count=panel->property("sourceTriangles").toInt();
        const auto raw=panel->property("resultInfo");
        const auto info=(raw.metaType()==QMetaType::fromType<QJSValue>()?raw.value<QJSValue>().toVariant():raw).toMap();
        const auto job=info.value("job").toMap();
        check(job.value("type")=="optimize_game_asset" && job.value("result").toMap().value("artifact_id")==optimized,
              "The optimizer details used a child job instead of the matching workflow");
        const auto params=job.value("params").toMap();
        const int index=preset->property("currentIndex").toInt();
        check(params.value("mesh_profile")==preset->property("currentValue"),"Select the actual preset for the settings test");
        const int targets[]={count,std::min(count,std::clamp(int(count*.45),500,100000)),std::min(count,std::clamp(int(count*.15),500,25000))};
        for(int i=0;i<3;++i) {
            preset->setProperty("currentIndex",i);
            check(panel->property("initialTarget").toInt()==targets[i] && panel->property("resolution").toInt()==(4096>>i),
                  "Incorrect preset budget or map resolution");
        }
        preset->setProperty("currentIndex",index);
        advanced->setProperty("checked",true);
        limit->setProperty("text","499");
        check(!run->property("enabled").toBool() && !panel->property("validLimit").toBool() && !panel->property("initialTarget").toInt(),
              "Invalid manual limit accepted");
        limit->setProperty("text","500");
        check(panel->property("initialTarget").toInt()==std::min(500,count),"Manual limit ignored in the starting estimate");
        const auto cap=params.value("triangle_limit").toString();
        const int mapIndex=QList<int>{0,1024,2048,4096}.indexOf(params.value("texture_size",0).toInt());
        const int deviceIndex=QStringList{"gpu_preferred","cpu_only","gpu_required","cuda_required","hip_required"}.indexOf(params.value("bake_device","gpu_preferred").toString());
        if(controller.cyclesHipSupported()){
            for(int i:{3,4}){
                device->setProperty("currentIndex",i);
                check(device->property("currentValue").toString()==(i==3?"cuda_required":"hip_required"),
                      "Incorrect vendor-specific baking policy");
            }
        }
        check(mapIndex>=0 && deviceIndex>=0,"Unknown map or device option");
        limit->setProperty("text",cap);
        maps->setProperty("currentIndex",mapIndex);
        device->setProperty("currentIndex",deviceIndex);
        const auto previous=[&]{return panel->property("previousExport").toBool() && warning->property("visible").toBool()
            && controller.selectedArtifactId()==optimized;};
        wait([&]{return panel->property("resultId").toString()==optimized && !panel->property("previousExport").toBool();},
             "Matching settings did not identify the current result");
        capture("studio-settings",true);
        if(request["capture_setup_pages"].toBool()) {
            auto *settings=controls("studioSettings");
            settings->setProperty("page",1);
            check(QMetaObject::invokeMethod(settings,"open"),"Settings did not open");
            wait([&]{return settings->property("visible").toBool()&&
                !controls("blenderLocationPath")->property("text").toString().isEmpty();},"Blender path not shown");
            capture("tools",true);
            settings->setProperty("page",2);
            wait([&]{return controls("processingLastBake")->property("text").toString().contains(
                    request["expected_bake"].toString("CUDA"));},"Previous bake device not shown");
            capture("processing",true);
            check(QMetaObject::invokeMethod(settings,"close"),"Settings did not close");
        }
        limit->setProperty("text",cap=="500"?"501":"500");
        check(previous(),"Triangle limit change did not mark the open result as previous");
        limit->setProperty("text",cap);
        maps->setProperty("currentIndex",panel->property("resolution").toInt()==1024?2:1);
        check(previous(),"Map change did not mark the open result as previous");
        maps->setProperty("currentIndex",mapIndex);
        device->setProperty("currentIndex",deviceIndex==1?2:1);
        check(previous(),"Bake device change did not mark the open result as previous");
        device->setProperty("currentIndex",deviceIndex);
        advanced->setProperty("checked",false);
        check(!panel->property("previousExport").toBool() && controls("exportGameResult")->property("enabled").toBool(),
              "Matching result was not restored");
        settingsCheck={{"state","passed"},{"source_triangles",count},{"estimated_targets",QJsonArray{targets[0],targets[1],targets[2]}},
            {"parameters",QJsonObject::fromVariantMap(params)},{"export_warning_checked",true}};
    }
    viewer.setOrthographic(true);
    viewer.fit();
    capture("studio-overview",true);
    capture("optimized-overview");
    switchTo(source);
    capture("source-overview");

    // Locate the detail in the standard square preview. The preview and Studio use
    // the same (1, -1, 0.65) viewing direction for an imported static asset.
    const auto focus=request["focus"].toArray();
    const double frameHeight=request["frame_height"].toDouble();
    check(focus.size()==2&&frameHeight>0.05&&frameHeight<0.8,"Invalid detail framing");
    viewer.fit();
    const double previewHeight=viewer.radius()*2.2;
    const double height=viewer.orthographicHeight();
    const double distance=height/(2*std::tan(qDegreesToRadians(22.5)));
    const double pixelsPerUnit=viewport->height()/distance;
    viewer.pan(float((0.5-focus[0].toDouble())*previewHeight*pixelsPerUnit),
               float((0.5-focus[1].toDouble())*previewHeight*pixelsPerUnit),float(viewport->height()));
    viewer.zoom(float(1000*std::log(height/(frameHeight*previewHeight))));
    const auto detailPosition=position(),detailRotation=rotation();
    const auto detailHeight=viewer.orthographicHeight();
    const auto detail=[&](const QString &name) {
        material->setProperty("checked",true);
        texture->setProperty("checked",true);
        capture(name+"-material");
        material->setProperty("checked",false);
        texture->setProperty("checked",true); wire->setProperty("checked",false);
        capture(name+"-color");
        texture->setProperty("checked",false);
        capture(name+"-solid");
        wire->setProperty("checked",true);
        capture(name+"-wire");
        wire->setProperty("checked",false); texture->setProperty("checked",true);
        material->setProperty("checked",true);
    };
    detail("source-detail");
    switchTo(optimized);
    detail("optimized-detail");
    capture("studio-detail",true);
    check(!viewer.holdCamera(),"The comparison left the camera locked");
    writeJson(output+"/comparison.json",{{"status","passed"},{"source",source},{"optimized",optimized},
        {"frames",frames},{"settings_check",settingsCheck},{"camera",QJsonObject{{"orthographic",true},{"position",detailPosition},
            {"rotation_wxyz",detailRotation},{"height",detailHeight}}},
        {"scope","Actual Studio D3D11 viewports with matching camera, lit material, base color, solid and wireframe"}});
    return 0;
}
