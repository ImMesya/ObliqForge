#include "../src/qualification/roi_scene.h"
#include "../src/qualification/profiles.h"
#include <QtCore>
#include <QtEndian>
#include <array>
#include <bit>
#include <functional>
#include <limits>
#include <stdexcept>

namespace {
void expect(bool value, const QString &message) {
    if (!value) throw std::runtime_error(message.toStdString());
}
QString hash(const QString &path) {
    QFile file(path);
    expect(file.open(QIODevice::ReadOnly), "Cannot read test input");
    QCryptographicHash digest(QCryptographicHash::Sha256);
    expect(digest.addData(&file), "Cannot hash test input");
    return QString::fromLatin1(digest.result().toHex());
}
void save(const QString &path, const QByteArray &bytes) {
    QFile file(path);
    expect(file.open(QIODevice::WriteOnly|QIODevice::NewOnly) && file.write(bytes) == bytes.size(), "Cannot write fresh test fixture");
}
void report(const QString &path, const QJsonObject &object) {
    QSaveFile file(path);
    const auto bytes = QJsonDocument(object).toJson();
    expect(file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size() && file.commit(), "Cannot persist ROI test report");
}
struct Fixture {
    QByteArray data;
    qsizetype imagePlatformOffset = 0;
    void u32(quint32 value) { std::array<uchar,4> bytes{}; qToLittleEndian(value,bytes.data()); data.append(reinterpret_cast<const char *>(bytes.data()),4); }
    void u64(quint64 value) { std::array<uchar,8> bytes{}; qToLittleEndian(value,bytes.data()); data.append(reinterpret_cast<const char *>(bytes.data()),8); }
    void f64(double value) { u64(std::bit_cast<quint64>(value)); }
    void f32(float value) { u32(std::bit_cast<quint32>(value)); }
    void string(const QByteArray &value) { u64(quint64(value.size())); data.append(value); }
    void identity(int dimension) { for(int i=0; i<dimension*dimension; ++i) f64(i%(dimension+1)==0 ? 1.0 : 0.0); }
    void views() { u64(2); for(quint32 i=0;i<2;++i) {u32(i);f32(0);} }
    Fixture() {
        data.append("MVSI",4);u32(7);u32(0);
        u64(1);string("test platform");u64(1);
        string("camera");string("RGB");u32(64);u32(64);identity(3);identity(3);f64(0);f64(0);f64(0);
        u64(2);for(int i=0;i<2;++i) {identity(3);f64(i);f64(0);f64(0);}
        u64(2);
        for(quint32 i=0;i<2;++i) {
            string(i==0?"a.png":"b.png");string("");
            if(i==0) imagePlatformOffset=data.size();
            u32(0);u32(0);u32(i);u32(i);f32(0);f32(0);f32(0);
            u64(1);u32(1-i);u32(1);f32(1);f32(0);f32(1);f32(1);
        }
        u64(1);f32(0);f32(0);f32(1);views();
        u64(1);f32(0);f32(0);f32(1);u64(1);data.append(QByteArray::fromHex("123456"));
        u64(1);for(int i=0;i<6;++i) f32(i==5?1.f:0.f);views();
        u64(1);f32(0);f32(0);f32(1);u64(1);data.append(QByteArray::fromHex("ABCDEF"));
        identity(4);identity(3);for(int i=0;i<6;++i) f64(0);
    }
};
void replaceU32(QByteArray &bytes, qsizetype offset, quint32 value) { qToLittleEndian(value,reinterpret_cast<uchar *>(bytes.data()+offset)); }
void replaceU64(QByteArray &bytes, qsizetype offset, quint64 value) { qToLittleEndian(value,reinterpret_cast<uchar *>(bytes.data()+offset)); }
void replaceDouble(QByteArray &bytes, qsizetype offset, double value) { replaceU64(bytes,offset,std::bit_cast<quint64>(value)); }
}

