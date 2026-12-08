#include "../src/runtime/lod_job.h"
#include "../src/runtime/asset_job.h"

int main(int argc,char **argv) {
    QCoreApplication app(argc,argv);
    try {
        check(app.arguments().size()==2,"Usage: lod-contract3b1-test NEW_DIRECTORY");
        const auto root=QFileInfo(app.arguments()[1]).absoluteFilePath();
        check(!QFileInfo::exists(root)&&QDir().mkpath(root),"New test directory required");QJsonArray checks;
        auto pass=[&](const QString &name){checks.append(QJsonObject{{"name",name},{"passed",true}});};
        const QJsonObject original{{"resolution",1024},{"padding_px",10},{"uv_profile","smart66-concave-v2"},{"shading_policy","preserve"}};
        check(normalizeAssetParameters("unwrap_uv",original,true)==original,"Legacy UV normalized identity changed");pass("legacy_uv_identity");
        auto clear=original;clear["uv_profile"]="smart66-clearance-v1";clear["required_padding_px"]=10;clear["bake_dilation_px"]=10;clear["packing_guard_px"]=1;
        const auto norm=normalizeAssetParameters("unwrap_uv",clear,true);check(norm==clear,"Clearance contract differs");
        auto alias=clear;alias.remove("padding_px");check(normalizeAssetParameters("unwrap_uv",alias,true)==clear,"Required padding alias differs");pass("three_distinct_padding_values");
        auto guard=clear;guard["packing_guard_px"]=2;guard=normalizeAssetParameters("unwrap_uv",guard,true);
        check(guard["padding_px"]==10&&guard["bake_dilation_px"]==10&&jsonHash(guard)!=jsonHash(clear),"Guard changed requirement or reused UV identity");pass("guard_identity_not_threshold");
        auto rejectUv=[&](QString name,QJsonObject p){bool failed=false;try{normalizeAssetParameters("unwrap_uv",p,true);}catch(...){failed=true;}check(failed,"Accepted invalid UV: "+name);pass(name);};
        auto p=clear;p["padding_px"]=8;rejectUv("conflicting_required_alias",p);
        p=clear;p["packing_guard_px"]=17;rejectUv("excessive_guard",p);
        p=clear;p["bake_dilation_px"]=11;rejectUv("dilation_exceeds_required",p);
        p=clear;p["shading_policy"]="smooth";rejectUv("source_normals_must_be_preserved",p);
        p=original;p["packing_guard_px"]=1;rejectUv("legacy_guard_rejected",p);
        QJsonObject ref{{"artifact_id","cceec07f-2d1f-4559-ac32-ba28d5921d8a"},{"manifest_sha256",QString(64,'a')}};
        QJsonObject level{{"index",1},{"target_triangles",9000},{"texture_resolution",1024},{"source_geometry",ref},{"uv",QJsonObject{{"uv_profile","smart66-clearance-v1"},{"required_padding_px",10},{"bake_dilation_px",10},{"packing_guard_px",1}}}};
        QJsonObject base{{"levels",QJsonArray{level}}};const auto result=normalizeLodParameters(base,35812);
        check(result["levels"].toArray()[0].toObject()["source_geometry"]==ref,"Reference changed");pass("geometry_reference_retained");
        auto rejectLod=[&](QString name,QJsonObject item){bool failed=false;try{normalizeLodParameters({{"levels",QJsonArray{item}}},35812);}catch(...){failed=true;}check(failed,"Accepted invalid LOD: "+name);pass(name);};
        p=level;p["reuse_export"]=ref;rejectLod("exclusive_reference_modes",p);
        p=level;p.remove("source_geometry");p["reuse_export"]=ref;rejectLod("reuse_export_uv_change",p);
        p=level;auto broken=ref;broken["manifest_sha256"]="wrong";p["source_geometry"]=broken;rejectLod("reference_sha_required",p);
        p=level;broken=ref;broken["path"]="untrusted";p["source_geometry"]=broken;rejectLod("reference_unknown_fields",p);
        writeJson(root+"/report.json",{{"state","passed"},{"scope","Actual native typed3B.1 normalization and UV identity, not backend geometry qualification"},{"checks",checks}});
        QTextStream(stdout)<<root+"/report.json\n";return 0;
    }catch(const std::exception &e){QTextStream(stderr)<<e.what()<<'\n';return 1;}
}
