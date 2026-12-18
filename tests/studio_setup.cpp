#include "../src/desktop/studio_setup.h"
#include "../src/qualification/run.h"
#include "../src/runtime/blender_distribution.h"
#include "../src/runtime/blender_location.h"
#include "../src/desktop/portable_cpu.h"

namespace {
void checkToolSearch(const QString &root) {
#ifdef Q_OS_WIN
    const QString suffix = ".exe";
#else
    const QString suffix;
#endif
    const auto dir = root + "/Local tools";
    check(QDir().mkpath(dir), "Cannot create isolated tool search folder");
    for (const QString name : {"blender","colmap","DensifyPointCloud","wrong"}) {
        QFile file(dir + "/" + name + suffix);
        check(file.open(QIODevice::WriteOnly | QIODevice::NewOnly), "Cannot prepare tool fixture");
        file.write("#!/bin/sh\necho executed > \"$0.ran\"\n");
        file.close();
#ifndef Q_OS_WIN
        check(file.setPermissions(file.permissions() | QFile::ExeOwner), "Cannot set test executable bit");
#endif
    }
    const auto found = StudioSetup::findLocalTools({".",dir,dir+"/.",dir,root+"/missing"});
    check(found.size()==3 && found["blender"].toStringList()==QStringList{dir+"/blender"+suffix}
          && found.contains("colmap") && found.contains("DensifyPointCloud") && !found.contains("TextureMesh"),
          "Detection missed a path, accepted an unknown tool, or duplicated a candidate");
    check(QDir(dir).entryList({"*.ran"}, QDir::Files).isEmpty(), "Discovery executed an untrusted file");
    check(StudioSetup::findLocalTools({"", ".", "relative", "://invalid"}).isEmpty(),
          "Automatic lookup must not use relative paths");
}
void awaitSetup(StudioSetup &setup) {
    QEventLoop loop;
    QTimer deadline;
    deadline.setSingleShot(true);
    QObject::connect(&setup, &StudioSetup::changed, &loop, [&] { if (!setup.busy()) loop.quit(); });
    QObject::connect(&deadline, &QTimer::timeout, &loop, &QEventLoop::quit);
    deadline.start(20*60*1000);
    if (setup.busy()) loop.exec();
    check(!setup.busy(), "Setup test timed out");
}
}
int main(int argc, char **argv) {
    QCoreApplication app(argc,argv);
    try {
        QTemporaryDir temporary;
        check(temporary.isValid(), "Cannot create isolated runtime");
        const auto args = app.arguments();
        checkToolSearch(temporary.path());
        if (args.size() == 3 && args[1] == "--check-cpu") {
            const auto folder = temporary.path();
            QJsonObject config{{"staging_root", folder}, {"profiles", QJsonObject{}}};
            configurePortableCpu(config, folder, args[2]);
            const auto binding = config["profiles"].toObject()["cpu-roi-off-v1"].toObject();
            check(binding["qualification_status"] == "candidate" && sha256(binding["path"].toString()) == binding["sha256"],
                  "Missing verified portable CPU profile");
            const auto tools = readJson(binding["path"].toString())["tools"].toObject();
            check(tools.size() == 6 && config["processing"].toObject()["script_sha256"].toObject().contains("engine.py"),
                  "Incomplete native scan workflow");
            for (auto it = tools.begin(); it != tools.end(); ++it) {
                const auto tool = it.value().toObject();
                if (it.key() != "blender") check(sha256(tool["path"].toString()) == tool["sha256"], "Native tool digest mismatch");
            }
            const auto original = config;
            configurePortableCpu(config, folder, args[2]);
            check(config == original, "Second launch changed an existing binding");
            QJsonObject custom{{"profiles",QJsonObject{{"custom",QJsonObject{}}}}};
            const auto before = custom;
            configurePortableCpu(custom, folder, args[2]);
            check(before == custom, "Existing workspace overwritten");
            qInfo() << "Bundled CPU tools, processing scripts, candidate status and repeat startup verified";
            return 0;
        }
        if (args.size() == 3 && args[1] == "--find-running") {
            const auto located = StudioSetup::runningWorkspace();
            check(!located.isEmpty() && QFileInfo(located) == QFileInfo(args[2]), "Unexpected running workspace");
            qInfo().noquote() << "Located running local workspace:" << located;
            return 0;
        }
        check(args.size()==1 || args.size()==3,
            "Usage: obliqforge-setup-test [NEW_RUNTIME BLENDER_ZIP_OR_--download_OR_--tampered]");
        const auto runtime = args.size()==3 ? QFileInfo(args[1]).absoluteFilePath() : temporary.path();
        if (args.size()==3) check(!QFileInfo::exists(runtime) && QDir().mkpath(runtime), "Use a new runtime directory");
        const QJsonObject minimal{{"schema_version",1},{"profiles",QJsonObject{}}};
        writeJson(runtime+"/config.json",minimal);
        StudioSetup setup(runtime,true);
        check(setup.showOnLaunch() && !setup.busy() && setup.phase()=="idle", "First launch must be offline and idle");
        check(setup.downloadAvailable()==PortableBlender::supported,"Unexpected platform support");
        if(args.size()==1 && PortableBlender::supported) {
            const auto existing = runtime + "/tools/" + PortableBlender::folder;
            check(QDir().mkpath(existing), "Cannot create isolated tool directory");
            writeJson(existing + "/blender.exe", {{"fixture","not the portable executable"}});
            writeJson(blenderPreferencePath(runtime), {{"version",1},{"path",runtime+"/saved/blender.exe"}});
            const auto previous = blenderSelection(runtime);
            setup.installBlender(); // The pre-existing directory must be verified locally.
            awaitSetup(setup);
            check(setup.phase()=="error" && setup.error().contains("failed verification") &&
                  blenderSelection(runtime)==previous, "Tampered portable directory replaced the saved selection");
            check(QFile::remove(blenderPreferencePath(runtime)), "Cannot reset test preference");
        }
        bool requested=false;
        QObject::connect(&setup,&StudioSetup::workerStartRequested,&app,[&] { requested=true; });
        setup.startWorker();
        check(requested,"Missing worker request");
        setup.finishGuide();
        StudioSetup reopened(runtime,true);
        check(!setup.showOnLaunch() && !reopened.showOnLaunch(),"Guide completion was not saved");
        if (!PortableBlender::supported) return 0;
        setup.importArchive(QUrl("https://example.invalid/untrusted.zip"));
        check(!setup.error().isEmpty() && !setup.busy(),"Must only accept local archives");
        const auto wrong = runtime+"/wrong.zip";
        writeJson(wrong,{{"invalid",true}});
        setup.importArchive(QUrl::fromLocalFile(wrong));
        awaitSetup(setup);
        check(setup.phase()=="error" && setup.error().contains("size") && selectedBlender(runtime).isEmpty(),
              "Invalid archive was accepted or silently ignored");
        if(args.size()==3) {
            if(args[2]=="--tampered") {
                QFile corrupt(wrong);
                check(corrupt.open(QIODevice::WriteOnly) && corrupt.resize(PortableBlender::archiveSize),
                      "Cannot prepare a same-size corrupt archive");
                corrupt.close();
                setup.importArchive(QUrl::fromLocalFile(wrong));
                awaitSetup(setup);
                check(setup.phase()=="error" && setup.error().contains("SHA-256") && selectedBlender(runtime).isEmpty()
                      && !QFileInfo::exists(runtime+"/tools/"+PortableBlender::folder),
                      "A corrupt archive reached extraction or changed the selected Blender");
                qInfo()<<"PASS: same-size corrupt ZIP rejected before extraction and publication";
                return 0;
            } else if(args[2]=="--download") setup.installBlender();
            else setup.importArchive(QUrl::fromLocalFile(QFileInfo(args[2]).absoluteFilePath()));
            awaitSetup(setup);
            check(setup.phase()=="ready", setup.error());
            const auto selection=selectedBlender(runtime);
            const auto effective=configWithBlenderLocation(minimal,runtime,blenderSelection(runtime));
            check(!selection.isEmpty() && referenceBlender(effective)["path"]==selection
                  && !effective.contains("processing"),"Fresh runtime must bind Blender to reference views only");
            check(blenderLocationInfo(minimal,selection)["executable_verified"].toBool(),"Saved selection failed verification");
            setup.importArchive(QUrl::fromLocalFile(wrong));
            awaitSetup(setup);
            check(setup.phase()=="error" && selectedBlender(runtime)==selection,
                  "Importing an invalid ZIP after setup must preserve the last working selection and report the error");
            qInfo().noquote()<<"Verified workspace Blender:"<<selection;
        }
        qInfo()<<"PASS: clean launch, worker request, saved guide, platform eligibility and archive validation";
        return 0;
    } catch (const std::exception &e) { qCritical().noquote()<<e.what(); return 1; }
}
