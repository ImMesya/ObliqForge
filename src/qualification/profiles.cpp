#include "profiles.h"

bool roiDisabled(const QJsonObject &profile) {
    return profileIdentity(profile)["roi_policy"] == "disabled";
}
QJsonObject effectiveRoiParameters(const QJsonObject &profile) {
    if (profile["adapter"] == "colmap-3.12.6_openmvs-2.4.0-boost/2")
        return {};
    return {{"DensifyPointCloud",QJsonObject{{"estimate-roi",0},{"crop-to-roi",0}}},
            {"ReconstructMesh",QJsonObject{{"crop-to-roi",0},{"integrate-only-roi",0}}}};
}
QJsonObject profileIdentity(const QJsonObject &profile) {
    check(profile["cuda_capable"].isBool(),"Missing profile build capability");
    const QString device = profile["cuda_capable"].toBool() ? "cuda" : "cpu";
    const QString adapter = profile["adapter"].toString();
    QJsonObject identity{{"device",device},{"adapter",adapter}};
    if (adapter == "colmap-3.12.6_openmvs-2.4.0-boost/2") {
        check(!profile.contains("roi_policy") || profile["roi_policy"] == "legacy-auto","Unsupported legacy ROI policy");
        identity["profile_id"] = "legacy-" + device + "-auto-v2";
        identity["profile_version"] = 2;
        identity["roi_policy"] = "legacy-auto";
        identity["warnings"] = QJsonArray{"Legacy automatic ROI: known synthetic completeness failure. Retained for reproducibility."};
    } else {
        const bool masks=adapter=="colmap-3.12.6_openmvs-2.4.0-boost/4";
        check(masks||adapter == "colmap-3.12.6_openmvs-2.4.0-boost/3","Unsupported profile adapter");
        check(profile["profile_id"] == device + (masks?"-masks-v1":"-roi-off-v1") && profile["profile_version"] == 1,"Unsupported profile identity/version");
        if(masks){check(profile["photo_mask_policy"]=="photo-masks-raw-inverse-exif-camera-nn/1","Unsupported photo mask policy");
            check(profile["postprocess_dmaps"]==0,"Masked depth gap interpolation is forbidden");identity["photo_mask_policy"]=profile["photo_mask_policy"];}
        check(profile["roi_policy"] == "disabled","Unsupported ROI policy; no implicit fallback");
        check(profile["effective_roi_parameters"].toObject() == effectiveRoiParameters(profile),"Unsupported effective ROI parameters");
        identity["profile_id"] = profile["profile_id"];
        identity["profile_version"] = profile["profile_version"];
        identity["roi_policy"] = "disabled";
        identity["warnings"] = QJsonArray{"ROI disabled: additional background geometry and higher resource use are possible. No automatic cleanup or fallback."};
    }
    identity["effective_roi_parameters"] = effectiveRoiParameters(profile);
    return identity;
}
QStringList roiArguments(const QJsonObject &profile,const QString &tool) {
    profileIdentity(profile);
    const auto options = effectiveRoiParameters(profile)[tool].toObject();
    QStringList result;
    for (auto it=options.begin();it!=options.end();++it) result << "--"+it.key() << QString::number(it.value().toInt());
    return result;
}

