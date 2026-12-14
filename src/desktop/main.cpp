#include "controller.h"
#include "viewer.h"
#include "logging.h"
#include "acceptance.h"
#include "reload_diagnostics.h"
#include "lod_view.h"
#include "lod_acceptance.h"
#include "photo_workspace.h"
#include "photo_acceptance.h"
#include "studio_localization.h"
#include "studio_updates.h"
#include "studio_setup.h"
#include "portable_cpu.h"
#include "../../tests/guided_workspace_check.h"
#include <QFile>
#include <QGuiApplication>
#include <QIcon>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQuickWindow>
#include <QSGRendererInterface>
#include <QStandardPaths>
#include <algorithm>
#include <memory>

#ifdef Q_OS_WIN
#include <qt_windows.h>
#include <dwmapi.h>

static void applyStudioTitleBar(QQuickWindow &window)
{
    HIGHCONTRASTW highContrast{};
    highContrast.cbSize = sizeof(highContrast);
    if (SystemParametersInfoW(SPI_GETHIGHCONTRAST, highContrast.cbSize, &highContrast, 0)
        && (highContrast.dwFlags & HCF_HIGHCONTRASTON)) return;

    const auto handle = reinterpret_cast<HWND>(window.winId());
    const auto color = window.color();
    const COLORREF caption = RGB(color.red(), color.green(), color.blue());
    const COLORREF text = RGB(236, 238, 241);
    const BOOL dark = TRUE;
    DwmSetWindowAttribute(handle, DWMWA_USE_IMMERSIVE_DARK_MODE, &dark, sizeof(dark));
    DwmSetWindowAttribute(handle, DWMWA_CAPTION_COLOR, &caption, sizeof(caption));
    DwmSetWindowAttribute(handle, DWMWA_TEXT_COLOR, &text, sizeof(text));
}
#endif

#if OBLIQFORGE_PORTABLE_RELEASE
namespace {
void preparePortableWorkspace(const QString &runtime)
{
    const QDir data = QFileInfo(runtime).absoluteDir();
    const auto projects = data.absoluteFilePath("projects");
    const auto intake = data.absoluteFilePath("fixtures-runtime");
    const auto staging = data.absoluteFilePath("staging");
    const auto configPath = QDir(runtime).absoluteFilePath("config.json");
    const auto appDir = QCoreApplication::applicationDirPath();
    if (QFileInfo::exists(configPath) && !QFileInfo::exists(appDir + "/native-cpu")) return;
    check(QDir().mkpath(runtime), "Cannot create the portable runtime directory");
    QLockFile lock(QDir(runtime).absoluteFilePath("initialize.lock"));
    check(lock.tryLock(3000), "Cannot lock portable workspace initialization");
    for (const auto &directory : {projects, intake, staging})
        check(QDir().mkpath(directory), "Cannot create workspace directory: " + directory);
    const bool existing = QFileInfo::exists(configPath);
    QJsonObject config = existing ? readJson(configPath) : QJsonObject{{"schema_version", 1}, {"runtime_dir", runtime}, {"staging_root", staging},
        {"read_roots", QJsonArray{intake}}, {"write_roots", QJsonArray{projects}},
        {"minimum_free_bytes", 2147483648LL}, {"profiles", QJsonObject{}}};
    const auto previous = config;
    configurePortableCpu(config, runtime, appDir);
    if (existing && previous == config) return;
    QSaveFile file(configPath);
    const auto bytes = QJsonDocument(config).toJson();
    check(file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size() && file.commit(),
        "Cannot write portable workspace settings: " + file.errorString());
}
}
#endif

