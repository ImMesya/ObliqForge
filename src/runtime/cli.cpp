#include "../qualification/run.h"
#include <QWebSocket>
#include <QNetworkRequest>
#include <QHostAddress>
#include <cstdio>
QJsonObject call(const QString &runtime,const QString &method,QJsonObject params,int timeout) {
    const auto discovery=readJson(runtime+"/discovery.json");
    check(discovery["api_version"].toInt()==1,"Unsupported worker API");
    const QUrl url(discovery["url"].toString());
    check(url.scheme()=="ws"&&url.host()=="127.0.0.1"&&url.path()=="/rpc"&&url.query().isEmpty(),
        "Discovery must identify the local worker");
    const auto tokenPath=QFileInfo(discovery["token_file"].toString()).canonicalFilePath();
#ifdef Q_OS_WIN
    constexpr auto pathCase = Qt::CaseInsensitive;
#else
    constexpr auto pathCase = Qt::CaseSensitive;
#endif
    check(!tokenPath.isEmpty()&&tokenPath.startsWith(QDir(runtime).canonicalPath()+"/",pathCase),
        "Token file is outside runtime");
    QFile tokenFile(tokenPath);check(tokenFile.open(QIODevice::ReadOnly),"Cannot read local token");
    const auto token=tokenFile.read(129).trimmed();check(token.size()==64,"Invalid local token");
    QNetworkRequest request(url);
    request.setRawHeader("Authorization","Bearer "+token);
    QWebSocket socket;
    socket.setMaxAllowedIncomingMessageSize(2*1024*1024);
    QEventLoop loop;QTimer timer;timer.setSingleShot(true);
    QJsonObject response;QString failure;
    const auto id=QUuid::createUuid().toString(QUuid::WithoutBraces);
    params["api_version"]=1;
    QObject::connect(&socket,&QWebSocket::connected,&loop,[&]{
        socket.sendTextMessage(QString::fromUtf8(QJsonDocument(QJsonObject{{"jsonrpc","2.0"},{"id",id},
            {"method",method},{"params",params}}).toJson(QJsonDocument::Compact)));
    });
    QObject::connect(&socket,&QWebSocket::textMessageReceived,&loop,[&](const QString &message){
        response=QJsonDocument::fromJson(message.toUtf8()).object();
        if(response["id"]==id) loop.quit();
    });
    QObject::connect(&socket,&QWebSocket::errorOccurred,&loop,[&](QAbstractSocket::SocketError){
        failure=socket.errorString();loop.quit();
    });
    QObject::connect(&socket,&QWebSocket::disconnected,&loop,[&]{
        if(response.isEmpty()){failure="Worker disconnected";loop.quit();}
    });
    QObject::connect(&timer,&QTimer::timeout,&loop,[&]{failure="Client request timed out; server jobs were not cancelled";loop.quit();});
    timer.start(timeout);socket.open(request);loop.exec();socket.close();
    check(failure.isEmpty(),failure);
    check(!response.isEmpty(),"Missing API response");
    return response;
}
int main(int argc,char **argv) {
    QCoreApplication app(argc,argv);app.setApplicationName("obliqforge-cli");
    QTextStream out(stdout),err(stderr);
    try {
        QString runtime,method,json="{}",file;bool machine=false,wait=false;int timeout=30000;
        const auto args=app.arguments();
        for(int i=1;i<args.size();++i) {
            auto argument=args[i];
            if(argument=="--json") machine=true;
            else if(argument=="--wait") wait=true;
            else if(argument=="--runtime"||argument=="--params"||argument=="--params-file"||argument=="--timeout") {
                check(i+1<args.size(),"Missing option value");auto value=args[++i];
                if(argument=="--runtime") runtime=value;
                else if(argument=="--params") json=value;
                else if(argument=="--params-file") file=value;
                else timeout=value.toInt();
            } else if(method.isEmpty()) method=argument;
            else throw std::runtime_error("Unexpected CLI argument");
        }
        if(method=="help"||method.isEmpty()) {
            out<<"Usage: obliqforge-cli --runtime DIR METHOD [--params JSON | --params-file FILE] [--json] [--wait] [--timeout MS]\n"
                <<"Methods: get_capabilities doctor create_project open_project list_projects import_mesh optimize_game_asset\n"
                <<"         import_photos plan_pipeline reconstruct build_reference_model build_scan_model\n"
                <<"         list_jobs job_status job_events job_logs cancel_job retry_job list_artifacts artifact_info get_preview verify_artifact\n"
                <<"         analyze_mesh prepare_mesh optimize_mesh remesh_quad unwrap_uv bake_textures export_asset lod_generate\n"
                <<"         list_photos plan_mask_import import_mask_set edit_mask_set list_mask_sets mask_set_info export_mask_set\n"
                <<"         list_export_profiles plan_export (export_asset format=fbx uses explicit typed profile/units/source_axes)\n"
                <<"Optimize an existing static FBX or GLB with import_mesh, then optimize_game_asset. Choose quality, balanced, or game and set optional triangle_limit and texture_size.\n"
                <<"build_scan_model: overlapping photos to verified GLB/OBJ; mesh_profile=quality|balanced|game (default balanced); optional triangle_limit, texture_size.\n"
                <<"Reference model options: mesh_profile=balanced|game|quality, optional triangle_limit=500..1000000 and texture_size=1024|2048|4096.\n"
                <<"Photo masks: cpu-masks-v1/cuda-masks-v1 require pinned mask_set {artifact_id,manifest_sha256}\n"
                <<"             or explicit mask_mode=unmasked. Use --params-file for local manifest references; no image bytes.\n"
                <<"Exit: 0 success, 1 API error, 2 usage, 3 transport, 4 failed/interrupted job, 5 cancelled job, 6 integrity blocked.\n";
            return method.isEmpty()?2:0;
        }
        check(!runtime.isEmpty()&&timeout>=100&&timeout<=300000,"Runtime and timeout 100..300000 ms required");
        QJsonParseError parse;
        auto doc=QJsonDocument::fromJson(json.toUtf8(),&parse);
        if(!file.isEmpty()) doc=QJsonDocument(readJson(file));
        check(doc.isObject()&&parse.error==QJsonParseError::NoError,"Parameters must be a JSON object");
        QJsonObject response;
        try {response=call(runtime,method,doc.object(),timeout);}
        catch(const std::exception &e){err<<e.what()<<'\n';return 3;}
        if(response.contains("error")) {out<<QJsonDocument(response).toJson(QJsonDocument::Compact)<<'\n';return 1;}
        auto result=response["result"].toObject();
        if(wait&&result.contains("job_id")) {
            const auto project=result["project_id"].toString();
            const auto job=result["job_id"].toString();
            while(QStringList{"queued","running","cancel_requested"}.contains(result["state"].toString())) {
                QThread::msleep(500);
                try {response=call(runtime,"job_status",{{"project_id",project},{"job_id",job}},timeout);}
                catch(const std::exception &e){err<<e.what()<<'\n';return 3;}
                if(response.contains("error")) {out<<QJsonDocument(response).toJson(QJsonDocument::Compact)<<'\n';return 1;}
                result=response["result"].toObject();
            }
        }
        if(machine) out<<QJsonDocument(result).toJson(QJsonDocument::Compact)<<'\n';
        else if(method=="job_logs") out<<result["text"].toString();
        else {
            if(result.contains("project_id")) out<<"Project "<<result["project_id"].toString()<<'\n';
            if(result.contains("job_id")) out<<"Job "<<result["job_id"].toString()<<"  "<<result["state"].toString()<<'\n';
            if(result.contains("artifact_id")) out<<"Artifact "<<result["artifact_id"].toString()<<'\n';
            if(!result["error"].toString().isEmpty()) out<<"Error: "<<result["error"].toString()<<'\n';
            out<<QJsonDocument(result).toJson(QJsonDocument::Indented);
        }
        if(wait&&result["state"]=="cancelled") return 5;
        if(wait&&QStringList{"failed","interrupted"}.contains(result["state"].toString())) return 4;
        if(wait&&result["type"]=="verify_artifact"&&
            !result["result"].toObject()["integrity"].toObject()["effective_usability"].toBool())return 6;
        return 0;
    } catch(const std::exception &e){err<<e.what()<<'\n';return 2;}
}

