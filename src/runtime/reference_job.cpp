#include "reference_job.h"
#include "blender_location.h"
#include "reference_roles.h"
#include <QImageReader>

QJsonObject bindReferenceViews(Database &database, const QJsonObject &config, const QString &jobDirectory,
    const QJsonObject &previous) {
    auto binding=previous;
    if(binding.isEmpty()) {
        QJsonObject images;
        QStringList names;
        QList<QJsonObject> records;
        auto all=query(database.db,"SELECT data FROM photos ORDER BY hash");
        while(all.next()) {
            const auto photo=objectText(all.value(0).toString());
            const auto sources=photo["sources"].toArray();
            check(!sources.isEmpty(),"Reference photo has no original name");
            const auto name=sources.first().toObject()["name"].toString();
            names.append(name);
            records.append({{"file",photo["file"]},{"sha256",photo["hash"]},{"name",name}});
        }
        const auto selection=selectReferenceViews(names);
        check(selection.error.isEmpty(),selection.error);
        for(auto it=selection.indices.begin();it!=selection.indices.end();++it)images[it.key()]=records[it.value()];
        const auto script=QCoreApplication::applicationDirPath()+"/processing/reference_views.py";
        const auto blender=referenceBlender(config);
        check(QFileInfo(blender["path"].toString()).isFile(), "Open the setup guide and choose or download Blender before building from reference views.");
        binding={{"images",images},{"orientation_policy","qt-upright-v1"},{"script",script},{"script_sha256",sha256(script)},
                 {"blender",blender}};
        QJsonObject alternates;
        for(auto it=selection.superseded.cbegin();it!=selection.superseded.cend();++it) {
            QJsonArray variants;
            for(const auto index:it.value())variants.append(records[index]);
            alternates[it.key()]=variants;
        }
        if(!alternates.isEmpty())binding["superseded_views"]=alternates;
    }
    check(QDir().mkpath(jobDirectory),"Cannot create reference job directory");
    const auto localScript=jobDirectory+"/reference_views.py";
    check(QFile::copy(binding["script"].toString(),localScript),"Cannot snapshot reference model code");
    flushFileDurable(localScript);
    check(sha256(localScript)==binding["script_sha256"].toString(),"Pinned reference model code changed");
    binding["script"]=localScript;
    return binding;
}