int main(int argc,char **argv){
    useDesktopUtf8Diagnostics();
    qputenv("QT_FORCE_STDERR_LOGGING","1");
    if(qEnvironmentVariableIsEmpty("QT_QUICK_CONTROLS_STYLE"))qputenv("QT_QUICK_CONTROLS_STYLE","Basic");
    // Keep optional Qt runtime caches out of the user's global cache directories.
    qputenv("QML_DISABLE_DISK_CACHE","1");
    qputenv("QT_DISABLE_SHADER_DISK_CACHE","1");
    qputenv("QSG_RHI_DISABLE_DISK_CACHE","1");
    QGuiApplication app(argc,argv);app.setApplicationName("ObliqForge");app.setApplicationVersion(OBLIQFORGE_VERSION);
    app.setWindowIcon(QIcon(":/qt/qml/ObliqForge/brand/obliqforge_mark.png"));
    QCommandLineParser parser;parser.setApplicationDescription("ObliqForge desktop. Open without arguments to start the local workspace.");parser.addHelpOption();parser.addVersionOption();
    parser.addOption({"release-smoke-test", "Initialize a new explicit runtime and load Studio without a window"});
    parser.addOptions({{{"r","runtime"},"Local worker runtime directory","directory"},{{"p","project"},"Open this project directory","directory"},{{"a","artifact"},"Open this registered artifact after the project","uuid"},{"screenshot","Save a real rendered window after the model loads","file"},{"capture-sequence","Save textured, orbited and solid window captures and a report","new-directory"},{"capture-timeout","Capture deadline in seconds (1..600)","seconds","120"},{"quit-after-screenshot","Exit after saving screenshots"},{"acceptance-output","Run programmed production-QML acceptance without OS windows/input","new-directory"},{"acceptance-switch-project","Existing project to open during async master loading","directory"},{"acceptance-variant","Verified baked/export artifact to select and test final maps after master checks","uuid"},{"acceptance-material-smoke","Early fixture material smoke; skips project/load-race qualification"},{"acceptance-compare","Old exported variant for comparison at identical camera and material settings","uuid"},{"acceptance-remesh-source","Prepared analytic source in acceptance-switch-project for actual Stage 3A UI remesh","uuid"},{"acceptance-remesh-faces","Previously unused analytic remesh face target","count","384"},{"acceptance-remesh-seed","Declared analytic remesh seed","seed","17"}});parser.addOptions({{"reload-diagnostics-output","Bounded production renderer reload diagnostics without OS windows/input","new-directory"},{"reload-cycles","Controlled reload count (1..3)","count","3"},{"integrity-ui-output","Production integrity UI regression on isolated test copies","new-directory"},{"integrity-ui-corrupt","One to three declared corrupt test artifact IDs, comma separated","uuids"}});parser.addOption({"lods","Open a portable extracted lods.json without project or worker","file"});parser.addOptions({{"lod-acceptance-output","Run hidden programmed LOD acceptance","new-directory"},{"lod-acceptance-source","Submit real small LOD550/256 GPU16 request through production QML","uuid"},{"lod-acceptance-switch-project","Existing other project for resource-release regression","directory"},{"lod-acceptance-3b1","Require the complete four-level Buddha3B.1 identities and serialized clearance evidence"}});parser.addOption({"photo-mask-acceptance-output","Run hidden production photo-mask editor/publication acceptance","new-directory"});parser.addOption({"acceptance-fbx-profile","Run actual export-only production controls on a reserved existing source","profile"});parser.addOption({"acceptance-fbx-cache-reuse","Allow explicitly reported existing FBX cache reuse in production-control regression"});parser.addOption({"start-worker","Start or reuse the local worker for this workspace"});parser.addOption({"guided-acceptance","Check guided workspace with an explicit local test request","file"});parser.process(app);
    const bool defaultLaunch=app.arguments().size()==1;
    const bool releaseSmoke=parser.isSet("release-smoke-test");
    if(!defaultLaunch && !parser.isSet("start-worker") && !parser.isSet("runtime") && !parser.isSet("lods")){qCritical("--runtime or a portable --lods manifest is required");return 2;}
    if(parser.isSet("start-worker") && parser.isSet("lods")){qCritical("A portable LOD viewer does not need a worker");return 2;}
#if OBLIQFORGE_PORTABLE_RELEASE
    const auto defaultRuntime = QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation) + "/runtime";
