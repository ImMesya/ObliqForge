#pragma once
#include "../src/desktop/controller.h"
#include "../src/desktop/viewer.h"
#include "../src/desktop/photo_workspace.h"
#include "../src/qualification/run.h"
#include <QQuickItem>
#include <QQuickWindow>
#include <QJSValue>
#include <tuple>
#include "game_optimizer_demo.h"

inline int checkStudioLanguage(QQuickWindow &window, const QJsonObject &request) {
    const auto output=request["output"].toString();
    check(!output.isEmpty() && !QFileInfo::exists(output) && QDir().mkpath(output),"Language check requires a new output directory");
    auto find=[&](const char *name){
        auto *object=window.findChild<QObject*>(name);
        check(object,QString("Missing QML control ")+name);
        return object;
    };
    auto *settings=find("studioSettings");
    auto *picker=find("studioLanguage");
    auto *units=find("fbxUnits");
    auto *axes=find("fbxSourceAxes");
    auto *quality=find("guidedMeshProfile");
    auto *maskPanel=find("photoMaskPanel");
    auto *photoMaskTool=find("maskTool");
    auto *projectDialog=find("studioNewProject");
    auto *localeLabel=find("studioLocaleLabel");
    auto *projectName=find("guidedProjectName");
    auto *workerStatus=find("studioWorkerStatus");
    settings->setProperty("page",0);
    QMetaObject::invokeMethod(settings,"open");
    units->setProperty("currentIndex",1);
    axes->setProperty("currentIndex",1);
    quality->setProperty("currentIndex",2);
    photoMaskTool->setProperty("currentIndex",1);
    projectName->setProperty("text","Keep this project draft");
    QJsonArray results;
    auto verify=[&](const QJsonObject &expected){
        QCoreApplication::processEvents();
        for(const auto &entry: {std::tuple{settings,"title","settings"},std::tuple{localeLabel,"text","label"},
                std::tuple{projectDialog,"title","new_project"},std::tuple{units,"displayText","units"},
                std::tuple{axes,"displayText","axes"},std::tuple{maskPanel,"title","masks"},
                std::tuple{photoMaskTool,"displayText","polygon"},std::tuple{workerStatus,"text","worker"},
                std::tuple{static_cast<QObject*>(&window),"visibleError","runtime_error"}}) {
            const auto &[object,property,key]=entry;
            const auto actual=object->property(property).toString();
            check(!actual.isEmpty() && actual==expected[key].toString(),QString("Incorrect %1 for %2: %3")
                  .arg(QString::fromLatin1(key),expected["code"].toString(),actual));
        }
        check(picker->property("currentIndex").toInt()==expected["index"].toInt(),"Language selector did not follow the saved language");
        check(units->property("currentIndex").toInt()==1 && axes->property("currentIndex").toInt()==1
              && quality->property("currentIndex").toInt()==2 && photoMaskTool->property("currentIndex").toInt()==1,
              "Changing language changed a selected option");
        check(projectName->property("text")=="Keep this project draft","Changing language reset a project draft");
        results.append(expected);
        if(request["capture"].toBool()){
            const auto frame=window.grabWindow();
            check(!frame.isNull() && frame.save(output+"/"+expected["code"].toString()+".png"),"Could not capture the localized settings");
        }
    };
    verify(request["initial"].toObject());
    if(request["capture"].toBool()){
        auto *popup=picker->property("popup").value<QObject*>();
        check(popup&&QMetaObject::invokeMethod(popup,"open"),"Could not open the language choices");
        QCoreApplication::processEvents();
        check(window.grabWindow().save(output+"/languages.png"),"Could not capture the language choices");
        QMetaObject::invokeMethod(popup,"close");
    }
    for(const auto &locale:request["switch_to"].toArray()){
        const auto expected=locale.toObject();
        const auto index=expected["index"].toInt();
        picker->setProperty("currentIndex",index);
        check(QMetaObject::invokeMethod(picker,"activated",Q_ARG(int,index)),"Could not switch language through Settings");
        verify(expected);
    }
    writeJson(output+"/result.json",{{"state","passed"},{"checked",results}});
    return 0;
}