void buildReferenceModel(const QString &project, const QJsonObject &job, const QString &work,
    const std::shared_ptr<ProcessTree> &tree, JobOutcome &outcome) {
    Database database(project+"/obliqforge.sqlite");
    const auto id=job["job_id"].toString();
    const auto binding=job["reference_binding"].toObject();
    const auto script=canonicalAllowed(binding["script"].toString(),{project+"/jobs/"+id});
    check(sha256(script)==binding["script_sha256"].toString(),"Pinned reference model code changed");
    const auto blender=binding["blender"].toObject();
    check(!blender["sha256"].toString().isEmpty() && sha256(blender["path"].toString())==blender["sha256"].toString(),
        "Choose the verified Blender executable in Tools and settings");
    QJsonObject input;
    const auto images=binding["images"].toObject();
    for(auto it=images.begin();it!=images.end();++it) {
        const auto record=it.value().toObject();
        const auto path=canonicalAllowed(project+"/"+record["file"].toString(),{project+"/photos"});
        check(sha256(path)==record["sha256"].toString(),"Reference photo changed: "+it.key());
        QImageReader reader(path);
        const auto size=reader.size();
        check(size.isValid() && qint64(size.width())*size.height()<=16000000,
            "Reference images support up to 16 megapixels per view: "+it.key());
        if(reader.transformation()==QImageIOHandler::TransformationNone) {
            input[it.key()]=path;
        } else {
            // Older job snapshots require upright input. Preserve their retry contract.
            check(binding["orientation_policy"]=="qt-upright-v1","Save the reference upright before importing: "+it.key());
            reader.setAutoTransform(true);
            const auto upright=reader.read();
            check(!upright.isNull(),"Cannot orient reference view: "+it.key());
            const auto normalized=work+"/upright-"+it.key()+".png";
            check(upright.save(normalized,"PNG"),"Cannot save upright reference view: "+it.key());
            input[it.key()]=normalized;
        }
    }
    auto meshOptions=job["params"].toObject();
    const auto calibration=meshOptions.take("reference_calibration");
    if(calibration.isObject())input["_reference_calibration"]=calibration;
    if(meshOptions.contains("mesh_profile"))input["_mesh_options"]=meshOptions;
    durableWriteJson(work+"/inputs.json",input);
    const auto output=work+"/master";
    for(const QString stage:{"build","verify"}) {
        check(!tree->cancelled(),"Job cancelled");
        auto current=getJob(database.db,id);
        current["progress"]=QJsonObject{{"stage","reference/"+stage},{"percent",stage=="build"?5:75}};
        storeJob(database.db,current);
        QStringList args{"--background","--factory-startup","--disable-autoexec","--offline-mode","--threads","2",
                         "--python-exit-code","1","--python",script,"--",stage};
        if(stage=="build")args<<work+"/inputs.json";
        args<<output;
        auto environment=QProcessEnvironment::systemEnvironment();
        environment.insert("OPENBLAS_NUM_THREADS","1");
        environment.insert("PYTHONNOUSERSITE","1");
        const auto log=work+"/"+stage+".log";
        const auto result=tree->execute(blender["path"].toString(),args,work,environment,log,1200000);
        if(!result.normalExit || result.exitCode || result.timedOut || result.cancelled) {
            QString reason;
            QFile file(log);
            if(file.open(QIODevice::ReadOnly)) {
                file.seek(qMax(qint64(0),file.size()-8192));
                for(const auto &line:file.readAll().split('\n'))
                    if(line.startsWith("ValueError:"))reason=QString::fromUtf8(line.mid(11)).trimmed();
            }
            check(false,"Reference "+stage+" failed. "+reason+" Log: "+log);
        }
    }
    const auto report=readJson(output+"/reference.json");
    if(calibration.isObject()) {
        const auto resolved=report["detail_constraints"].toObject()["calibration"].toObject();
        check(resolved["parameters"]==calibration,"Reference build did not confirm the requested calibration.");
    }
    if(meshOptions.contains("mesh_profile")) {
        check(report["mesh_profile"]==meshOptions["mesh_profile"],"Reference build did not confirm the requested mesh profile");
        if(meshOptions.contains("texture_size")) {
            const auto size=meshOptions["texture_size"];
            check(report["atlas"].toArray()==QJsonArray{size,size},"Reference build did not produce the requested texture size");
        }
        if(meshOptions.contains("triangle_limit"))
            check(report["triangles"].toInt()>0 && report["triangles"].toInt()<=meshOptions["triangle_limit"].toInt(),
                "Reference build exceeded the requested triangle limit");
    }
    check(report["reimport"].toObject().size()==2 && report["native_surface_closed"].toBool(),"Reference roundtrip validation missing");
    const auto previews=report["previews"].toArray();
    check(previews.size()==4,"Reference previews missing");
    QJsonObject manifest{{"schema_version",1},{"kind","master"},{"job_id",id},{"created_utc",nowUtc()},
        {"units","unknown"},{"coordinate_system","Z up, -Y front; inferred reference frame"},
        {"method",report["method"]},{"quality_status","quality_limited"},{"reference",report},{"sources",images},
        {"script_sha256",binding["script_sha256"]},{"blender_sha256",blender["sha256"]},
        {"files",treeHashes(output)},{"validation",QJsonObject{{"status","passed"},{"scope","format, color map, closed source mesh and silhouette agreement"},
            {"preview_orientation",QJsonObject{{"world_up",QJsonArray{0,0,1}}}},{"previews",previews}}}};
    QJsonObject result{{"method",report["method"]},{"quality_status","quality_limited"},{"actual_triangles",report["triangles"]}};
    if(report["input_check"].isObject())result["input_check"]=report["input_check"];
    if(binding.contains("superseded_views"))manifest["superseded_views"]=binding["superseded_views"];
    if(meshOptions.contains("mesh_profile"))result["mesh_profile"]=meshOptions["mesh_profile"];
    publishMaster(database,project,job,output,manifest,result,tree,outcome);
}