#else
    const auto defaultRuntime = QDir::cleanPath(QCoreApplication::applicationDirPath()+"/../../.local/runtime-3D");
#endif
    const QString runtimePath=parser.isSet("runtime") ? QFileInfo(parser.value("runtime")).absoluteFilePath() : defaultRuntime;
    if (releaseSmoke && (!parser.isSet("runtime") || parser.isSet("start-worker") || parser.isSet("lods")
        || QFileInfo::exists(runtimePath))) {
        qCritical("Release smoke test requires a new --runtime directory and runs without starting a worker.");
        return 2;
    }
#if OBLIQFORGE_PORTABLE_RELEASE
    if (releaseSmoke || defaultLaunch || (parser.isSet("start-worker") && QFileInfo(runtimePath) == QFileInfo(defaultRuntime))) {
        try { preparePortableWorkspace(runtimePath); }
        catch (const std::exception &error) {
            qWarning().noquote() << error.what();
            if (releaseSmoke) return 3;
        }
    }
#else
    if (releaseSmoke) {
        qCritical("Release smoke test requires a portable build.");
        return 2;
    }
#endif
    if(parser.isSet("screenshot")&&parser.isSet("capture-sequence")){qCritical("Select one capture mode");return 2;}
    const bool acceptanceMode=parser.isSet("acceptance-output");
    const bool reloadMode=parser.isSet("reload-diagnostics-output");
    const bool integrityMode=parser.isSet("integrity-ui-output");
    const bool lodMode=parser.isSet("lod-acceptance-output");
    const bool photoMode=parser.isSet("photo-mask-acceptance-output");
    if(photoMode&&(!parser.isSet("project")||parser.isSet("artifact")||parser.isSet("lods")||acceptanceMode||reloadMode||integrityMode||lodMode||parser.isSet("screenshot")||parser.isSet("capture-sequence"))){qCritical("Photo acceptance requires only a declared fixture project and runtime");return 2;}
    if(parser.isSet("lod-acceptance-3b1")&&(!lodMode||parser.isSet("lod-acceptance-source"))){qCritical("Buddha3B.1 viewer acceptance cannot submit fixture processing");return 2;}
    if(lodMode&&(acceptanceMode||reloadMode||integrityMode||parser.isSet("screenshot")||parser.isSet("capture-sequence"))){qCritical("LOD acceptance cannot be combined with another capture mode");return 2;}
    const auto corruptArtifacts=parser.value("integrity-ui-corrupt").split(',',Qt::SkipEmptyParts);
    if(integrityMode&&(!parser.isSet("project")||!parser.isSet("artifact")||acceptanceMode||reloadMode||parser.isSet("screenshot")||parser.isSet("capture-sequence")||corruptArtifacts.isEmpty()||corruptArtifacts.size()>3)){qCritical("Integrity UI acceptance requires a good artifact and1..3 isolated corrupt copies");return 2;}
    bool reloadCyclesOk=false;const int reloadCycles=parser.value("reload-cycles").toInt(&reloadCyclesOk);
    if(reloadMode&&(!parser.isSet("project")||!parser.isSet("artifact")||acceptanceMode||parser.isSet("screenshot")||parser.isSet("capture-sequence")||!reloadCyclesOk||reloadCycles<1||reloadCycles>3)){qCritical("Reload diagnostics require project/artifact and1..3 cycles, without other capture modes");return 2;}
    const bool materialSmoke=parser.isSet("acceptance-material-smoke");
    if(parser.isSet("acceptance-fbx-cache-reuse")&&!parser.isSet("acceptance-fbx-profile")){qCritical("FBX cache regression requires explicit FBX acceptance mode");return 2;}
    if(materialSmoke&&!acceptanceMode){qCritical("Material smoke requires acceptance-output");return 2;}
    if(parser.isSet("acceptance-fbx-profile")&&(!acceptanceMode||!materialSmoke||parser.isSet("acceptance-variant")||parser.isSet("acceptance-compare")||parser.value("acceptance-fbx-profile")!="fbx-static-interchange-v1")){qCritical("FBX acceptance requires material-smoke mode, no variant/comparison and the declared static profile");return 2;}
    if(acceptanceMode&&(!parser.isSet("project")||!parser.isSet("artifact")||(!materialSmoke&&!parser.isSet("acceptance-switch-project"))||parser.isSet("screenshot")||parser.isSet("capture-sequence"))){qCritical("Acceptance requires project, artifact and switch project; use no other capture mode");return 2;}
    if(acceptanceMode&&!materialSmoke&&QDir::cleanPath(parser.value("project")).compare(QDir::cleanPath(parser.value("acceptance-switch-project")),Qt::CaseInsensitive)==0){qCritical("Acceptance requires two different projects");return 2;}
    if(parser.isSet("acceptance-compare")&&(!acceptanceMode||!parser.isSet("acceptance-variant"))){qCritical("Comparison acceptance requires acceptance-output and acceptance-variant");return 2;}
    bool remeshFacesOk=false,remeshSeedOk=false;const int remeshFaces=parser.value("acceptance-remesh-faces").toInt(&remeshFacesOk),remeshSeed=parser.value("acceptance-remesh-seed").toInt(&remeshSeedOk);
    if(parser.isSet("acceptance-remesh-source")&&(!acceptanceMode||materialSmoke||!parser.isSet("acceptance-compare")||!remeshFacesOk||remeshFaces<16||remeshFaces>1000000||!remeshSeedOk||remeshSeed<0)){qCritical("Remesh acceptance requires full comparison mode and bounded parameters");return 2;}
