#include "../src/runtime/lod_job.h"
#include "../src/runtime/asset_job.h"

int main(int argc,char **argv) {
    QCoreApplication app(argc,argv);
    try {
        check(app.arguments().size()==2,"Usage: lod-contract-test NEW_DIRECTORY");
        const auto root=QFileInfo(app.arguments()[1]).absoluteFilePath();
        check(!QFileInfo::exists(root)&&QDir().mkpath(root),"New test directory required");
        QJsonObject base{{"levels",QJsonArray{QJsonObject{{"index",1},{"target_triangles",18000},{"texture_resolution",2048}},
            QJsonObject{{"index",2},{"target_triangles",9000},{"texture_resolution",1024}},
            QJsonObject{{"index",3},{"target_triangles",4500},{"texture_resolution",1024}}}}};
        const auto valid=normalizeLodParameters(base,35812);
        check(valid["strategy"]=="independent_rebake"&&valid["shading_policy"]=="smooth","Wrong route defaults");
        check(valid["uv"].toObject()["padding_px"]==8,"Wrong padding");
        auto overridden=base;auto individual=base["levels"].toArray();auto second=individual[1].toObject();
        second["uv"]=QJsonObject{{"uv_profile","smart66-concave-v2"}};individual.replace(1,second);overridden["levels"]=individual;
        const auto normalizedIndividual=normalizeLodParameters(overridden,35812)["levels"].toArray();
        check(!normalizedIndividual[0].toObject().contains("uv")&&!normalizedIndividual[2].toObject().contains("uv")&&
            normalizedIndividual[1].toObject()["uv"].toObject()["uv_profile"]=="smart66-concave-v2","Per-level UV override invalidates unrelated levels");
        QJsonArray cases{QJsonObject{{"name","main_profile"},{"passed",true}}};
        auto reject=[&](const QString &name,QJsonObject p) {
            bool rejected=false;try{normalizeLodParameters(p,35812);}catch(...){rejected=true;}
            check(rejected,"Accepted invalid LOD contract: "+name);cases.append(QJsonObject{{"name",name},{"passed",true}});
        };
        auto p=base;p["levels"]=QJsonArray{};reject("empty_set",p);
        p=base;p["extra"]=true;reject("unknown_key",p);
        p=base;p["strategy"]="cascade";reject("cascade",p);
        p=base;p["shading_policy"]="flat";reject("different_shading",p);
        for(const auto &test:QJsonArray{QJsonObject{{"index",2},{"target_triangles",9000},{"texture_resolution",1024}},
                QJsonObject{{"index",1},{"target_triangles",35812},{"texture_resolution",1024}},
                QJsonObject{{"index",1},{"target_triangles",9000},{"texture_resolution",8192}},
                QJsonObject{{"index",1},{"target_triangles",9000.5},{"texture_resolution",1024}}}) {
            p=base;p["levels"]=QJsonArray{test};reject("invalid_level_"+QString::number(cases.size()),p);
        }
        p=base;p["switching"]=QJsonObject{{"thresholds",QJsonArray{.5,.5,.1}}};reject("unordered_thresholds",p);
        p=base;p["switching"]=QJsonObject{{"hysteresis",.3}};reject("excessive_hysteresis",p);
        p=base;p["export"]=QJsonObject{{"format","both"},{"allow_unknown_scale",true},{"scale",2}};reject("transformed_source",p);
        bool oldRejected=false;try{normalizeAssetParameters("unwrap_uv",{{"resolution",1024}});}catch(...){oldRejected=true;}
        check(oldRejected,"Old public UV route changed its supported resolutions");
        check(normalizeAssetParameters("unwrap_uv",{{"resolution",1024}},true)["resolution"]==1024,"LOD-only UV resolution rejected");
        check(!isAssetOperation("lod_optimize"),"Internal LOD optimizer exposed publicly");
        cases.append(QJsonObject{{"name","historical_contract_and_private_stage"},{"passed",true}});
        writeJson(root+"/report.json",{{"state","passed"},{"scope","Native typed LOD contract; no backend qualification"},{"cases",cases}});
        QTextStream(stdout)<<root+"/report.json\n";return 0;
    }catch(const std::exception &e){QTextStream(stderr)<<e.what()<<'\n';return 1;}
}
