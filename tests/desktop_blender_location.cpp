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
            check(field->property("text").toString()==selected,"Saved path is missing in the dialog");
            check(QMetaObject::invokeMethod(reset,"clicked") && selectedBlender(dir).isEmpty(),"Reset button failed");
            check(QMetaObject::invokeMethod(picker,"accepted"),"Could not reselect Blender through the file picker handler");
            check(selectedBlender(dir)==selected,"File picker URL was not saved");
        }
        Controller reopened(dir,{},{});
        reopened.inspectBlenderLocation();
        const auto status=reopened.blenderLocation();
        check(status["path"]==selected && status["executable_verified"].toBool() && status["fbx_modules_verified"].toBool(),
              "Reopened settings did not verify the chosen executable and FBX modules");
        writeJson(dir+"/blender.exe",{{"fixture","different executable"}});
        reopened.chooseBlender(QUrl::fromLocalFile(dir+"/blender.exe").toString());
        check(selectedBlender(dir)==selected && !reopened.blenderLocation()["message"].toString().isEmpty(),
              "An incompatible selection replaced the saved copy or showed no error");
        const auto effective=configWithBlenderLocation(base,dir,selected);
        const auto profiles=effective["profiles"].toObject();
        for (auto it=profiles.begin();it!=profiles.end();++it) {
            const auto source=base["profiles"].toObject()[it.key()].toObject();
            const auto bound=it.value().toObject();
            check(sha256(source["path"].toString())==source["sha256"] && sha256(bound["path"].toString())==bound["sha256"],"Profile hash mismatch");
            auto expected=readJson(source["path"].toString());
            auto tools=expected["tools"].toObject();
            auto blender=tools["blender"].toObject();blender["path"]=selected;
            tools["blender"]=blender;expected["tools"]=tools;
            check(readJson(bound["path"].toString())==expected,"Settings altered more than the Blender path");
        }
        reopened.chooseBlender("");
        check(selectedBlender(dir).isEmpty() && configWithBlenderLocation(base,dir,{})==base,"Reset did not restore runtime defaults");
        reopened.chooseBlender(selected);
        check(selectedBlender(dir)==selected,"Could not restore the verified test selection");
        qInfo().noquote()<<"PASS: save, reopen, reject, source profile identity, reset and reselect;"<<profiles.size()<<"profiles.";
        return 0;
    } catch(const std::exception &e) {qCritical().noquote()<<e.what();return 1;}
}