#ifdef Q_OS_WIN
    if(acceptanceMode||reloadMode||integrityMode||lodMode||photoMode)QQuickWindow::setGraphicsApi(QSGRendererInterface::Direct3D11);
    const auto releasePlatform = QStringLiteral("windows-x64");
#else
    if (acceptanceMode || reloadMode || integrityMode || lodMode || photoMode) {
        qCritical("These acceptance modes require Direct3D 11 on Windows.");
        return 2;
    }
    QQuickWindow::setGraphicsApi(QSGRendererInterface::OpenGL);
    const auto releasePlatform = QStringLiteral("linux-x64");
#endif
    bool timeoutOk=false;const int captureTimeout=parser.value("capture-timeout").toInt(&timeoutOk);
    if(!timeoutOk||captureTimeout<1||captureTimeout>600){qCritical("Invalid capture timeout");return 2;}
    bool captureDone=false;
    if(parser.isSet("screenshot")||parser.isSet("capture-sequence"))QTimer::singleShot(captureTimeout*1000,&app,[&]{if(!captureDone){qCritical("Capture deadline exceeded");app.exit(5);}});
    Controller controller(parser.isSet("lods")?QString():runtimePath,parser.value("project"),parser.value("artifact"));Viewer viewer;LodView lodView(viewer);PhotoWorkspace photoWorkspace(controller);
    if(defaultLaunch || parser.isSet("start-worker"))controller.enableWorkerStartup();
    bool languageCheck=false, guideCheck=false;
    QString setupWorkspace=runtimePath;
    if(parser.isSet("guided-acceptance")){
        QFile request(parser.value("guided-acceptance"));
        if(request.open(QIODevice::ReadOnly)) {
            const auto options=QJsonDocument::fromJson(request.readAll()).object();
            languageCheck=options.value("studio_language_check").toBool();
            guideCheck=options.contains("studio_setup_check");
            if(guideCheck && !options.value("guide_preferences").toString().isEmpty())
                setupWorkspace=options.value("guide_preferences").toString();
        }
    }
    const bool testMode=acceptanceMode||reloadMode||integrityMode||lodMode||photoMode||parser.isSet("guided-acceptance")||releaseSmoke;
    if(testMode)controller.setPersistState(false);
    QElapsedTimer heartbeatClock;heartbeatClock.start();QTimer heartbeat;heartbeat.setInterval(40);
    qint64 heartbeatPrevious=0,loadingTicks=0,loadingMaximumGap=0;bool wasLoading=false;
    QObject::connect(&heartbeat,&QTimer::timeout,&app,[&]{const auto now=heartbeatClock.elapsed();
        if(viewer.loading()||wasLoading)loadingMaximumGap=std::max(loadingMaximumGap,now-heartbeatPrevious);
        if(viewer.loading())++loadingTicks;wasLoading=viewer.loading();heartbeatPrevious=now;
    });heartbeat.start();
    QObject::connect(&controller,&Controller::artifactReady,&viewer,[&](const QJsonObject &artifact){const auto kind=artifact["manifest"].toObject()["kind"].toString();if(kind=="lod_set"||kind=="fbx_lod_set")lodView.openRegistered(artifact);else{lodView.clear();viewer.load(artifact);}});
    QObject::connect(&controller,&Controller::artifactSelectionChanged,&viewer,&Viewer::clear);
    QObject::connect(&controller,&Controller::projectChanged,&viewer,&Viewer::resetProject);
    QObject::connect(&controller,&Controller::artifactSelectionChanged,&lodView,&LodView::clear);
    QObject::connect(&controller,&Controller::projectChanged,&lodView,&LodView::clear);
    if(parser.isSet("guided-acceptance"))QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
    StudioLocalization localization(runtimePath, !testMode || languageCheck);
    StudioSetup setup(setupWorkspace, (!testMode || guideCheck) && !parser.isSet("lods") && !parser.isSet("screenshot") && !parser.isSet("capture-sequence"));
    QObject::connect(&setup,&StudioSetup::workerStartRequested,&controller,[&] {
        try {
#if OBLIQFORGE_PORTABLE_RELEASE
            if (QFileInfo(runtimePath) == QFileInfo(defaultRuntime)) preparePortableWorkspace(runtimePath);
#endif
            controller.enableWorkerStartup();
            controller.retryConnection();
        } catch (const std::exception &e) { setup.reportError(QString::fromUtf8(e.what())); }
    });
    QObject::connect(&controller,&Controller::blenderLocationChanged,&setup,[&] {
        setup.setConfigPath(controller.blenderConfigPath());
    });
    QObject::connect(&setup,&StudioSetup::openWorkspaceRequested,&app,[&](const QString &path) {
        if (controller.connected()) return;
        if (QProcess::startDetached(app.applicationFilePath(), {"--start-worker", "--runtime", path}, app.applicationDirPath()))
            app.quit();
        else setup.reportError("Studio could not open the running workspace.");
    });
    QObject::connect(&setup,&StudioSetup::installed,&controller,[&] {
        controller.inspectBlenderLocation();
        if(controller.connected()) controller.refreshCapabilities();
    });
    const bool normalLaunch = !testMode && !parser.isSet("screenshot") && !parser.isSet("capture-sequence")
        && !qEnvironmentVariableIsSet("OBLIQFORGE_NO_UPDATE_CHECK");
    StudioUpdates updates(OBLIQFORGE_RELEASE_REPOSITORY, app.applicationVersion(), releasePlatform,
        QStandardPaths::writableLocation(QStandardPaths::AppConfigLocation) + "/updates.ini", normalLaunch);
    QQmlApplicationEngine engine;engine.rootContext()->setContextProperty("controller",&controller);engine.rootContext()->setContextProperty("viewer",&viewer);engine.rootContext()->setContextProperty("lodView",&lodView);engine.rootContext()->setContextProperty("photoWorkspace",&photoWorkspace);engine.rootContext()->setContextProperty("desktopAcceptance",acceptanceMode||reloadMode||integrityMode||lodMode||photoMode||releaseSmoke);
    engine.rootContext()->setContextProperty("studioLocalization",&localization);
    engine.rootContext()->setContextProperty("studioUpdates", &updates);
    engine.rootContext()->setContextProperty("studioSetup", &setup);
    QObject::connect(&localization,&StudioLocalization::languageChanged,&engine,&QQmlEngine::retranslate);
    engine.rootContext()->setContextProperty("studioAcceptance",parser.isSet("guided-acceptance")||parser.isSet("screenshot")||parser.isSet("capture-sequence"));
    QObject::connect(&engine,&QQmlApplicationEngine::objectCreationFailed,&app,[]{QCoreApplication::exit(3);},Qt::QueuedConnection);
    engine.loadFromModule("ObliqForge","Main");
