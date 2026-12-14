#pragma once
#include "../src/desktop/controller.h"
#include "../src/desktop/viewer.h"
#include "../src/qualification/run.h"
#include <QQuickItem>
#include <QQuickWindow>
#include <QSGRendererInterface>
#include <QtMath>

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
    check(viewport&&viewport->height()>100,"Comparison viewport unavailable");
    controls("studioViewportGrid")->setProperty("checked",false);
    controls("materialToggle")->setProperty("checked",false);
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
        texture->setProperty("checked",true); wire->setProperty("checked",false);
        capture(name+"-color");
        texture->setProperty("checked",false);
        capture(name+"-solid");
        wire->setProperty("checked",true);
        capture(name+"-wire");
        wire->setProperty("checked",false); texture->setProperty("checked",true);
    };
    detail("source-detail");
    switchTo(optimized);
    detail("optimized-detail");
    capture("studio-detail",true);
    check(!viewer.holdCamera(),"The comparison left the camera locked");
    writeJson(output+"/comparison.json",{{"status","passed"},{"source",source},{"optimized",optimized},
        {"frames",frames},{"camera",QJsonObject{{"orthographic",true},{"position",detailPosition},
            {"rotation_wxyz",detailRotation},{"height",detailHeight}}},
        {"scope","Actual Studio D3D11 viewports; same camera and camera-aligned lighting; base color, solid, and triangle wire"}});
    return 0;
}
