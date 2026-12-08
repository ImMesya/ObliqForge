#include "pipeline.h"
#include "photo_mask_warp.h"
#include <QtSql>
#include <QtEndian>
#include <cmath>

static QJsonObject auditKeypointMasks(const QString &database,const QDir &masks,const QJsonObject &expected) {
    const auto connection="mask-keypoints-"+QUuid::createUuid().toString();QJsonArray images;qint64 total=0;
    try {
        {auto db=QSqlDatabase::addDatabase("QSQLITE",connection);db.setDatabaseName(database);db.setConnectOptions("QSQLITE_OPEN_READONLY");
        check(db.open(),"MASK_KEYPOINT_DATABASE_READ_FAILED");QSqlQuery query(db);
        check(query.exec("SELECT images.name,keypoints.rows,keypoints.cols,keypoints.data FROM images JOIN keypoints USING(image_id) ORDER BY images.name"),"MASK_KEYPOINT_QUERY_FAILED");
        while(query.next()) {const auto name=query.value(0).toString(),file=masks.filePath(name+".png");
            check(expected.contains(name+".png")&&sha256(file)==expected[name+".png"],"MASK_FEATURE_INPUT_CHANGED");
            const QImage mask(file);check(!mask.isNull(),"MASK_FEATURE_DECODE_FAILED");
            const auto rows=query.value(1).toLongLong(),columns=query.value(2).toLongLong();const auto data=query.value(3).toByteArray();
            check(rows>=0&&rows<=1000000&&(columns==2||columns==4||columns==6)&&data.size()==rows*columns*4,"MASK_KEYPOINT_LAYOUT_INVALID");
            qint64 outside=0;
            for(qint64 i=0;i<rows;++i) {float x,y;quint32 a=qFromLittleEndian<quint32>(data.constData()+i*columns*4),b=qFromLittleEndian<quint32>(data.constData()+i*columns*4+4);memcpy(&x,&a,4);memcpy(&y,&b,4);
                check(std::isfinite(x)&&std::isfinite(y),"MASK_KEYPOINT_NONFINITE");const int u=int(x),v=int(y);
                if(u<0||v<0||u>=mask.width()||v>=mask.height()||qGray(mask.pixel(u,v))==0)++outside;
            }
            images.append(QJsonObject{{"name",name},{"keypoints",rows},{"excluded_centers",outside}});total+=rows;
            if(outside)throw PipelineFailure("MASK_FEATURE_LEAK","Saved keypoint centers intersect excluded pixels");
        }
        check(images.size()==expected.size(),"MASK_FEATURE_IMAGES_INCOMPLETE");db.close();}
        QSqlDatabase::removeDatabase(connection);
    }catch(...){QSqlDatabase::removeDatabase(connection);throw;}
    return {{"status","passed"},{"coordinate_rule","Pinned COLMAP int(x),int(y) on original raw pixels"},{"descriptor_support_exclusion",false},
        {"total_keypoints",total},{"excluded_centers",0},{"images",images}};
}