#ifdef Q_OS_WIN
    if (auto *window = qobject_cast<QQuickWindow *>(engine.rootObjects().value(0));
        window && window->isVisible() && app.platformName() == QStringLiteral("windows")) {
        applyStudioTitleBar(*window);
    }
#endif
    if (releaseSmoke) {
        if (engine.rootObjects().isEmpty()) return 3;
        QTimer::singleShot(250, &app, &QCoreApplication::quit);
        return app.exec();
    }
    if (!engine.rootObjects().isEmpty() && updates.configured())
        QTimer::singleShot(1200, &updates, [&updates] {
            if (updates.automatic() && updates.state() == QStringLiteral("idle"))
                updates.check();
        });
    if(parser.isSet("guided-acceptance")){
        if(!parser.isSet("runtime")||parser.isSet("lods")||engine.rootObjects().isEmpty())return 14;
        auto *window=qobject_cast<QQuickWindow*>(engine.rootObjects().first());
        return window ? checkGuidedWorkspace(*window,controller,viewer,photoWorkspace,parser.value("guided-acceptance")) : 14;
    }
    if(parser.isSet("lods"))QTimer::singleShot(0,&lodView,[&]{lodView.openPortable(QFileInfo(parser.value("lods")).absoluteFilePath());});
#ifdef Q_OS_WIN
    std::unique_ptr<QObject> acceptance;
    if(photoMode)try{
        acceptance=beginPhotoAcceptance(controller,photoWorkspace,engine,{QFileInfo(parser.value("photo-mask-acceptance-output")).absoluteFilePath(),captureTimeout});
    }catch(const std::exception &e){qCritical()<<"Photo acceptance initialization failed:"<<e.what();return 10;}
    if(lodMode)try{
        acceptance=beginLodAcceptance(controller,viewer,lodView,engine,{QFileInfo(parser.value("lod-acceptance-output")).absoluteFilePath(),parser.value("lod-acceptance-source"),parser.value("lod-acceptance-switch-project"),550,256,captureTimeout,parser.isSet("lod-acceptance-3b1")});
    }catch(const std::exception &e){qCritical()<<"LOD acceptance initialization failed:"<<e.what();return 9;}
    if(acceptanceMode)try{
        acceptance=beginDesktopAcceptance(controller,viewer,engine,{QFileInfo(parser.value("acceptance-output")).absoluteFilePath(),parser.value("project"),parser.value("acceptance-switch-project"),parser.value("artifact"),parser.value("acceptance-variant"),captureTimeout,materialSmoke,parser.value("acceptance-compare"),parser.value("acceptance-remesh-source"),remeshFaces,remeshSeed,parser.value("acceptance-fbx-profile"),parser.isSet("acceptance-fbx-cache-reuse")});
    }catch(const std::exception &e){qCritical()<<"Desktop acceptance initialization failed:"<<e.what();return 6;}
    if(reloadMode)try{
        acceptance=beginReloadDiagnostics(controller,viewer,engine,{QFileInfo(parser.value("reload-diagnostics-output")).absoluteFilePath(),parser.value("artifact"),reloadCycles,captureTimeout});
    }catch(const std::exception &e){qCritical()<<"Reload diagnostic initialization failed:"<<e.what();return 7;}
    if(integrityMode)try{
        acceptance=beginIntegrityAcceptance(controller,viewer,engine,{QFileInfo(parser.value("integrity-ui-output")).absoluteFilePath(),parser.value("artifact"),corruptArtifacts,captureTimeout});
    }catch(const std::exception &e){qCritical()<<"Integrity UI initialization failed:"<<e.what();return 8;}