// Explicit acceptance entry point, consistent with the desktop's other QML checks.
inline int checkStudioSetup(QQuickWindow &window, Controller &controller, const QJsonObject &request) {
    const auto output=request["output"].toString();
    check(!output.isEmpty() && !QFileInfo::exists(output) && QDir().mkpath(output), "Guide check requires a new output directory");
    const auto control=[&](const char *name) {
        auto *object=window.findChild<QObject*>(name);
        check(object, QString("Missing guide control: ")+name);
        return object;
    };
    const auto wait=[&](const auto &ready, const QString &reason) {
        QElapsedTimer elapsed;
        elapsed.start();
        while(!ready() && elapsed.elapsed()<15000) {
            QCoreApplication::processEvents(QEventLoop::AllEvents,50);
            QThread::msleep(10);
        }
        check(ready(),reason+" / "+controller.error());
    };
    const auto invoke=[&](const char *name,const char *method) {
        check(QMetaObject::invokeMethod(control(name),method),QString("Could not invoke ")+name+"."+method);
        QCoreApplication::processEvents();
    };
    const auto click=[&](const char *name) {
        check(control(name)->property("visible").toBool() && control(name)->property("enabled").toBool(),QString("Unavailable button: ")+name);
        invoke(name,"clicked");
    };
    const auto capture=[&](const char *file) {
        if(request["capture"].toBool())
            check(window.grabWindow().save(QDir(output).filePath(file)),QString("Could not capture guide: ")+file);
    };
    auto *guide=control("studioFirstRun");
    const auto scenario=request["studio_setup_check"].toString();
    check(QStringList{"first","first-connected","return","blocked"}.contains(scenario),"Unknown setup check");
    const bool fresh=scenario!="return";
    QCoreApplication::processEvents();
    if(fresh) {
        wait([&]{return guide->property("visible").toBool();},"First launch did not open the setup guide");
        if(scenario!="first-connected") {
            check(!controller.connected(),"Fresh fixture unexpectedly has a worker");
            capture("worker-offline.png");
            click("setupWorkerAction");
            if(scenario=="blocked") {
                wait([&]{return controller.error().contains(request["expected_error"].toString()) && !controller.error().isEmpty();},
                     "Worker did not report the expected start failure");
                check(control("setupWorkerAction")->property("visible").toBool(),"Retry is unavailable after a failed start");
#ifdef Q_OS_WIN
                if(request["expected_error"].toString().contains("already owns"))
                    check(control("setupOpenRunningWorkspace")->property("visible").toBool(),"Occupied account did not offer its running workspace");
#endif
                capture("worker-failure.png");
                click("setupNext");
                capture("tools.png");
                if(request.contains("expect_download"))
                    check(control("setupInstallBlender")->property("visible").toBool()==request["expect_download"].toBool(),"Incorrect Blender download availability");
                click("setupNext");
                check(!control("setupNewProject")->property("enabled").toBool(),"Offline guide enabled project creation");
                capture("offline-project.png");
                click("setupSkip");
                if(request["expect_download"].toBool()) {
                    control("guidedMethod")->setProperty("currentIndex",0);
                    invoke("guidedScan","submit");
                    check(guide->property("visible").toBool() && guide->property("toolsOnly").toBool() &&
                          guide->property("step").toInt()==1,"Missing Blender did not open the modeling tools");
                    click("setupNext");
                    check(!guide->property("visible").toBool(),"Could not return from tool setup");
                }
                writeJson(output+"/result.json",{{"state","passed"},{"worker_connected",false},{"start_error",controller.error()}});
                return 0;
            }
        }
    } else {
        check(!guide->property("visible").toBool(),"Guide was shown again on return");
        invoke("studioSetupGuideAction","triggered");
    }
    wait([&]{return controller.connected() && !controller.projectStorage().isEmpty();},"Local worker did not connect");
    check(guide->property("visible").toBool() && guide->property("step").toInt()==0,"Guide did not open at the worker step");
    if(controller.gameOptimizationAvailable()) {
        check(control("studioWelcomeTitle")->property("text").toString()==QStringLiteral("Optimize a game model"),
              "The connected welcome screen does not lead with the optimizer");
        check(control("studioWelcomeDescription")->property("text").toString().contains(QStringLiteral("FBX or GLB")),
              "The welcome screen does not explain the optimizer input");
    }
    capture("worker-ready.png");
    if(request["check_import_prompt"].toBool()) {
        click("setupSkip");
        wait([&]{return !controller.projectId().isEmpty() && control("importGameMeshButton")->property("visible").toBool();},
             "Open an empty model project for the import prompt check");
        check(!controller.blenderLocation().contains("executable_verified"),"Import test needs an unchecked configuration");
        click("importGameMeshButton");
        wait([&]{return guide->property("visible").toBool() && guide->property("toolsOnly").toBool()
                     && guide->property("step").toInt()==1 && !controller.blenderLocation().value("executable_verified").toBool();},
             "Import without Blender did not open setup");
        capture("import-setup.png");
        click("setupNext");
        invoke("studioSetupGuideAction","triggered");
    }
    click("setupNext");
    if(request["expect_discovered_blender"].toBool())
        wait([&]{return control("setupUseBlender")->property("visible").toBool();},"Installed Blender not offered");
    if(request.contains("local_blender")) {
        const auto local=request["local_blender"].toString();
        if(request["activate_discovered_blender"].toBool()) {
            auto *choices=control("setupDiscoveredBlenders");
            const auto trusted=QFileInfo(QDir::fromNativeSeparators(local)).canonicalFilePath();
            const auto selected=[&] {
                return control("setupUseBlender")->property("executablePath").toString();
            };
            for(int i=0;i<choices->property("count").toInt()&&QFileInfo(selected()).canonicalFilePath()!=trusted;++i)
                choices->setProperty("currentIndex",i);
            check(!trusted.isEmpty()&&QFileInfo(selected()).canonicalFilePath()==trusted,
                  "Unexpected discovery candidate: "+selected());
            capture("discovered.png");
            click("setupUseBlender");
        } else controller.chooseBlender(local);
        wait([&]{return controller.blenderLocation().value("fbx_modules_verified").toBool()&&!controller.exportProfiles().isEmpty();},
             "The selected Blender did not enable the bundled FBX profiles");
    }
    const bool verified=guide->property("blenderReady").toBool();
    check(guide->property("step").toInt()==1 && control("setupSelectBlender")->property("visible").toBool()!=verified,
          "Blender selection differs from the actual verification state");
    const auto scanProfile=guide->property("scanProfile").toString();
    if(request.contains("expected_scan_profile")) {
        check(scanProfile==request["expected_scan_profile"].toString(),"Incorrect setup scan profile: "+scanProfile);
        check(control("guidedScan")->property("profileKey").toString()==scanProfile,"Guided scan selected a different profile");
        check(control("profileSelector")->property("selectedKey").toString()==scanProfile,"Advanced scan selected a different profile");
    }
    if(request.contains("expect_download"))
        check(control("setupInstallBlender")->property("visible").toBool()==request["expect_download"].toBool(),"Incorrect Blender download availability");
    capture("tools.png");
    click("setupNext");
    check(guide->property("step").toInt()==2,"Missing project step");
    capture("project.png");
    click(fresh?"setupNewProject":"setupOpenProject");
    wait([&]{return !guide->property("visible").toBool() && control(fresh?"studioNewProject":"studioOpenProject")->property("visible").toBool();},
         "Guide did not open the requested project dialog");
    invoke(fresh?"studioNewProject":"studioOpenProject","close");
    invoke("studioSetupGuideAction","triggered");
    click("setupSkip");
    check(!guide->property("visible").toBool(),"Skipping the guide did not close it");
    writeJson(output+"/result.json",{{"state","passed"},{"first_launch",fresh},{"worker_connected",true},
              {"blender_verified",verified},{"scan_profile",scanProfile},{"project_action",fresh?"new":"open"}});
    return 0;
}

