#include "pipeline.h"
#include "projections.h"
#include "profiles.h"
#include "roi_scene.h"
#include "photo_mask_warp.h"

static QString verifyShared(const QDir &shared) {
    const auto sparse = readJson(shared.filePath("report.json"));
    check(sparse["state"].toString() == "completed", "Shared preparation is incomplete");
    const auto manifest = shared.filePath("undistorted-files.json");
    const auto signature = sha256(manifest);
    check(signature == sparse["input_fingerprint"].toString(), "Shared manifest changed");
    const auto files = readJson(manifest);
    const QDir undistorted(shared.filePath("undistorted"));
    for (auto it = files.begin(); it != files.end(); ++it) {
        check(sha256(undistorted.filePath(it.key())) == it.value().toString(), "Changed shared input: " + it.key());
    }
    return signature;
}
static QJsonObject deviceEvidence(const QString &log) {
    QFile file(log);
    check(file.open(QIODevice::ReadOnly), "Missing dense log");
    QRegularExpression marker("OBLIQFORGE_DEPTHMAP device=(cpu|cuda:[0-9]+) image=([0-9]+)(?: name=([^\\r\\n]+))?");
    QSet<QString> devices, names, imageIds;
    int count = 0;
    qint64 fused = -1;
    const QRegularExpression fusion("Densifying point-cloud completed:\\s*(\\d+) points");
    while (!file.atEnd()) {
        const auto line=QString::fromLocal8Bit(file.readLine());
        const auto fusionMatch=fusion.match(line);
        if(fusionMatch.hasMatch())fused=fusionMatch.captured(1).toLongLong();
        const auto match = marker.match(line);
        if (!match.hasMatch()) continue;
        ++count;
        devices.insert(match.captured(1));
        imageIds.insert(match.captured(2));
        if (!match.captured(3).trimmed().isEmpty()) names.insert(match.captured(3).trimmed());
    }
    const auto device = devices.size() == 1 ? *devices.begin() : QString("unknown");
    return {{"effective_device",device},{"observed_devices",QJsonArray::fromStringList(devices.values())},
            {"device_names",QJsonArray::fromStringList(names.values())},{"completed_maps",count},
            {"distinct_images",imageIds.size()},{"fused_points",fused},{"source",QFileInfo(log).fileName()},
            {"marker","OBLIQFORGE_DEPTHMAP"}};
}