#endif
    if(parser.isSet("screenshot")){
        QObject::connect(&viewer,&Viewer::loaded,&app,[&]{QTimer::singleShot(2500,&app,[&]{
            if(engine.rootObjects().isEmpty()){app.exit(4);return;}
            auto *window=qobject_cast<QQuickWindow*>(engine.rootObjects().first());
            const auto image=window?window->grabWindow():QImage();
            if(image.isNull()||!image.save(parser.value("screenshot"))){qCritical("Screenshot failed");app.exit(4);return;}
            qInfo().noquote()<<"Desktop screenshot:"<<parser.value("screenshot");
            captureDone=true;
            if(parser.isSet("quit-after-screenshot"))app.quit();
        });});
    }
    if(parser.isSet("capture-sequence")){
        const auto directory=QFileInfo(parser.value("capture-sequence")).absoluteFilePath();
        if(QFileInfo::exists(directory)||!QDir().mkpath(directory)){qCritical("Capture sequence requires a new directory");return 2;}
        auto captures=std::make_shared<QJsonArray>();
        auto capture=[&,captures,directory](const QString &name){
            auto *window=engine.rootObjects().isEmpty()?nullptr:qobject_cast<QQuickWindow*>(engine.rootObjects().first());
            const auto image=window?window->grabWindow():QImage();const auto path=directory+"/"+name;
            if(image.isNull()||!image.save(path)){qCritical("Sequence capture failed");app.exit(4);return false;}
            captures->append(QJsonObject{{"path",path},{"width",image.width()},{"height",image.height()},{"graphics_api",int(window->rendererInterface()->graphicsApi())}});return true;
        };
        QObject::connect(&viewer,&Viewer::loaded,&app,[&,capture,captures,directory]{
            QTimer::singleShot(2500,&app,[&,capture,captures,directory]{
                if(!capture("desktop-front-textured.png"))return;viewer.orbit(160,25);
                QTimer::singleShot(700,&app,[&,capture,captures,directory]{
                    if(!capture("desktop-orbit-textured.png"))return;engine.rootObjects().first()->setProperty("texturesEnabled",false);
                    QTimer::singleShot(700,&app,[&,capture,captures,directory]{
                        if(!capture("desktop-orbit-solid.png"))return;
                        QSaveFile report(directory+"/report.json");
                        if(!report.open(QIODevice::WriteOnly)){app.exit(4);return;}
                        report.write(QJsonDocument(QJsonObject{{"schema_version",1},{"state","passed"},{"artifact_id",parser.value("artifact")},{"statistics",viewer.statistics()},{"ui_heartbeat",QJsonObject{{"interval_ms",40},{"ticks_during_loading",loadingTicks},{"maximum_gap_ms",loadingMaximumGap}}},{"interaction","programmatic camera orbit and actual QML material toggle; manual mouse interaction is a separate check"},{"captures",*captures}}).toJson());
                        if(!report.commit()){app.exit(4);return;}
                        captureDone=true;
                        qInfo().noquote()<<"Desktop capture report:"<<directory+"/report.json";
                        if(parser.isSet("quit-after-screenshot"))app.quit();
                    });
                });
            });
        });
    }
    return app.exec();
}
