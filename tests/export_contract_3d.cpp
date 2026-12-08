#include "../src/runtime/export_job.h"
#include "../src/runtime/asset_job.h"

int main(int argc,char **argv) {
    QCoreApplication app(argc,argv);QJsonArray cases;
    try {
        check(app.arguments().size()==2,"Usage: export-contract-test NEW_DIRECTORY");const auto root=QFileInfo(app.arguments()[1]).absoluteFilePath();
        check(!QFileInfo::exists(root)&&QDir().mkpath(root),"New test directory required");
        auto pass=[&](const QString &name){cases.append(QJsonObject{{"case",name},{"status","passed"}});};
        const QJsonObject sparse{{"obj","viewer/model.obj"},{"materials",QJsonArray{QJsonObject{{"name","material_000"},{"color","viewer/color.png"}}}}};
        const auto prefixed=prefixFbxDisplay(sparse,"LOD2/");
        check(prefixed.keys()==sparse.keys()&&!prefixed.contains("native_wire")&&!prefixed.contains("tangents")&&!prefixed.contains("material"),"Prefix inserted absent display properties");
        const auto material=prefixed["materials"].toArray()[0].toObject();
        check(material.keys()==sparse["materials"].toArray()[0].toObject().keys()&&material["color"]=="LOD2/viewer/color.png"&&prefixed["obj"]=="LOD2/viewer/model.obj","Sparse material prefix changed structure");
        check(sparse["obj"]=="viewer/model.obj","Prefix mutated source descriptor");pass("sparse_display_prefix_preserves_absent_keys");
        const QJsonObject optional{{"obj","model.obj"},{"tangents","basis.bin"},{"native_wire",QJsonObject{{"path","wire.bin"},{"vertices",7}}},{"material",QJsonObject{{"normal","normal.png"},{"roughness",.8}}}};
        const auto expanded=prefixFbxDisplay(optional,"LOD0/");
        check(expanded["tangents"]=="LOD0/basis.bin"&&expanded["native_wire"].toObject()["path"]=="LOD0/wire.bin"&&expanded["native_wire"].toObject()["vertices"]==7&&expanded["material"].toObject()["normal"]=="LOD0/normal.png"&&!expanded["material"].toObject().contains("color"),"Optional display prefix changed fields");pass("present_optional_display_paths_are_prefixed");
        QJsonObject base{{"format","fbx"},{"export_profile","fbx-static-interchange-v1"},{"units",QJsonObject{{"mode","source_units_unknown"},{"acknowledge",true}}},{"source_axes","z_up_y_forward"},{"uniform_scale",1}};
        check(normalizeAssetParameters("export_asset",base)==base,"Typed FBX normalization changed");pass("explicit_unknown_units");
        auto declared=base;declared["units"]=QJsonObject{{"mode","user_declared_units"},{"meters_per_source_unit",.01}};
        check(normalizeFbxParameters(declared)==declared,"Declared unit value changed");check(jsonHash(base)!=jsonHash(declared),"Units did not change export identity");pass("declared_units_identity");
        auto changed=base;changed["export_profile"]="fbx-unreal-static-v1";check(jsonHash(normalizeFbxParameters(changed))!=jsonHash(base),"Profile identity unchanged");pass("profile_identity");
        auto reject=[&](const QString &name,const QJsonObject &value){bool failed=false;try{normalizeAssetParameters("export_asset",value);}catch(const std::exception &){failed=true;}check(failed,"Accepted invalid export: "+name);pass(name);};
        changed=base;changed["units"]=QJsonObject{{"mode","source_units_unknown"},{"acknowledge",false}};reject("unknown_unacknowledged",changed);
        changed=base;changed.remove("units");reject("units_omitted",changed);
        changed=base;changed["source_axes"]="auto";reject("automatic_physical_up_forbidden",changed);
        changed=base;changed["uniform_scale"]=-1;reject("negative_uniform_scale",changed);
        changed=base;changed["uniform_scale"]=0;reject("zero_uniform_scale",changed);
        changed=base;changed["uniform_scale"]=QJsonArray{1,2,3};reject("nonuniform_scale",changed);
        changed=base;changed["matrix"]=QJsonArray{};reject("affine_or_shear",changed);
        changed=base;changed["export_profile"]="unknown";reject("unknown_profile",changed);
        changed=base;changed["python"]="bad";reject("no_public_python",changed);
        changed=base;changed["executable"]="bad.exe";reject("no_public_executable",changed);
        changed=declared;changed["units"]=QJsonObject{{"mode","user_declared_units"},{"meters_per_source_unit",0}};reject("declared_units_zero",changed);
        changed=declared;changed["units"]=QJsonObject{{"mode","measured"},{"meters_per_source_unit",1}};reject("invented_measurement",changed);
        for(const QString format:{"glb","obj","both","blend","all"}) {
            const QJsonObject old{{"format",format},{"allow_unknown_scale",true},{"scale",1},{"roughness",.8},{"metallic",0}};
            check(normalizeAssetParameters("export_asset",old)==old,"Legacy export normalization changed");pass("legacy_"+format);
        }
        writeJson(root+"/report.json",{{"state","passed"},{"cases",cases},{"scope","Production typed FBX parameters and unchanged legacy export identity; geometry/import qualified separately"}});return 0;
    }catch(const std::exception &e){QTextStream(stderr)<<e.what()<<'\n';return 1;}
}