static void publishOpaqueMaterial(Run &run) {
    if (run.reused("texture")) return;
    // OpenMVS 2.4.0 writes a constant Tr 1 even for its opaque photo-texture materials.
    const auto path = run.dir.filePath("pending/master.mtl");
    const auto original = run.dir.filePath("openmvs-original.mtl");
    check(QFile::copy(path, original), "Cannot preserve native MTL");
    QFile in(original);
    check(in.open(QIODevice::ReadOnly) && in.size() < 8 * 1024 * 1024, "Invalid native MTL");
    auto lines = in.readAll().split('\n');
    int count = 0, materials = 0;
    for (auto &line : lines) {
        const auto fields = line.simplified().split(' ');
        if (fields.first() == "newmtl") ++materials;
        if (fields.first() != "Tr") continue;
        bool ok = false;
        check(fields.size() == 2 && fields[1].toDouble(&ok) == 1.0 && ok,
              "Unexpected OpenMVS transparency directive");
        line = "d 1.000000";
        ++count;
    }
    check(count > 0 && count == materials, "Unexpected OpenMVS material layout");
    QSaveFile out(path);
    const auto bytes = lines.join('\n');
    check(out.open(QIODevice::WriteOnly) && out.write(bytes) == bytes.size() && out.commit(), "Cannot publish opaque MTL");
    run.report["material_adapter"] = QJsonObject{{"operation","OpenMVS constant Tr 1 to opaque d 1"},
        {"materials",count},{"source","openmvs-original.mtl"},{"source_sha256",sha256(original)},
        {"output_sha256",sha256(path)}};
    run.save();
}
void reconstruct(Run &run, const QDir &shared, const QString &mode) {
    check(mode == "cpu" || mode == "cuda", "Mode must be cpu or cuda");
    run.report["requested_device"] = mode;
    check(run.profile["cuda_capable"].isBool(), "Missing build capability");
    const bool hasCuda = run.profile["cuda_capable"].toBool();
    run.report["cuda_capable_build"] = hasCuda;
    run.report["input_fingerprint"] = verifyShared(shared);
    check(mode != "cuda" || hasCuda, "CUDA unavailable in this executable");
    const auto source = shared.filePath("undistorted");
    const auto sparseReport=readJson(shared.filePath("report.json"));
    const bool masks=run.profile["adapter"]=="colmap-3.12.6_openmvs-2.4.0-boost/4";
    check(masks==!sparseReport["photo_masks"].toObject().isEmpty(),"MASK_DENSE_PROFILE_BINDING_MISMATCH");
    if(masks){check(sparseReport["mask_warp"].toObject()["status"]=="passed","MASK_WARP_NOT_QUALIFIED");run.report["photo_masks"]=sparseReport["photo_masks"];run.report["mask_warp"]=sparseReport["mask_warp"];}
    auto maskSceneEvidence=[&](const QString &stage) {
        auto full=verifyPhotoMaskSceneBindings(run.dir.filePath("dense.mvs"),QDir(source));
        const auto name="mask-scene-"+stage+".json";writeJson(run.dir.filePath(name),full);full.remove("images");
        full["report_file"]=name;full["report_sha256"]=sha256(run.dir.filePath(name));return full;
    };
    const bool disabled = roiDisabled(run.profile);
    if (disabled) {
        check(run.dir.entryList({"*.cfg"},QDir::Files|QDir::Hidden).isEmpty(),"UNTRUSTED_DENSE_STATE: unexpected backend config file");
        check(!QFileInfo::exists(run.dir.filePath("scene.mvs")) || run.hasCachedStage("mvs-import"),
              "UNTRUSTED_DENSE_STATE: pre-existing scene requires a verified matching checkpoint");
    }
    run.execute("mvs-import","InterfaceCOLMAP",{"-i",source,"--image-folder",source + "/images","-o","scene.mvs"});
    if (disabled) {
        requireUnboundedScene(run.dir.filePath("scene.mvs"));
        run.report["roi_scene_import"] = inspectRoiScene(run.dir.filePath("scene.mvs"));
    }
    run.report["scene_sha256"] = sha256(run.dir.filePath("scene.mvs"));
    run.report["projections"] = verifyProjections(run, QDir(source), run.dir.filePath("scene.mvs"));
    run.save();
    run.checkpoint("roundtrip-export");
    const QJsonObject quality{{"resolution-level",1},{"max-resolution",1600},{"min-resolution",320},
        {"number-views",4},{"number-views-fuse",2},{"iters",3},{"geometric-iters",1},{"max-threads",6}};
    run.report["dense_parameters"] = quality;
    QStringList densify{"scene.mvs","-o","dense.mvs"};
    for (auto it = quality.begin(); it != quality.end(); ++it) {
        densify << "--" + it.key() << QString::number(it.value().toInt());
    }
    if (hasCuda) densify << "--cuda-device" << (mode == "cuda" ? "0" : "-2");
    densify += roiArguments(run.profile,"DensifyPointCloud");
    if(masks)densify<<"--mask-path"<<source+"/masks"<<"--ignore-mask-label"<<"0"<<"--postprocess-dmaps"<<"0";
    const auto log = run.execute("densify","DensifyPointCloud",densify);
    const auto evidence = deviceEvidence(log);
    run.report["device_evidence"] = evidence;
    run.report["effective_device"] = evidence["effective_device"];
    run.save();
    const auto expected = mode == "cpu" ? "cpu" : "cuda:0";
    const auto fused=evidence["fused_points"].toInteger(-1);
    if(fused>=0 && fused<3)
        throw PipelineFailure("INSUFFICIENT_DENSE_POINTS",QString("Depth fusion produced %1 points from %2 completed depth maps. "
            "A surface needs more shared detail between views. Use the reference-view method for named object views, "
            "or add overlapping photographs. Log: %3").arg(fused).arg(evidence["completed_maps"].toInt()).arg(log));
    check(evidence["effective_device"].toString() == expected, "Dense device unconfirmed: see evidence and log");
    if(masks) {
        run.report["mask_scene_dense"]=maskSceneEvidence("dense");
        const auto audit=verifyPhotoMaskedDepthMaps(run.dir,QDir(source+"/masks"));
        writeJson(run.dir.filePath("mask-depth-report.json"),audit);auto summary=audit;summary.remove("images");
        summary["report_file"]="mask-depth-report.json";summary["report_sha256"]=sha256(run.dir.filePath("mask-depth-report.json"));
        summary["device"]=expected;summary["scope"]=mode=="cuda"?"Computed GPU depth/normal/confidence masked before fusion; no skipped-GPU-work claim":"Reference-pixel estimation mask and saved-map validation";
        run.report["mask_depth"]=summary;run.save();
    }
    for (const auto &file : {"dense.ply","dense.mvs"})
        check(QFileInfo(run.dir.filePath(file)).size() > 0, "Invalid dense artifact: " + QString(file));
    if (disabled) {
        requireUnboundedScene(run.dir.filePath("dense.mvs"));
        run.report["roi_scene_dense"] = inspectRoiScene(run.dir.filePath("dense.mvs"));
    }
    run.checkpoint("densify");
    run.execute("mesh","ReconstructMesh",QStringList{"dense.mvs","-p","dense.ply","-o","mesh.mvs","--close-holes","0",
        "--remove-spurious","0","--remove-spikes","0","--smooth","0","--max-threads","6"} + roiArguments(run.profile,"ReconstructMesh"));
    check(QFileInfo(run.dir.filePath("mesh.ply")).size() > 0, "Missing mesh");
    run.checkpoint("mesh");
    if (disabled) {
        requireUnboundedScene(run.dir.filePath("dense.mvs"));
        run.report["roi_scene_texture_input"] = inspectRoiScene(run.dir.filePath("dense.mvs"));
        run.report["roi_geometry_path"] = QJsonObject{{"scene","dense.mvs"},{"mesh","mesh.ply"},
            {"mesh_sha256",sha256(run.dir.filePath("mesh.ply"))},{"texture_uses_roi_flags",false}};
    }
    check(run.dir.mkpath("pending"), "Cannot create staging directory");
    if(masks)run.report["mask_scene_texture_input"]=maskSceneEvidence("texture-input");
    QStringList texture{"dense.mvs","-m","mesh.ply","-o","pending/master.mvs",
        "--export-type","obj","--close-holes","0","--decimate","1","--max-texture-size","4096","--max-threads","6",
        "--global-seam-leveling","1","--local-seam-leveling","1"};
    if(masks)texture<<"--ignore-mask-label"<<"0";
    run.execute("texture","TextureMesh",texture);
    if(masks)run.report["mask_texturing"]=QJsonObject{{"status","executed"},{"ignore_label",0},{"source","Explicit image maskName persisted in dense.mvs; patched fail-closed TextureMesh"},
        {"rgb_modified",false},{"device","cpu"},{"black_color_is_valid",true}};
    publishOpaqueMaterial(run);
    run.checkpoint("texture");
    QStringList validate{"--background","--factory-startup","--disable-autoexec","--offline-mode","--threads","4",
        "--python-exit-code","1","--python",QCoreApplication::applicationDirPath()+"/check_master.py",
        "--",run.dir.filePath("pending/master.obj")};
    if (readJson(shared.filePath("report.json"))["fixture"].toString() == "Buddha-v1.0")
        validate << "--buddha-images" << shared.filePath("images");
    run.execute("validate","blender",validate);
    const auto validation = readJson(run.dir.filePath("pending/validation.json"));
    check(validation["status"].toString() == "passed", "Master validation did not complete");
    run.report["validation"] = validation;
    QJsonObject artifacts;
    QDir master(run.dir.filePath("pending"));
    QDirIterator files(master.absolutePath(),QDir::Files,QDirIterator::Subdirectories);
    while (files.hasNext()) {
        const auto path = files.next();
        artifacts[master.relativeFilePath(path)] = sha256(path);
    }
    run.report["artifact_sha256"] = artifacts;
    check(run.dir.rename("pending","master"), "Cannot publish master directory");
    run.report["master"] = "master/master.obj";
}