static quint64 readCount(const QString &fileName) {
    QFile file(fileName);
    check(file.open(QIODevice::ReadOnly), "Missing sparse model: " + fileName);
    QDataStream in(&file);
    in.setByteOrder(QDataStream::LittleEndian);
    quint64 n = 0;
    in >> n;
    check(in.status() == QDataStream::Ok, "Truncated COLMAP model: " + fileName);
    return n;
}
static QJsonObject inputPhotos(const QDir &photos, const QDir &work, bool buddha) {
    QJsonObject hashes, expected;
    if (buddha) {
        auto fixture = readJson(QCoreApplication::applicationDirPath() + "/fixture-buddha.json");
        for (const auto &item : fixture["images"].toArray()) {
            const auto data = item.toObject();
            expected[data["name"].toString()] = data["sha256"];
        }
    }
    for (const auto &f : photos.entryInfoList({"*.jpg","*.jpeg","*.png"}, QDir::Files | QDir::NoSymLinks, QDir::Name)) {
        const auto copy = work.filePath("images/" + f.fileName());
        if (QFileInfo::exists(copy)) check(sha256(copy) == sha256(f.absoluteFilePath()), "Changed staged photo");
        else check(QFile::copy(f.absoluteFilePath(), copy), "Photo import failed: " + f.fileName());
        hashes[f.fileName()] = sha256(copy);
    }
    check(hashes.size() >= 3, "At least three input images required");
    if (buddha) check(expected.size() == 67 && expected == hashes, "Buddha fixture identity mismatch");
    return hashes;
}
void prepare(Run &run, const QDir &photos, bool buddha,const QJsonObject &photoMasks) {
    for (const QString dir : {"images","sparse","undistorted"})
        check(run.dir.mkpath(dir), "Cannot create " + dir);
    const auto inputs = inputPhotos(photos, run.dir, buddha);
    writeJson(run.dir.filePath("photos.json"), inputs);
    run.report["input_images"] = inputs.size();
    run.report["fixture"] = buddha ? "Buddha-v1.0" : "custom";
    run.report["candidate_pairs"] = qint64(inputs.size()) * (inputs.size()-1) / 2;
    const QStringList db{"--database_path",run.dir.filePath("sfm.db")};
    const QStringList images{"--image_path",run.dir.filePath("images")};
    QStringList maskArguments;
    if(!photoMasks.isEmpty()) {
        const auto files=photoMasks["files"].toObject();check(files.size()==inputs.size(),"MASK_INPUT_COUNT_MISMATCH");
        for(auto it=inputs.begin();it!=inputs.end();++it)check(files.contains(it.key()+".png")&&sha256(photoMasks["directory"].toString()+"/"+it.key()+".png")==files[it.key()+".png"],"MASK_FEATURE_INPUT_MISSING_OR_CHANGED");
        maskArguments<<"--ImageReader.mask_path"<<photoMasks["directory"].toString();
        auto summary=photoMasks;summary.remove("files");summary.remove("directory");run.report["photo_masks"]=summary;
    }else check(run.profile["adapter"]!="colmap-3.12.6_openmvs-2.4.0-boost/4","MASK_PREPARE_CONTEXT_REQUIRED");
    const auto siftLog = run.execute("sift","colmap",QStringList{"feature_extractor"} + db + images +
        QStringList{"--SiftExtraction.use_gpu","0","--SiftExtraction.num_threads","6","--SiftExtraction.max_image_size","1600"}+maskArguments);
    check(QFileInfo(run.dir.filePath("sfm.db")).size() > 0, "Missing feature database");
    if(!photoMasks.isEmpty()) {
        const auto audit=auditKeypointMasks(run.dir.filePath("sfm.db"),QDir(photoMasks["directory"].toString()),photoMasks["files"].toObject());
        writeJson(run.dir.filePath("mask-keypoints.json"),audit);auto summary=audit;summary.remove("images");
        summary["report_file"]="mask-keypoints.json";summary["report_sha256"]=sha256(run.dir.filePath("mask-keypoints.json"));run.report["mask_keypoints"]=summary;
    }
    // Read the pinned extractor's completed per-image counts, without opening or changing COLMAP's database.
    QFile features(siftLog);
    check(features.open(QIODevice::ReadOnly),"Missing feature-extraction diagnostics");
    QRegularExpression featureCount("Features:\\s+([0-9]+)\\s*$");
    qint64 totalFeatures=0;
    int reportedImages=0, emptyImages=0;
    while (!features.atEnd()) {
        const auto match=featureCount.match(QString::fromLocal8Bit(features.readLine()));
        if (!match.hasMatch()) continue;
        const auto count=match.captured(1).toLongLong();
        ++reportedImages;totalFeatures+=count;if(count==0)++emptyImages;
    }
    run.report["feature_counts"]=QJsonObject{{"source","Pinned COLMAP feature_extractor per-image log"},
        {"reported_images",reportedImages},{"input_images",inputs.size()},{"empty_images",emptyImages},
        {"total_features",totalFeatures},{"complete",reportedImages==inputs.size()}};
    if (reportedImages==inputs.size() && totalFeatures==0) {
        run.report["failure"]=QJsonObject{{"code",photoMasks.isEmpty()?"NO_FEATURES":"MASK_NO_FEATURES"},
            {"message","All imported images have zero extracted SIFT features; matching was not started."}};
        run.save();
        throw PipelineFailure(photoMasks.isEmpty()?"NO_FEATURES":"MASK_NO_FEATURES","All imported images have zero usable SIFT features; masks were not disabled and matching was not started.");
    }
    run.save();
    run.checkpoint("sift");
    run.execute("matching","colmap",QStringList{"exhaustive_matcher"} + db +
        QStringList{"--SiftMatching.use_gpu","0","--SiftMatching.num_threads","6"});
    run.checkpoint("matching");
    run.execute("mapper","colmap",QStringList{"mapper"} + db + images +
        QStringList{"--output_path",run.dir.filePath("sparse"),"--Mapper.num_threads","6","--random_seed","0"});
    QJsonArray components;
    QString selected;
    quint64 count = 0;
    const QDir sparse(run.dir.filePath("sparse"));
    for (const auto &model : sparse.entryInfoList(QDir::Dirs | QDir::NoDotAndDotDot, QDir::Name)) {
        QDir component(model.absoluteFilePath());
        const auto n = readCount(component.filePath("images.bin"));
        const auto points = readCount(component.filePath("points3D.bin"));
        components.append(QJsonObject{{"component",model.fileName()},{"images",qint64(n)},{"points",qint64(points)}});
        if (points && n > count && n <= quint64(inputs.size())) {
            selected = model.fileName();
            count = n;
        }
    }
    run.report["components"] = components;
    run.report["selected_component"] = selected;
    run.report["registered_images"] = qint64(count);
    run.save();
    check(count >= (buddha ? 54u : 3u), QString("Insufficient registered cameras: %1 of %2 images, %3 required. "
        "Add overlapping photographs or use the reference-view method for named object views.")
        .arg(count).arg(inputs.size()).arg(buddha?54:3));
    run.checkpoint("mapper");
    run.execute("undistort","colmap",QStringList{"image_undistorter","--input_path",sparse.filePath(selected)} +
        images + QStringList{"--output_path",run.dir.filePath("undistorted"),"--output_type","COLMAP","--max_image_size","1600"});
    if(!photoMasks.isEmpty()) {
        const auto maskDir=run.dir.filePath("undistorted/masks");
        if(run.reused("undistort")) {
            const auto expected=readJson(run.dir.filePath("undistorted-files.json"));
            check(!expected.isEmpty(),"MASK_REUSED_MANIFEST_MISSING");
            for(auto it=expected.begin();it!=expected.end();++it)check(sha256(run.dir.filePath("undistorted/"+it.key()))==it.value(),"MASK_REUSED_UNDISTORT_CHANGED");
            check(run.report["mask_warp"].toObject()["status"]=="passed","MASK_REUSED_WARP_MISSING");
        }else run.report["mask_warp"]=warpPhotoMaskWorkspace(QDir(sparse.filePath(selected)),QDir(run.dir.filePath("undistorted")),QDir(photoMasks["directory"].toString()),QDir(maskDir));
    }
    QJsonObject files;
    const QDir dense(run.dir.filePath("undistorted"));
    QDirIterator iterator(dense.absolutePath(), QDir::Files, QDirIterator::Subdirectories);
    while (iterator.hasNext()) {
        const auto path = iterator.next();
        files[dense.relativeFilePath(path)] = sha256(path);
    }
    check(files.contains("sparse/images.bin") && files.contains("sparse/cameras.bin") &&
          files.contains("sparse/points3D.bin"), "Incomplete undistorted model");
    writeJson(run.dir.filePath("undistorted-files.json"), files);
    run.report["input_fingerprint"] = sha256(run.dir.filePath("undistorted-files.json"));
    run.checkpoint("undistort");
}