inline int checkGuidedWorkspace(QQuickWindow &window,Controller &controller,Viewer &viewer,PhotoWorkspace &photos,const QString &requestFile) {
    try {
        const auto request=readJson(requestFile);
        if(request.contains("capture_width")&&request.contains("capture_height"))
            window.resize(request["capture_width"].toInt(),request["capture_height"].toInt());
        if(request["studio_language_check"].toBool())
            return checkStudioLanguage(window,request);
        if(request.contains("studio_setup_check"))
            return checkStudioSetup(window,controller,request);
        if(request["capture_game_comparison"].toBool())
            return captureGameOptimizerComparison(window,controller,viewer,request);
        const auto output=request["output"].toString(), name=request["new_project_name"].toString();
        const QFileInfo input(request["photo_folder"].toString());
        check(input.isDir() && !name.isEmpty() && !output.isEmpty() && !QFileInfo::exists(output) && QDir().mkpath(output),
              "Acceptance requires a photo folder, a new project name and a new output directory");
        auto wait=[&](const std::function<bool()> &ready,const QString &reason,int timeout=60000){
            QElapsedTimer timer;timer.start();
            while(!ready() && timer.elapsed()<timeout){QCoreApplication::processEvents(QEventLoop::AllEvents,50);QThread::msleep(15);}
            check(ready(),reason+" / "+controller.error()+" / "+photos.error());
        };
        auto find=[&](const char *id){
            auto *object=window.findChild<QObject*>(id);
            check(object,QString("Missing QML control ")+id);return object;
        };
        auto click=[&](const char *id){
            auto *object=find(id);
            check(object->property("enabled").toBool() && QMetaObject::invokeMethod(object,"clicked"),QString("Unavailable action ")+id);
        };
        wait([&]{return controller.connected() && !controller.projectStorage().isEmpty();},"Workspace storage unavailable");
        const auto existing=request["open_project"].toString();
        if(existing.isEmpty())newProjectPath(controller.projectStorage(),name);
        if(controller.projectId().isEmpty())check(!find("planReconstruction")->property("enabled").toBool(),"Empty project allowed planning");
        check(!find("studioSettings")->property("visible").toBool(),"Settings appeared on startup");
        auto capture=[&](const QString &file){
            wait([&]{return window.isExposed();},"Studio window could not render",4000);
            QCoreApplication::processEvents();const auto frame=window.grabWindow();
            check(!frame.isNull() && frame.save(output+"/"+file),"Could not capture desktop");
        };
        auto open=[&](const char *id){check(QMetaObject::invokeMethod(find(id),"open"),QString("Could not open ")+id);};
        auto close=[&](const char *id){check(QMetaObject::invokeMethod(find(id),"close"),QString("Could not close ")+id);};
        auto asMap=[](const QVariant &value){
            return value.metaType()==QMetaType::fromType<QJSValue>()?value.value<QJSValue>().toVariant().toMap():value.toMap();
        };
        if(request.contains("inspect_source_comparison")){
            const auto id=request["inspect_source_comparison"].toString();
            wait([&]{return !existing.isEmpty() && QFileInfo(controller.projectPath())==QFileInfo(existing);},"Inspection project did not open");
            controller.openArtifact(id);
            wait([&]{return viewer.loadedArtifactId()==id && !viewer.parts().isEmpty();},"Inspection model did not open");
            check(QMetaObject::invokeMethod(&window,"showResultDetails"),"Result details unavailable");
            wait([&]{return find("openSourceComparison")->property("visible").toBool();},"Source comparisons missing");
            click("openSourceComparison");
            auto *role=find("comparisonRole");
            auto *image=find("comparisonImage");
            const int count=role->property("count").toInt();
            check(count>=4,"Expected four or more photographed views");
            check(role->property("width").toInt()>=120,"Comparison view selector cannot display its options");
            QStringList tested;
            for(int i=0;i<count;++i){
                role->setProperty("currentIndex",i);
                check(!role->property("displayText").toString().isEmpty(),"Missing comparison view label");
                wait([&]{return image->property("status").toInt()==1 && image->property("source").toUrl().fileName()==role->property("currentText").toString()+".png";},"Comparison view did not render");
                tested<<role->property("currentText").toString();
                if(i==0)capture("comparison.png");
            }
            writeJson(output+"/result.json",{{"state","passed"},{"artifact_id",id},{"roles",QJsonArray::fromStringList(tested)}});
            return 0;
        }
        if(request.contains("inspect_material_uv")){
            const auto id=request["inspect_material_uv"].toString();
            wait([&]{return !existing.isEmpty() && QFileInfo(controller.projectPath())==QFileInfo(existing);},"Inspection project did not open");
            controller.openArtifact(id);
            wait([&]{return viewer.loadedArtifactId()==id && !viewer.parts().isEmpty();},"Inspection model did not open");
            auto *material=find("materialToggle");
            auto *inspector=find("studioAtlasInspector");
            check(material->property("enabled").toBool(),"Material unavailable for textured model");
            click("studioDisplay");
            check(QMetaObject::invokeMethod(material,"click") && material->property("checked").toBool(),"Could not select the material");
            capture("material.png");
            click("studioUvTab");
            wait([&]{return inspector->property("ready").toBool() && inspector->property("visible").toBool();},"UV layout did not render");
            const auto materialParts=viewer.parts();
            for(int i=0;i<materialParts.size();++i){
                find("studioAtlasSlot")->setProperty("currentIndex",i);
                wait([&]{return inspector->property("ready").toBool() && asMap(inspector->property("part")).value("name")==materialParts[i].toMap().value("name");},"UV atlas did not follow material selection");
            }
            capture("texture-and-uv.png");
            auto *wire=find("studioAtlasWire");
            auto *color=find("studioAtlasColor");
            check(QMetaObject::invokeMethod(wire,"click") && !inspector->property("wire").toBool(),"Could not view color texture alone");
            capture("texture.png");
            check(QMetaObject::invokeMethod(color,"click") && inspector->property("wire").toBool() && !inspector->property("color").toBool(),"Could not view UV edges alone");
            capture("uv.png");
            const QImage texture(output+"/texture.png"),edges(output+"/uv.png");
            const QRect center(texture.width()/3,texture.height()/3,texture.width()/3,texture.height()/3);
            check(!texture.isNull() && !edges.isNull() && texture.copy(center)!=edges.copy(center),"Texture and UV produced the same viewport pixels");
            writeJson(output+"/result.json",{{"state","passed"},{"artifact_id",id},{"material_slots",materialParts.size()},
                    {"final_material",viewer.hasFinalMaterial()},{"normal_map",viewer.hasNormalMap()},{"ao_map",viewer.hasAoMap()}});
            return 0;
        }
        if(request["studio_export_test"].toBool()){
            const auto project=request["open_project"].toString();
            wait([&]{return QFileInfo(project)==QFileInfo(controller.projectPath())&&!controller.jobs().isEmpty();},"Isolated export fixture unavailable");
            const auto seed=readJson(project+"/studio-export-seed.json");
            check(seed["project_id"]==controller.projectId(),"Export fixture identity differs");
            const bool cancelExport=request["cancel_export"].toBool();
            QJsonArray results;
            for(const bool fbx:{false,true}){
                if(cancelExport&&!fbx)continue;
                const auto source=seed[fbx?"fbx_source":"legacy_source"].toString();
                controller.openArtifact(source);
                wait([&]{return controller.selectedArtifactId()==source&&!viewer.loading()&&!viewer.parts().isEmpty();},"Export source could not load");
                const auto selected=controller.selectedArtifact();
                open("studioExport");
                find("studioExportFormats")->setProperty("currentIndex",fbx?2:0);
                if(fbx){
                    int index=-1;const auto profiles=controller.exportProfiles();
                    for(int i=0;i<profiles.size();++i)if(profiles[i].toMap()["export_profile"]=="fbx-static-interchange-v1")index=i;
                    check(index>=0,"Pinned static FBX profile is unavailable");
                    find("fbxProfile")->setProperty("currentIndex",index);
                    find("fbxUnits")->setProperty("currentIndex",0);
                    find("fbxUnknownUnits")->setProperty("checked",true);
                    find("fbxSourceAxes")->setProperty("currentIndex",0);
                    if(cancelExport)find("fbxUniformScale")->setProperty("text","1.037");
                    check(find("studioPlanFbx")->property("visible").toBool(),"FBX source verification is hidden");
                    click("studioPlanFbx");
                    wait([&]{return controller.exportPlanReady();},"Worker did not validate the selected FBX source",90000);
                    check(controller.exportPlan().value("source_manifest_sha256")==selected.value("manifest_sha256"),"FBX plan did not pin the selected source");
                }else{
                    find("allowUnknownScale")->setProperty("checked",true);
                    find("studioExportBundle")->setProperty("checked",true);
                }
                capture(fbx?"export-fbx.png":"export-glb-obj.png");
                QSet<QString> previous;
                for(const auto &job:controller.jobs())previous.insert(job.toMap()["job_id"].toString());
                click("studioExportSubmit");
                QVariantMap completed;
                bool cancellationSent=false;
                bool pendingCancellationShown=false;
                wait([&]{
                    for(const auto &value:controller.jobs()){
                        const auto job=value.toMap();
                        if(job["type"]!="export_asset"||job["parent_job_id"].toString().size()||previous.contains(job["job_id"].toString()))continue;
                        if(cancelExport){
                            if(!cancellationSent&&(job["state"]=="queued"||job["state"]=="running")){
                                click("studioCancelTask");
                                cancellationSent=true;
                                pendingCancellationShown=controller.cancellingJob()==job["job_id"].toString()
                                    && find("studioCancelTask")->property("text").toString().contains("Cancelling");
                                capture("cancelling.png");
                            }
                            check(job["state"]!="failed"&&job["state"]!="succeeded"&&job["state"]!="interrupted",
                                "Cancellation did not reach the owned job: "+job["state"].toString()+" "+job["error"].toString());
                            if(job["state"]=="cancelled")completed=job;
                            continue;
                        }
                        if(job["state"]=="running"&&!QFileInfo::exists(output+"/export-processing.png"))capture("export-processing.png");
                        check(job["state"]!="failed"&&job["state"]!="cancelled"&&job["state"]!="interrupted","Export failed: "+job["error"].toString());
                        if(job["state"]=="succeeded")completed=job;
                    }
                    return !completed.isEmpty();
                },"Export did not complete",180000);
                check(controller.selectedArtifactId()==source,"Export changed the selected source");
                if(cancelExport){
                    check(cancellationSent&&pendingCancellationShown&&completed["artifact_id"].toString().isEmpty(),
                        "The cancellation state or unpublished result was incorrect");
                    writeJson(output+"/result.json",{{"state","passed"},{"job_id",completed["job_id"].toString()},
                        {"terminal_state","cancelled"},{"pending_cancellation_shown",true},{"selected_source_unchanged",true}});
                    return 0;
                }
                const auto resultId=completed["result"].toMap()["artifact_id"].toString();
                check(!resultId.isEmpty(),"Successful export did not return an artifact");
                controller.openArtifact(resultId);
                wait([&]{return controller.selectedArtifactId()==resultId&&!viewer.loading()&&!viewer.parts().isEmpty();},"Verified export could not be reopened");
                const auto returned=controller.selectedArtifact();
                const auto manifest=returned.value("manifest").toMap();
                const auto files=manifest.value("files").toMap();
                auto has=[&](const QString &extension){
                    for(const auto &path:files.keys())if(path.endsWith(extension,Qt::CaseInsensitive))return true;
                    return false;
                };
                check(fbx?has(".fbx"):(has(".glb")&&has(".obj")),"Verified output was missing a requested file format");
                results.append(QJsonObject{{"job_id",completed["job_id"].toString()},{"artifact_id",resultId},
                    {"source_artifact_id",source},{"source_manifest_sha256",selected.value("manifest_sha256").toString()},
                    {"kind",manifest.value("kind").toString()},{"format",fbx?"fbx":"glb+obj"},{"rendered",true},
                    {"quality_status",manifest.value("quality_status").toString()},{"job_result",QJsonObject::fromVariantMap(completed["result"].toMap())}});
            }
            capture("published-fbx.png");
            writeJson(output+"/result.json",{{"state","passed"},{"project",project},{"exports",results}});
            return 0;
        }
        if(request["studio_view_only"].toBool()) {
            const auto artifact=request["artifact"].toString();
            wait([&]{return controller.selectedArtifactId()==artifact && photos.photosReady() && !viewer.parts().isEmpty();},"Existing result could not load");
            auto result=asMap(window.property("resultInfo"));
            check(!result.value("title").toString().isEmpty() && !result.value("metrics").toString().isEmpty(),"Selected result metadata missing");
            check(!find("studioActivity")->property("expanded").toBool(),"Activity drawer opened on startup");
            capture("workspace.png");
            open("studioNewProject");
            check(!find("studioWorkspace")->property("visible").toBool(),"The previous model remained visible behind New project");
            close("studioNewProject");
            check(controller.selectedArtifactId()==artifact,"Closing New project lost the selected result");
            auto *build=find("guidedScan");
            auto *preset=find("guidedMeshProfile");
            const auto index=preset->property("currentIndex").toInt();
            preset->setProperty("currentIndex",(index+1)%3);
            wait([&]{return build->property("reconstructedSettingsChanged").toBool();},"Changing preset did not mark selected result as previous");
            check(controller.selectedArtifactId()==artifact&&!viewer.parts().isEmpty(),"Changing preset replaced the selected result");
            preset->setProperty("currentIndex",index);
            auto *grid=find("studioPhotoGrid");
            auto *sources=find("studioSources");
            check(grid->property("count").toInt()>0,"Photo grid has no registered input rows");
            auto first=photos.photos().first().toMap();
            const auto assigned=asMap(window.property("assignments")).value("slots").toList();
            if(!assigned.isEmpty()){
                const auto front=assigned.first().toMap().value("photo").toMap();
                if(!front.value("image_id").toString().isEmpty())first=front;
            }
            sources->setProperty("photoId",first.value("image_id"));
            check(QMetaObject::invokeMethod(find("studioViewer"),"showPhoto"),"Photo mode unavailable");
            wait([&]{return find("studioViewer")->property("photoReady").toBool();},"Selected photo did not render");
            capture("source-photos.png");
            const auto size=first["width"].toInt()*qint64(first["height"].toInt());
            if(size>0&&size<=16000000){
                check(QMetaObject::invokeMethod(find("studioPhotoZoom"),"activated",Q_ARG(int,1))
                    &&find("studioViewer")->property("actualPhotoSize").toBool(),"Photo 100% control did not select actual size");
                wait([&]{return find("studioViewer")->property("photoReady").toBool();},"The 100% photo preview did not render");
                capture("photo-100.png");
                click("studioPhotoFit");
                check(!find("studioViewer")->property("actualPhotoSize").toBool(),"Photo Fit did not restore framing");
            }
            check(QMetaObject::invokeMethod(find("studioViewer"),"showModel"),"Model mode unavailable");
            auto *wire=find("studioWireframe");
            check(wire->property("visible").toBool(),"Wide viewport hides Wireframe");
            wire->setProperty("checked",true);
            check(QMetaObject::invokeMethod(wire,"toggled")&&find("runtimeDebugSettings")->property("wireframeEnabled").toBool(),
                "Visible Wireframe control did not update the existing renderer");
            wire->setProperty("checked",false);
            QMetaObject::invokeMethod(wire,"toggled");
            find("studioInspectorTabs")->setProperty("currentIndex",2);
            capture("prepare.png");
            for(const auto &tool:QList<QPair<int,const char*>>{{2,"analyzeMeshButton"},{3,"optimizeMeshButton"},{4,"remeshQuadButton"},
                    {5,"unwrapUvButton"},{6,"bakeTexturesButton"},{9,"lodBuild"},{10,"processingQuality"}}) {
                window.setProperty("preparationSection",tool.first);
                QCoreApplication::processEvents();
                if(tool.first!=10)check(find("studioPrepareAction")->property("visible").toBool(),"Preparation action missing from footer");
                find(tool.second);
            }
            window.setProperty("preparationSection",-1);
            find("studioInspectorTabs")->setProperty("currentIndex",0);
            open("studioExport");
            capture("export.png");
            find("studioExportFormats")->setProperty("currentIndex",2);
            capture("export-fbx.png");
            close("studioExport");
            open("studioSettings");
            capture("settings.png");
            close("studioSettings");
            find("studioActivity")->setProperty("expanded",true);
            find("workspaceTabs")->setProperty("currentIndex",1);
            capture("results.png");
            find("studioActivity")->setProperty("expanded",false);
            find("studioInspectorTabs")->setProperty("currentIndex",0);
            window.resize(840,500);
            QCoreApplication::processEvents();
            check(!sources->property("visible").toBool(),"Narrow window did not collapse source photos");
            check(find("guidedBuild")->property("visible").toBool(),"Narrow window hid the build action");
            capture("compact.png");
            writeJson(output+"/result.json",{{"state","passed"},{"artifact_id",artifact},
                {"selected_result_unchanged",controller.selectedArtifactId()==artifact},{"device_pixel_ratio",window.effectiveDevicePixelRatio()},
                {"logical_compact_width",window.width()},{"logical_compact_height",window.height()},
                {"photos",photos.photos().size()},{"build_submitted",false},{"export_submitted",false},
                {"viewer_statistics",viewer.statistics()}});
            return 0;
        }
        const bool scan=request["scan_build"].toBool() || !request["scan_artifact"].toString().isEmpty();
        const bool submit=request[scan?"scan_build":"reference_build"].toBool();
        QString artifact=request[scan?"scan_artifact":"reference_artifact"].toString(),master,jobId;
        if(!artifact.isEmpty() || submit) {
            wait([&]{return !existing.isEmpty() && QFileInfo(controller.projectPath())==QFileInfo(existing) && photos.photosReady() && !controller.jobs().isEmpty();},"Build project unavailable");
            auto *mode=find("guidedMethod");
            auto *build=find("guidedBuild");
            auto *preset=find("guidedMeshProfile");
            auto *custom=find("guidedCustomizeMesh");
            auto *triangles=find("guidedTriangleLimit");
            auto *texture=find("guidedTextureSize");
            auto *panel=find("guidedScan");
            if(scan) {
                if(mode->property("visible").toBool())mode->setProperty("currentIndex",1);
                check(!panel->property("useReferences").toBool() && controller.scanMeshProfilesAvailable() &&
                      build->property("enabled").toBool(),"Ordinary photograph profiles unavailable");
            }else {
                wait([&]{return mode->property("visible").toBool();},"Build settings unavailable while a project task is active");
                check(mode->property("currentIndex").toInt()==0 &&
                    panel->property("useReferences").toBool(),"Named-view detection failed");
                mode->setProperty("currentIndex",1);
                QCoreApplication::processEvents();
                check(!panel->property("useReferences").toBool() && panel->property("profileVisible").toBool()==controller.scanMeshProfilesAvailable(),"Photograph profile availability incorrect");
                mode->setProperty("currentIndex",0);
            }
            wait([&]{return build->property("enabled").toBool();},"Build action did not become ready");
            check(find("studioQualityPresets")->property("visible").toBool() && preset->property("currentValue")=="balanced","Balanced should be the initial mesh profile");
            const QStringList profiles{"balanced","game","quality"};
            const auto selectedProfile=request["mesh_profile"].toString("balanced");
            for(int index=0;index<profiles.size();++index) {
                preset->setProperty("currentIndex",index);
                check(preset->property("currentValue")==profiles[index],"Mesh profile control selected the wrong value");
            }
            check(profiles.contains(selectedProfile),"Unknown requested acceptance mesh profile");
            preset->setProperty("currentIndex",profiles.indexOf(selectedProfile));
            custom->setProperty("checked",true);
            triangles->setProperty("text","123");
            check(!build->property("enabled").toBool(),"Invalid triangle limit allowed a build");
            triangles->setProperty("text",request.contains("triangle_limit")?QString::number(request["triangle_limit"].toInt()):QString());
            const QStringList sizes{"Automatic","1024","2048","4096"};
            texture->setProperty("currentIndex",request.contains("texture_size")?sizes.indexOf(QString::number(request["texture_size"].toInt())):0);
            custom->setProperty("checked",request.contains("triangle_limit") || request.contains("texture_size"));
            const auto calibration=request["reference_calibration"].toObject();
            if(!calibration.isEmpty()) {
                check(!scan && controller.referenceCalibrationAvailable(),"Calibration option unavailable");
                find("guidedReferenceCalibration")->setProperty("checked",true);
                check(!build->property("enabled").toBool(),"Empty calibration measurements allowed a build");
                const QList<QPair<const char *,QString>> measurements{
                    {"guidedReferenceWidth","width_mm"},{"guidedReferenceDepth","depth_mm"},
                    {"guidedReferenceHeight","height_mm"},{"guidedReferenceFrameWidth","frame_width_mm"}};
                for(const auto &measurement:measurements)
                    find(measurement.first)->setProperty("text",QString::number(calibration[measurement.second].toDouble(),'g',15));
                check(build->property("enabled").toBool(),"Valid calibration did not enable the build");
            }
            if(submit) {
                QSet<QString> previous;
                for(const auto &j:controller.jobs())previous.insert(j.toMap()["job_id"].toString());
                click("guidedBuild");
                wait([&]{
                    for(const auto &record:controller.jobs()) {
                        const auto job=record.toMap();
                        if(job["type"]!=(scan?"build_scan_model":"build_reference_model") || !job["parent_job_id"].toString().isEmpty() || previous.contains(job["job_id"].toString()))continue;
                        const auto options=job["params"].toMap();
                        check(options.value("mesh_profile")==selectedProfile,"Worker received a different desktop mesh profile");
                        for(const QString field:{"triangle_limit","texture_size"})
                            check(options.contains(field)==request.contains(field) && (!request.contains(field) || options.value(field).toInt()==request[field].toInt()),
                                "Desktop override differs from queued job: "+field);
                        if(!calibration.isEmpty())
                            check(QJsonObject::fromVariantMap(options["reference_calibration"].toMap())==calibration,
                                "Worker received different calibration measurements");
                        check(job["state"]!="failed" && job["state"]!="cancelled" && job["state"]!="interrupted",
                            "Model build failed: "+job["error"].toString());
                        if(job["state"]=="succeeded") {
                            const auto result=job["result"].toMap();
                            jobId=job["job_id"].toString();
                            artifact=job.value("artifact_id",result["artifact_id"]).toString();
                            master=result["master_artifact_id"].toString();
                        }
                    }
                    return !artifact.isEmpty() && panel->property("finishedArtifactId")==artifact;
                },"Model job did not publish",scan?3600000:1200000);
                if(scan)check(!master.isEmpty() && master!=artifact,"Finished scan must expose separate master and exported asset identities");
            }
            wait([&]{return panel->property("finishedArtifactId")==artifact &&
                (controller.selectedArtifactId()==artifact || find("guidedOpenMaster")->property("visible").toBool());},"Finished action does not identify the requested parent output");
            if(controller.selectedArtifactId()!=artifact)click("guidedOpenMaster");
            wait([&]{return controller.selectedArtifactId()==artifact && !viewer.loading() && !viewer.parts().isEmpty();},"Could not open the published model");
            if(scan) {
                const auto selected=controller.selectedArtifact();
                check(selected["manifest"].toMap()["kind"]=="asset_export" && QFileInfo::exists(selected["directory"].toString()+"/asset.glb"),"Viewer did not load the final exported asset");
            }
            QElapsedTimer frames;frames.start();
            while(frames.elapsed()<900){QCoreApplication::processEvents();QThread::msleep(10);}
            find("studioInspectorTabs")->setProperty("currentIndex",2);
            check(find("guidedOpenFiles")->property("visible").toBool(),"Model folder action is missing");
            find("studioInspectorTabs")->setProperty("currentIndex",0);
            int elapsedLabels=0;
            if(scan) {
                find("studioActivity")->setProperty("expanded",true);
                find("workspaceTabs")->setProperty("currentIndex",0);
                wait([&]{
                    elapsedLabels=0;
                    QHash<QString,qint64> durations;
                    for(const auto &record:controller.jobs()) {
                        const auto job=record.toMap();
                        if(job["state"]!="succeeded" || job["type"]=="import")continue;
                        const auto ms=job["progress"].toMap().value("elapsed_ms");
                        if(ms.isValid())durations.insert("jobDetail-"+job["job_id"].toString(),ms.toLongLong());
                    }
                    QList<QQuickItem*> items{qobject_cast<QQuickItem*>(find("jobQueue"))};
                    while(!items.isEmpty()) {
                        auto *item=items.takeLast();
                        const auto it=durations.constFind(item->objectName());
                        if(it!=durations.constEnd()) {
                            const auto actual=item->property("text").toString();
                            check(actual==QString::number(it.value()/1000)+" s elapsed","Incorrect Jobs duration on completed model stage: "+actual);
                            ++elapsedLabels;
                        }
                        items.append(item->childItems());
                    }
                    return elapsedLabels>0;
                },"Queue has no elapsed labels for completed model stages");
            }
            capture(scan?"scan-desktop.png":"reference-desktop.png");
            const auto statistics=viewer.statistics();
            const auto switchTo=request["switch_project"].toString();
            if(!switchTo.isEmpty()) {
                const auto original=controller.projectId();
                controller.openProject(switchTo);
                wait([&]{return controller.projectId()!=original && QFileInfo(controller.projectPath())==QFileInfo(switchTo) && photos.photosReady();},"Could not switch test project");
                check(controller.selectedArtifactId().isEmpty() && viewer.parts().isEmpty() &&
                    panel->property("finishedArtifactId")!=artifact && !find("guidedOpenFiles")->property("visible").toBool(),"Previous project's export remained available");
                controller.openProject(existing);
                wait([&]{return controller.projectId()==original && panel->property("finishedArtifactId")==artifact &&
                    find("guidedOpenMaster")->property("visible").toBool();},"Published parent output unavailable on returning to the project");
                click("guidedOpenMaster");
                wait([&]{return controller.selectedArtifactId()==artifact && !viewer.loading() && !viewer.parts().isEmpty();},"Could not reopen after project switch");
            }
            writeJson(output+"/result.json",{{"artifact_id",artifact},{"master_artifact_id",master},{"job_id",jobId},{"photos",photos.photos().size()},
                {"selector_checks","passed"},{"selected_mesh_profile",selectedProfile},{"submitted_via_desktop",submit},
                {scan?"guided_scan_ready":"guided_reference_ready",true},{"reopened_in_viewer",true},
                {"project_switch_checked",!switchTo.isEmpty()},{"elapsed_labels_checked",elapsedLabels},{"statistics",statistics}});
            return 0;
        }
        capture("welcome.png");
        open("studioSettings");
        wait([&]{return find("studioSettings")->property("visible").toBool();},"Settings did not open");
        capture("settings.png");
        close("studioSettings");
        if(existing.isEmpty()){
            open("studioNewProject");
            find("guidedProjectName")->setProperty("text",name);
            click("guidedCreate");
        }else controller.openProject(existing);
        wait([&]{return QFileInfo(controller.projectPath()).fileName()==name && photos.photosReady();},"Project creation failed");
        if(photos.photos().isEmpty())check(!find("guidedBuild")->property("enabled").toBool(),"Empty project allowed reconstruction");
        capture("empty-project.png");
        const auto before=controller.jobs();
        QSet<QString> previous;
        for(const auto &job:before)previous.insert(job.toMap()["job_id"].toString());
        auto *picker=find("guidedFolderPicker");
        // Qt 6.8 FolderDialog creates its platform helper on first open.
        QMetaObject::invokeMethod(find("guidedAddFolder"),"triggered");
        wait([&]{return picker->property("visible").toBool();},"Folder chooser did not open");
        const auto selected=QUrl::fromLocalFile(input.absoluteFilePath());
        picker->setProperty("selectedFolder",selected);
        check(picker->property("selectedFolder").toUrl()==selected,"Test folder was not selected");
        check(QMetaObject::invokeMethod(picker,"accept"),"Folder dialog could not accept selection");
        if(window.property("busy").toBool())capture("processing-import.png");
        wait([&]{
            bool imported=false;
            for(const auto &value:controller.jobs()){const auto job=value.toMap();
                if(job["type"]=="import" && job["state"]=="succeeded" && !previous.contains(job["job_id"].toString()))imported=true;
            }
            return imported && photos.photosReady() && photos.photos().size()==request["expected_photos"].toInt() &&
                         find("guidedBuild")->property("enabled").toBool();},"Photo import failed");
        const auto profile=find("guidedScan")->property("profileKey").toString();
        check(controller.recommendedProfiles().contains(profile),"Guided reconstruction selected a legacy profile");
        controller.planReconstruction(profile,"custom",{},{});wait([&]{return !controller.pipelinePlan().isEmpty();},"Reconstruction planning failed");
        auto *sourcePanel=find("studioSources");
        auto firstPhoto=photos.photos().first().toMap();
        const auto assignedSlots=asMap(window.property("assignments")).value("slots").toList();
        if(!assignedSlots.isEmpty()){
            const auto firstAssigned=assignedSlots.first().toMap().value("photo").toMap();
            if(!firstAssigned.value("image_id").toString().isEmpty())firstPhoto=firstAssigned;
        }
        sourcePanel->setProperty("photoId",firstPhoto.value("image_id"));
        QMetaObject::invokeMethod(find("studioViewer"),"showPhoto");
        wait([&]{return find("studioViewer")->property("photoReady").toBool();},"Imported photo could not be previewed");
        capture("photos-ready.png");
        const auto assignments=asMap(window.property("assignments"));
        check(assignments.value("assigned").toInt()<=8 && assignments.value("slots").toList().size()>=8,"Reference slot summary was invalid");
        if(request.contains("expected_reference_views"))
            check(assignments.value("assigned").toInt()==request["expected_reference_views"].toInt(),"Incorrect reference view assignment");
        bool fileImported=false;
        if(request.contains("extra_photo")){
            const auto count=photos.photos().size();
            auto *filePicker=find("guidedFilesPicker");
            const auto selectedFile=QUrl::fromLocalFile(request["extra_photo"].toString());
            check(filePicker->setProperty("selectedFile",selectedFile),"Could not set initial test file");
            check(QMetaObject::invokeMethod(find("guidedAddFiles"),"triggered"),"File selection action missing");
            wait([&]{return filePicker->property("visible").toBool();},"File chooser did not open");
            check(filePicker->property("selectedFile").toUrl()==selectedFile&&QMetaObject::invokeMethod(filePicker,"accept"),"Could not select an individual photo");
            wait([&]{return photos.photosReady()&&photos.photos().size()==count+1;},"Individual file import failed");
            auto *method=find("guidedMethod");
            method->setProperty("currentIndex",0);
            check(!find("guidedBuild")->property("enabled").toBool()&&!asMap(window.property("assignments")).value("error").toString().isEmpty(),
                "Conflicting reference input did not block reference builds");
            method->setProperty("currentIndex",1);
            check(find("guidedBuild")->property("enabled").toBool(),"Overlapping-photo method was incorrectly blocked by reference names");
            fileImported=true;
            capture("photo-set-ready.png");
        }
        open("studioOpenProject");
        find("projectPathInput")->setProperty("text",controller.projectPath());
        click("openProjectButton");
        wait([&]{return QFileInfo(controller.projectPath()).fileName()==name && photos.photosReady();},"Project could not be reopened");
        writeJson(output+"/result.json",{{"project",controller.projectPath()},{"photos",photos.photos().size()},
            {"folder_import_passed",true},{"file_import_passed",fileImported},{"project_reopened",true},
            {"recommended_profile",profile},{"plan",QJsonDocument::fromJson(controller.pipelinePlan().toUtf8()).object()},
            {"settings_group_switching","passed"},{"started_reconstruction",false}});
        return 0;
    }catch(const std::exception &e){qCritical().noquote()<<e.what();return 14;}
}
