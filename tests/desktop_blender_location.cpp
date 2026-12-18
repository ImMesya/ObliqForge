#include "../src/desktop/controller.h"
#include "../src/runtime/blender_location.h"
#include "../src/qualification/run.h"
#include <QGuiApplication>
#include <QQmlComponent>
#include <QQmlContext>
#include <QQmlEngine>
#include <memory>

// Exercise the same URL and controller slots as the native file picker. Only a new
// isolated runtime may be passed in; the original config and profiles are inputs.
int main(int argc, char **argv) {
    qputenv("QT_QPA_PLATFORM","offscreen");
    QGuiApplication app(argc,argv);
    try {
        const auto args=app.arguments();
        check(args.size()==4,"Usage: location-test SOURCE_CONFIG COMPATIBLE_BLENDER NEW_TEST_DIRECTORY");
        const auto base=readJson(args[1]);
        const auto selected=QFileInfo(args[2]).canonicalFilePath();
        const auto dir=QFileInfo(args[3]).absoluteFilePath();
        check(!QFileInfo::exists(dir) && QDir().mkpath(dir),"A new test directory is required");
        auto isolated=base;
        for (const QString root:{"projects","photos","staging"})
            check(QDir().mkpath(dir+"/"+root),"Cannot create test root");
        isolated["runtime_dir"]=dir;
        isolated["write_roots"]=QJsonArray{dir+"/projects"};
        isolated["read_roots"]=QJsonArray{dir+"/photos"};
        isolated["staging_root"]=dir+"/staging";
        writeJson(dir+"/config.json",isolated);
        {
            Controller controller(dir,{},{});
            QQmlEngine engine;
            engine.rootContext()->setContextProperty("controller",&controller);
            QQmlComponent component(&engine);
            component.setData("import QtQuick; import QtQuick.Controls; ApplicationWindow { width: 800; height: 600; visible: false; BlenderSettingsDialog {} }",
                              QUrl::fromLocalFile(QStringLiteral(BLENDER_DIALOG_DIR "/SettingsTest.qml")));
            std::unique_ptr<QObject> window(component.create());
            check(window!=nullptr,component.errorString());
            const auto picker=window->findChild<QObject*>("blenderFilePicker");
            const auto dialog=window->findChild<QObject*>("blenderSettingsDialog");
            const auto field=window->findChild<QObject*>("blenderLocationPath");
            const auto reset=window->findChild<QObject*>("resetBlenderLocation");
            check(picker && dialog && field && reset,"Missing production Blender settings controls");
            check(QMetaObject::invokeMethod(dialog,"opened"),"Missing settings inspection handler");
            check(picker->setProperty("selectedFile",QUrl::fromLocalFile(selected)) &&
                  QMetaObject::invokeMethod(picker,"accepted"),"Native picker acceptance handler unavailable");
            check(field->property("text").toString()==selected,controller.blenderLocation()["message"].toString());
            check(QMetaObject::invokeMethod(reset,"clicked") && selectedBlender(dir).isEmpty(),"Reset button failed");
            check(QMetaObject::invokeMethod(picker,"accepted"),"Could not reselect Blender through the file picker handler");
            check(selectedBlender(dir)==selected,"File picker URL was not saved");
        }
        Controller reopened(dir,{},{});
        reopened.inspectBlenderLocation();
        const auto status=reopened.blenderLocation();
        const auto digest=sha256(selected);
        check(status["path"]==selected && status["executable_verified"].toBool()
            && blenderSelection(dir)["sha256"]==digest,"Reopened settings did not verify the chosen executable");
        const auto saved=blenderSelection(dir);
        const auto effective=configWithBlenderLocation(base,dir,saved);
        const auto reference=referenceBlender(effective);
        check(reference["path"]==selected && reference["sha256"]==digest
            && reference["version"].toString()==status["expected_version"].toString(),
            "New reference jobs would lose the verified Blender binding");
        auto stale=saved;
        stale["sha256"]=QString(64,'0');
        const auto refreshed=configWithBlenderLocation(base,dir,stale);
        check(referenceBlender(refreshed)["sha256"]==digest,
            "A new job used the saved digest after the executable had changed");
        const auto effectiveExport=effective["export_processing"].toObject();
        if (!base["export_processing"].toObject().isEmpty()) {
            check(status["fbx_modules_verified"].toBool(),"The selected Blender was not bound to FBX");
            check(effectiveExport["blender"].toObject()["sha256"]==digest,"FBX selected a different executable");
            check(effectiveExport["scripts_root"]==saved["export_package"].toObject()["scripts_root"],
                "FBX would use the archived scripts instead of the package installed with this build");
            const auto modules=effectiveExport["fbx_modules"].toObject();
            check(!modules.isEmpty(),"FBX has no pinned module hashes");
            for (const auto &value : modules) {
                const auto module=value.toObject();
                check(sha256(module["path"].toString())==module["sha256"],"FBX module binding mismatch");
            }
        }
        if (base["processing"].toObject()["blender"].toObject()["sha256"]!=digest)
            check(effective["processing"]==base["processing"],"Selecting another build changed the existing processing binding");
        writeJson(dir+"/blender.exe",{{"fixture","different executable"}});
        auto changed=blenderSelection(dir);
        changed["path"]=dir+"/blender.exe";
        const auto passive=blenderLocationInfo(base,changed["path"].toString(),changed);
        check(!passive["executable_verified"].toBool() && passive["message"].toString().contains("saved location changed"),
              "An unrecognized replacement should require explicit selection before probing");
        reopened.chooseBlender(QUrl::fromLocalFile(dir+"/blender.exe").toString());
        check(selectedBlender(dir)==selected && !reopened.blenderLocation()["message"].toString().isEmpty(),
              "An incompatible selection replaced the saved copy or showed no error");
        const auto profiles=effective["profiles"].toObject();
        for (auto it=profiles.begin();it!=profiles.end();++it) {
            const auto source=base["profiles"].toObject()[it.key()].toObject();
            const auto bound=it.value().toObject();
            check(sha256(source["path"].toString())==source["sha256"] && sha256(bound["path"].toString())==bound["sha256"],"Profile hash mismatch");
            auto expected=readJson(source["path"].toString());
            auto tools=expected["tools"].toObject();
            auto blender=tools["blender"].toObject();
            if (blender["sha256"]==digest) {
                blender["path"]=selected;
                tools["blender"]=blender;
                expected["tools"]=tools;
            } else check(source==bound,"Settings altered a profile pinned to another build");
            check(readJson(bound["path"].toString())==expected,"Settings altered the reconstruction profile");
        }
        reopened.chooseBlender("");
        check(selectedBlender(dir).isEmpty() && configWithBlenderLocation(base,dir,{})==base,"Reset did not restore runtime defaults");
        reopened.chooseBlender(selected);
        check(selectedBlender(dir)==selected,"Could not restore the verified test selection");
        qInfo().noquote()<<"PASS: save, reopen, reject, source profile identity, reset and reselect;"<<profiles.size()<<"profiles.";
        return 0;
    } catch(const std::exception &e) {qCritical().noquote()<<e.what();return 1;}
}