int main(int argc, char **argv) {
    QCoreApplication app(argc,argv);
    QString output;
    bool outputCreated = false;
    QStringList unbounded, bounded;
    QJsonObject result{{"state","running"},{"scope","Strict pinned ROI parsing and rejection; no engine execution"}};
    QJsonArray cases;
    try {
        const auto args=app.arguments();
        for(int i=1;i<args.size();++i) {
            const auto option=args[i];
            expect(i+1<args.size(),"Missing test option value");
            const auto value=args[++i];
            if(option=="--output") output=value;
            else if(option=="--unbounded") unbounded.append(value);
            else if(option=="--bounded") bounded.append(value);
            else throw std::runtime_error("Unknown ROI test option");
        }
        if(output.isEmpty()) output=QDir::current().filePath("roi-tests/"+QUuid::createUuid().toString(QUuid::WithoutBraces));
        output=QFileInfo(output).absoluteFilePath();
        expect(!QFileInfo::exists(output)&&QDir().mkpath(output),"ROI test output must be new");
        outputCreated = true;
        result["output"]=output;
        const auto record=[&](const QString &name,const QJsonObject &evidence) {
            cases.append(QJsonObject{{"name",name},{"state","passed"},{"evidence",evidence}});
            result["cases"]=cases;report(output+"/report.json",result);
        };
        const auto rejects=[&](const QString &name,const QByteArray &bytes,bool requireDisabled=false) {
            const auto path=output+"/"+name+".mvs";save(path,bytes);
            QString error;
            try {if(requireDisabled) requireUnboundedScene(path);else inspectRoiScene(path);}
            catch(const std::exception &e) {error=QString::fromUtf8(e.what());}
            expect(!error.isEmpty(),"Malformed/unsupported scene was accepted: "+name);
            record(name,{{"path",path},{"error",error}});
        };
        const auto invalidProfile=[&](const QString &name,const QJsonObject &profile) {
            QString error;
            try {profileIdentity(profile);}catch(const std::exception &e){error=QString::fromUtf8(e.what());}
            expect(!error.isEmpty(),"Unsupported profile was accepted: "+name);
            record(name,{{"error",error}});
        };
        for(const QString device:{"cpu","cuda"}) {
            QJsonObject profile{{"adapter","colmap-3.12.6_openmvs-2.4.0-boost/3"},
                {"cuda_capable",device=="cuda"},{"profile_id",device+"-roi-off-v1"},
                {"profile_version",1},{"roi_policy","disabled"}};
            profile["effective_roi_parameters"]=QJsonObject{
                {"DensifyPointCloud",QJsonObject{{"estimate-roi",0},{"crop-to-roi",0}}},
                {"ReconstructMesh",QJsonObject{{"crop-to-roi",0},{"integrate-only-roi",0}}}};
            const auto identity=profileIdentity(profile);
            const auto densify=roiArguments(profile,"DensifyPointCloud");
            const auto mesh=roiArguments(profile,"ReconstructMesh");
            const int estimate=densify.indexOf("--estimate-roi"),denseCrop=densify.indexOf("--crop-to-roi");
            const int meshCrop=mesh.indexOf("--crop-to-roi"),integrate=mesh.indexOf("--integrate-only-roi");
            expect(roiDisabled(profile)&&identity["device"]==device,"New profile identity changed");
            expect(densify.size()==4&&densify.count("--estimate-roi")==1&&densify.count("--crop-to-roi")==1&&
                   estimate+1<densify.size()&&denseCrop+1<densify.size()&&densify[estimate+1]=="0"&&densify[denseCrop+1]=="0",
                   "Densify must explicitly disable estimation and cropping");
            expect(mesh.size()==4&&mesh.count("--crop-to-roi")==1&&mesh.count("--integrate-only-roi")==1&&
                   meshCrop+1<mesh.size()&&integrate+1<mesh.size()&&mesh[meshCrop+1]=="0"&&mesh[integrate+1]=="0",
                   "Mesh must explicitly disable cropping and ROI-only integration");
            expect(roiArguments(profile,"TextureMesh").isEmpty()&&roiArguments(profile,"InterfaceCOLMAP").isEmpty(),
                   "ROI flags leaked to executables that do not support them");
            record(device+"_explicit_profile_contract",{{"identity",identity},
                {"densify_args",QJsonArray::fromStringList(densify)},{"mesh_args",QJsonArray::fromStringList(mesh)}});
            auto bad=profile;bad["roi_policy"]="automatic";invalidProfile(device+"_unknown_roi",bad);
            bad=profile;bad["profile_id"]="another-profile";invalidProfile(device+"_wrong_profile_id",bad);
            bad=profile;bad["profile_version"]=2;invalidProfile(device+"_wrong_profile_version",bad);
            bad=profile;auto options=bad["effective_roi_parameters"].toObject();
            options["ReconstructMesh"]=QJsonObject{{"crop-to-roi",1},{"integrate-only-roi",0}};
            bad["effective_roi_parameters"]=options;invalidProfile(device+"_enabled_crop_rejected",bad);
            const QJsonObject legacy{{"adapter","colmap-3.12.6_openmvs-2.4.0-boost/2"},{"cuda_capable",device=="cuda"}};
            expect(!roiDisabled(legacy)&&roiArguments(legacy,"DensifyPointCloud").isEmpty()&&
                   roiArguments(legacy,"ReconstructMesh").isEmpty(),"Legacy arguments changed");
            record(device+"_legacy_preserved",{{"identity",profileIdentity(legacy)}});
            for(const QString injected:{".injected.cfg","scene.obb","obliqforge-empty.conf"}) {
                const auto directory=output+"/"+device+"-prelaunch-"+injected;
                expect(QDir().mkpath(directory),"Cannot create prelaunch test directory");
                const auto profilePath=directory+"/profile.json";
                save(profilePath,QJsonDocument(profile).toJson());
                save(directory+"/"+injected,"crop-roi-file = unexpected.obb\n");
                Run run(directory,profilePath,"dense");
                bool launched=false;
                run.processExecutor=[&](const QString &,const QStringList &,const QString &,
                    const QProcessEnvironment &,const QString &,qint64)->ProcessResult {
                    launched=true;
                    throw std::runtime_error("Prelaunch guard unexpectedly reached a backend executor");
                };
                QString error;
                try {run.execute("mvs-import","InterfaceCOLMAP",{});}
                catch(const std::exception &e) {error=QString::fromUtf8(e.what());run.finish("failed",error);}
                expect(!launched&&!error.isEmpty()&&
                    (error.contains("UNTRUSTED_DENSE_STATE")||error.contains("Controlled backend configuration changed")),
                    "Injected configuration was not rejected before backend execution");
                record(device+"_prelaunch_reject_"+injected,{{"error",error},{"backend_executor_called",launched},
                    {"report",directory+"/report.json"}});
            }
        }
        const Fixture fixture;
        const auto fresh=output+"/canonical.mvs";save(fresh,fixture.data);
        const auto valid=inspectRoiScene(fresh);requireUnboundedScene(fresh);
        expect(valid["images"].toInt()==2&&valid["points"].toInt()==1&&valid["lines"].toInt()==1,"Incorrect array traversal");
        record("canonical_all_variable_sections",valid);
        auto modified=fixture.data;
        for(int axis=0;axis<3;++axis) {
            replaceDouble(modified,modified.size()-48+axis*8,-1);
            replaceDouble(modified,modified.size()-24+axis*8,1);
        }
        const auto boundedFixture=output+"/bounded.mvs";save(boundedFixture,modified);
        expect(inspectRoiScene(boundedFixture)["bounded"].toBool(),"Bounded fixture was not recognized");
        rejects("bounded_policy_rejected",modified,true);
        rejects("bounded_with_appended_zero_footer",modified+QByteArray(120,0));
        rejects("canonical_with_appended_zero_footer",fixture.data+QByteArray(120,0));
        rejects("truncated_obb",fixture.data.left(fixture.data.size()-1));
        rejects("truncated_header",fixture.data.left(7));
        modified=fixture.data;replaceU32(modified,4,8);rejects("unknown_version",modified);
        modified=fixture.data;modified.replace(0,4,QByteArray("MVS\0",4));rejects("native_archive",modified);
        modified=fixture.data;replaceU32(modified,8,1);rejects("reserved_header",modified);
        modified=fixture.data;replaceU64(modified,12,std::numeric_limits<quint64>::max());rejects("overflow_array_count",modified);
        modified=fixture.data;replaceU32(modified,fixture.imagePlatformOffset,19);rejects("unknown_platform",modified);
        modified=fixture.data;replaceDouble(modified,modified.size()-24,std::numeric_limits<double>::quiet_NaN());rejects("nonfinite_obb",modified);
        modified=fixture.data;replaceDouble(modified,modified.size()-24,1);rejects("degenerate_noncanonical_obb",modified,true);
        modified=fixture.data;replaceDouble(modified,modified.size()-120,2);rejects("nonidentity_unbounded_obb",modified,true);
        for(const auto &path:unbounded) {
            const auto before=hash(path);const auto value=inspectRoiScene(path);requireUnboundedScene(path);
            expect(hash(path)==before,"Historical input changed");
            record("actual_unbounded",{{"path",QFileInfo(path).absoluteFilePath()},{"inspection",value},{"unchanged_sha256",before}});
        }
        for(const auto &path:bounded) {
            const auto before=hash(path);const auto value=inspectRoiScene(path);
            expect(value["bounded"].toBool(),"Historical ROI was not recognized");
            QString error;try{requireUnboundedScene(path);}catch(const std::exception&e){error=QString::fromUtf8(e.what());}
            expect(!error.isEmpty()&&hash(path)==before,"Historical bounded scene was accepted or changed");
            record("actual_bounded_rejected",{{"path",QFileInfo(path).absoluteFilePath()},{"inspection",value},{"error",error},{"unchanged_sha256",before}});
            QFile source(path);expect(source.open(QIODevice::ReadOnly),"Cannot read bounded historical fixture");
            rejects("actual_bounded_appended_footer_"+QString::number(cases.size()),source.readAll()+QByteArray(120,0));
            expect(hash(path)==before,"Historical bounded input changed after copy test");
        }
        result["state"]="passed";result["cases"]=cases;report(output+"/report.json",result);
        qInfo().noquote()<<output+"/report.json";
        return 0;
    } catch(const std::exception &e) {
        result["state"]="failed";result["error"]=QString::fromUtf8(e.what());result["cases"]=cases;
        if(outputCreated) {
            try {report(output+"/report.json",result);}catch(...){}
        }
        qCritical()<<e.what();return 1;
    }
}
