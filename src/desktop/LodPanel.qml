import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

ColumnLayout {
    id: panel
    objectName: "lodPanel"
    property bool externalAction: false
    readonly property alias primaryAction: build
    spacing: 8
    property var sources: controller.artifacts.filter(a => a.kind === "asset_export" && a.state === "ready" && a.effective_usability !== false)
    property var sets: controller.artifacts.filter(a => a.kind === "lod_set" && a.state === "ready" && a.effective_usability !== false)
    property var selectedJob: controller.jobs.find(j => j.job_id === controller.selectedJob) || ({})
    property var progress: selectedJob.progress || ({})
    readonly property bool validRequest: requestValid()
    function clearanceProfile(profile) { return profile==="smart66-clearance-v1" }
    function resolvedProfile(index) { const boxes=[uv1,uv2,uv3];return boxes[index].currentIndex>0?boxes[index].currentText:uvProfile.currentText }
    function resolved(field,fallback) { return Number(field.text.trim().length?field.text:fallback.text) }
    function resolvedValid(field,fallback) { return field.text.trim().length?field.acceptableInput:fallback.acceptableInput }
    function uvParameters(profile,required,dilation,guard) {
        const value={uv_profile:profile,padding_px:required}
        if(clearanceProfile(profile)){value.required_padding_px=required;value.bake_dilation_px=dilation;value.packing_guard_px=guard}
        return value
    }
    function clearanceValid(required,dilation,guard) { return Number.isInteger(required)&&required>=2&&required<=128&&Number.isInteger(dilation)&&dilation>=0&&dilation<=required&&Number.isInteger(guard)&&guard>=0&&guard<=16 }
    function requestValid() {
        if(!padding.acceptableInput || !samples.acceptableInput)return false
        if(clearanceProfile(uvProfile.currentText)&&(!dilation.acceptableInput || !guard.acceptableInput || !clearanceValid(Number(padding.text),Number(dilation.text),Number(guard.text))))return false
        const budgets=[budget1,budget2,budget3], refs=[reuse1,reuse2,reuse3], pads=[padding1,padding2,padding3], dilations=[dilation1,dilation2,dilation3], guards=[guard1,guard2,guard3]
        for(let i=0;i<=levelCount.currentIndex;++i){
            if(!budgets[i].acceptableInput || !refs[i].valid)return false
            if(refs[i].mode===1)continue
            if(pads[i].text.trim().length && !pads[i].acceptableInput)return false
            if(clearanceProfile(resolvedProfile(i))&&(!resolvedValid(dilations[i],dilation)||!resolvedValid(guards[i],guard)||!clearanceValid(resolved(pads[i],padding),resolved(dilations[i],dilation),resolved(guards[i],guard))))return false
        }
        return true
    }
    function request() {
        const definitions=[{index:1,target_triangles:Number(budget1.text),texture_resolution:Number(map1.currentText)},{index:2,target_triangles:Number(budget2.text),texture_resolution:Number(map2.currentText)},{index:3,target_triangles:Number(budget3.text),texture_resolution:Number(map3.currentText)}]
        const overrides=[uv1,uv2,uv3], pads=[padding1,padding2,padding3], refs=[reuse1,reuse2,reuse3], dilations=[dilation1,dilation2,dilation3], guards=[guard1,guard2,guard3]
        for(let i=0;i<definitions.length;++i){
            if(refs[i].mode===1){definitions[i].reuse_export=refs[i].reference;continue}
            if(refs[i].mode===2)definitions[i].source_geometry=refs[i].reference
            if(overrides[i].currentIndex>0 || pads[i].text.trim().length>0 || (clearanceProfile(resolvedProfile(i))&&(dilations[i].text.trim().length>0 || guards[i].text.trim().length>0)))definitions[i].uv=uvParameters(resolvedProfile(i),resolved(pads[i],padding),resolved(dilations[i],dilation),resolved(guards[i],guard))
        }
        return {strategy:"independent_rebake",levels:definitions.slice(0,levelCount.currentIndex+1),shading_policy:"smooth",hard_boundary_policy:"preserve_marked",
            uv:uvParameters(uvProfile.currentText,Number(padding.text),Number(dilation.text),Number(guard.text)),
            bake:{device_policy:device.currentText,allow_cpu_fallback:false,ray_distance_ratio:0.01,cage_extrusion_ratio:0.005,ao_distance_ratio:0.05,samples:Number(samples.text),seed:17},
            export:{format:"both",allow_unknown_scale:true,scale:1,roughness:0.8,metallic:0},
            switching:{thresholds:[Number(threshold1.text),Number(threshold2.text),Number(threshold3.text)],hysteresis:Number(hysteresis.text)}}
    }
    function openPortable(path) { controller.clearArtifactSelection();lodView.openPortable(path) }
    Connections { target:controller; function onProjectChanged(){reuse1.reset();reuse2.reset();reuse3.reset()} }
    function levelText(level) {
        const reasons = ((level.quality || {}).limitations || []).map(r =>
            qsTr("%1: %2 = %3 · Threshold: %4 · %5").arg(r.code).arg(r.metric)
                .arg(JSON.stringify(r.value)).arg(JSON.stringify(r.threshold)).arg(r.scope)).join("\n");
        const uv = level.uv || {}, c = uv.clearance, reuse = level.reuse || {};
        const clearance = c && Object.keys(c).length ? [
            "",
            qsTr("Required padding / bake dilation / packing guard: %1 / %2 / %3 px")
                .arg(c.required_padding_px).arg(c.bake_dilation_px).arg(c.packing_guard_px),
            qsTr("Measured gap / border: %1 / %2 px · Required gap: %3 − %4 px")
                .arg(c.observed_minimum_gap_pixels).arg(c.atlas_border_pixels).arg(c.required_gap_pixels).arg(c.floating_tolerance_pixels),
            c.applied_strategy + " · " + c.scope,
            c.fallback_reason ? qsTr("Fallback: %1").arg(c.fallback_reason) : "",
            qsTr("UV serialization: %1").arg(JSON.stringify(uv.serialization || {}))
        ].filter((line, index) => index === 0 || line).join("\n") : "";
        return qsTr("LOD %1 · Triangles requested: %2 · Actual: %3\nVertices: %4 geometry / %5 render · Maps: %6²\n%7")
            .arg(level.index).arg(level.requested_triangles == null ? qsTr("Source reuse") : Studio.count(level.requested_triangles))
            .arg(Studio.count(level.actual_triangles)).arg(Studio.count(level.geometry_vertices))
            .arg(Studio.count(level.render_vertices)).arg(Studio.count(level.texture_resolution))
            .arg(Studio.quality(level.quality_status))
            + (reuse.mode ? "\n" + qsTr("Saved input: %1 · %2").arg(reuse.mode).arg(reuse.artifact_id) : "")
            + clearance + (reasons ? "\n" + reasons : "");
    }
    Label { text: "LOD"; font.pixelSize: 19; font.weight: Font.DemiBold }
    Label { text: qsTr("Reuse LOD0; each new triangle level is simplified independently and rebaked from the bound prepared source."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 12; color: Studio.secondary }
    StudioCombo {
        id: source; objectName: "lodSource"; Layout.fillWidth: true; model: panel.sources; textRole: "artifact_id"
        optionLabel: (index, identifier) => {
            const triangles = model[index]?.actual_triangles;
            return index < 0 ? qsTr("Choose a verified runtime asset") : identifier.slice(0,8) + " · "
                + (triangles ? qsTr("%1 triangles").arg(Studio.count(triangles)) : qsTr("Not recorded"));
        }
        onModelChanged: if(panel.externalAction) synchronize()
        onActivated: if(panel.externalAction && currentIndex >= 0) controller.openArtifact(model[currentIndex].artifact_id)
        function synchronize() {
            if(panel.externalAction) currentIndex = model.findIndex(artifact => artifact.artifact_id === controller.selectedArtifactId)
        }
        Connections { target: controller; function onChanged() { source.synchronize() } }
    }
    RowLayout {
        Label { text: qsTr("New levels") }
        ComboBox { id: levelCount; objectName: "lodLevelCount"; model:["1","2","3"]; currentIndex:2; Layout.fillWidth:true }
    }
    GridLayout {
        columns:3; Layout.fillWidth:true
        Label { text:qsTr("Level") } Label { text:qsTr("Triangle target") } Label { text:qsTr("Maps") }
        Label { text:"LOD1" }
        TextField { id:budget1; objectName:"lodBudget1"; text:"18000"; validator:IntValidator { bottom:1; top:10000000 } Layout.fillWidth:true }
        ComboBox { id:map1; objectName:"lodMap1"; model:["256","512","1024","2048","4096"]; currentIndex:3 }
        Label { text:"LOD2"; enabled:levelCount.currentIndex>0 }
        TextField { id:budget2; objectName:"lodBudget2"; text:"9000"; enabled:levelCount.currentIndex>0; validator:IntValidator { bottom:1; top:10000000 } Layout.fillWidth:true }
        ComboBox { id:map2; objectName:"lodMap2"; model:["256","512","1024","2048","4096"]; currentIndex:2; enabled:levelCount.currentIndex>0 }
        Label { text:"LOD3"; enabled:levelCount.currentIndex>1 }
        TextField { id:budget3; objectName:"lodBudget3"; text:"4500"; enabled:levelCount.currentIndex>1; validator:IntValidator { bottom:1; top:10000000 } Layout.fillWidth:true }
        ComboBox { id:map3; objectName:"lodMap3"; model:["256","512","1024","2048","4096"]; currentIndex:2; enabled:levelCount.currentIndex>1 }
    }
    LodReuseInput { id:reuse1; levelIndex:1; artifacts:controller.artifacts; Layout.fillWidth:true }
    LodReuseInput { id:reuse2; levelIndex:2; artifacts:controller.artifacts; visible:levelCount.currentIndex>0; Layout.fillWidth:true }
    LodReuseInput { id:reuse3; levelIndex:3; artifacts:controller.artifacts; visible:levelCount.currentIndex>1; Layout.fillWidth:true }
    ComboBox { id:uvProfile; objectName:"lodUvProfile"; model:["smart89-concave-v2","smart66-concave-v2","legacy-smart66-v1","angle-seams-v2","smart66-clearance-v1"]; Layout.fillWidth:true }
    Label { text:qsTr("Per-level UV / padding px (blank inherits global)"); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11 }
    RowLayout {
        enabled:reuse1.mode!==1
        StudioCombo { id:uv1; objectName:"lodUv1"; model:["inherit","smart89-concave-v2","smart66-concave-v2","smart66-clearance-v1"]; optionLabel: (index, label) => index === 0 ? qsTr("LOD%1: inherit global").arg(1) : label; Layout.fillWidth:true }
        TextField { id:padding1; objectName:"lodPadding1"; placeholderText:qsTr("inherit"); Layout.preferredWidth:65; validator:IntValidator { bottom:2; top:128 } }
    }
    RowLayout {
        enabled:levelCount.currentIndex>0 && reuse2.mode!==1
        StudioCombo { id:uv2; objectName:"lodUv2"; model:["inherit","smart89-concave-v2","smart66-concave-v2","smart66-clearance-v1"]; optionLabel: (index, label) => index === 0 ? qsTr("LOD%1: inherit global").arg(2) : label; Layout.fillWidth:true }
        TextField { id:padding2; objectName:"lodPadding2"; placeholderText:qsTr("inherit"); Layout.preferredWidth:65; validator:IntValidator { bottom:2; top:128 } }
    }
    RowLayout {
        enabled:levelCount.currentIndex>1 && reuse3.mode!==1
        StudioCombo { id:uv3; objectName:"lodUv3"; model:["inherit","smart89-concave-v2","smart66-concave-v2","smart66-clearance-v1"]; optionLabel: (index, label) => index === 0 ? qsTr("LOD%1: inherit global").arg(3) : label; Layout.fillWidth:true }
        TextField { id:padding3; objectName:"lodPadding3"; placeholderText:qsTr("inherit"); Layout.preferredWidth:65; validator:IntValidator { bottom:2; top:128 } }
    }
    RowLayout { Label { text:qsTr("Required padding px") } TextField { id:padding; objectName:"lodPadding"; text:"8"; validator:IntValidator { bottom:2; top:128 } Layout.fillWidth:true } }
    RowLayout {
        visible:panel.clearanceProfile(uvProfile.currentText)
        Label { text:qsTr("Bake dilation / guard px"); font.pixelSize:11 }
        TextField { id:dilation; objectName:"lodBakeDilation"; text:"10"; validator:IntValidator { bottom:0; top:128 } Layout.fillWidth:true }
        TextField { id:guard; objectName:"lodPackingGuard"; text:"1"; validator:IntValidator { bottom:0; top:16 } Layout.fillWidth:true }
    }
    RowLayout {
        visible:panel.clearanceProfile(panel.resolvedProfile(0)) && reuse1.mode!==1
        Label { text:qsTr("LOD1 dilation / guard"); font.pixelSize:11 }
        TextField { id:dilation1; objectName:"lodBakeDilation1"; placeholderText:qsTr("Inherit %1").arg(dilation.text); validator:IntValidator { bottom:0; top:128 } Layout.fillWidth:true }
        TextField { id:guard1; objectName:"lodPackingGuard1"; placeholderText:qsTr("Inherit %1").arg(guard.text); validator:IntValidator { bottom:0; top:16 } Layout.fillWidth:true }
    }
    RowLayout {
        visible:levelCount.currentIndex>0 && panel.clearanceProfile(panel.resolvedProfile(1)) && reuse2.mode!==1
        Label { text:qsTr("LOD2 dilation / guard"); font.pixelSize:11 }
        TextField { id:dilation2; objectName:"lodBakeDilation2"; placeholderText:qsTr("Inherit %1").arg(dilation.text); validator:IntValidator { bottom:0; top:128 } Layout.fillWidth:true }
        TextField { id:guard2; objectName:"lodPackingGuard2"; placeholderText:qsTr("Inherit %1").arg(guard.text); validator:IntValidator { bottom:0; top:16 } Layout.fillWidth:true }
    }
    RowLayout {
        visible:levelCount.currentIndex>1 && panel.clearanceProfile(panel.resolvedProfile(2)) && reuse3.mode!==1
        Label { text:qsTr("LOD3 dilation / guard"); font.pixelSize:11 }
        TextField { id:dilation3; objectName:"lodBakeDilation3"; placeholderText:qsTr("Inherit %1").arg(dilation.text); validator:IntValidator { bottom:0; top:128 } Layout.fillWidth:true }
        TextField { id:guard3; objectName:"lodPackingGuard3"; placeholderText:qsTr("Inherit %1").arg(guard.text); validator:IntValidator { bottom:0; top:16 } Layout.fillWidth:true }
    }
    Label { visible:panel.clearanceProfile(uvProfile.currentText)||panel.clearanceProfile(panel.resolvedProfile(0))||panel.clearanceProfile(panel.resolvedProfile(1))||panel.clearanceProfile(panel.resolvedProfile(2)); text:qsTr("Clearance profile: guard changes packing, not the acceptance threshold or baked dilation. Required10 px means a measured inter-island gap of at least19.95 px. Dilation must be0..required; guard0..16. Actual UV checks decide publication."); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11; color:Studio.secondary }
    StudioCombo {
        id: device
        objectName: "lodBakeDevice"
        model: controller.cyclesHipSupported ? ["gpu_required","cpu_only","cuda_required","hip_required"] : ["gpu_required","cpu_only"]
        optionLabel: index => Studio.bakeDeviceLabel(model[index])
        Layout.fillWidth: true
    }
    RowLayout { Label { text:qsTr("Bake samples") } TextField { id:samples; objectName:"lodSamples"; text:"32"; validator:IntValidator { bottom:1; top:512 } Layout.fillWidth:true } }
    Label { text:qsTr("Smooth shading; preserve marked hard boundaries. Color + normal + AO. No automatic CPU fallback. Scale remains unknown."); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11; color:Studio.secondary }
    RowLayout {
        TextField { id:threshold1; objectName:"lodThreshold1"; text:"0.50"; Layout.fillWidth:true }
        TextField { id:threshold2; objectName:"lodThreshold2"; text:"0.25"; Layout.fillWidth:true }
        TextField { id:threshold3; objectName:"lodThreshold3"; text:"0.10"; Layout.fillWidth:true }
    }
    RowLayout { Label { text:qsTr("Hysteresis fraction") } TextField { id:hysteresis; objectName:"lodHysteresis"; text:"0.05"; Layout.fillWidth:true } }
    Button { id:build; objectName:"lodBuild"; visible:!panel.externalAction; text:qsTr("Build LOD set"); highlighted:true; Layout.fillWidth:true; enabled:controller.connected && source.currentIndex>=0 && panel.validRequest
        onClicked:controller.processArtifact("lod_generate",source.model[source.currentIndex].artifact_id,panel.request()) }
    Label { objectName:"lodProgress"; Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:12; text:panel.selectedJob.kind==="lod_generate" ? qsTr("Job: %1\nLOD %2 · %3\nCompleted: %4").arg(Studio.jobState(panel.selectedJob)).arg(panel.progress.current_lod ?? qsTr("Pending")).arg(panel.progress.stage || panel.selectedJob.stage || qsTr("Pending")).arg(JSON.stringify(panel.progress.completed_levels || [])) : qsTr("Progress appears in the shared queue.") }
    Button { objectName:"lodCancel"; text:qsTr("Cancel selected job"); enabled:panel.selectedJob.kind==="lod_generate" && ["queued","running","cancel_requested"].indexOf(panel.selectedJob.state)>=0; onClicked:controller.cancelJob(controller.selectedJob) }
    StudioCombo {
        id: result; objectName: "lodResult"; model: panel.sets; textRole: "artifact_id"; Layout.fillWidth: true
        optionLabel: (index, identifier) => index < 0 ? "" : identifier.slice(0,8) + " · " + Studio.quality(model[index]?.quality_status)
    }
    Button { objectName:"lodOpenResult"; text:qsTr("Open LOD result"); enabled:result.currentIndex>=0; Layout.fillWidth:true; onClicked:controller.openArtifact(result.model[result.currentIndex].artifact_id) }
    TextField { id:portable; objectName:"lodPortablePath"; placeholderText:qsTr("Extracted lods.json or fbxlods.json"); Layout.fillWidth:true }
    RowLayout {
        Button { objectName:"lodOpenPortable"; text:qsTr("Open portable"); enabled:portable.text.length>0; onClicked:panel.openPortable(portable.text) }
        Button { text:qsTr("Browse…"); onClicked:lodDialog.open() }
    }
    FileDialog { id:lodDialog; title:qsTr("Open portable LOD manifest"); nameFilters:[qsTr("ObliqForge LOD manifest (lods.json fbxlods.json)")]; onAccepted:{portable.text=selectedFile.toString();panel.openPortable(portable.text)} }
    Label { visible:lodView.error.length>0; text:lodView.error; Layout.fillWidth:true; wrapMode:Text.Wrap; color:Studio.error }
    CheckBox { objectName:"lodAuto"; text:qsTr("Auto from shared source screen height"); enabled:lodView.ready; checked:lodView.autoMode; onToggled:lodView.autoMode=checked }
    RowLayout {
        Repeater { model:lodView.levels; delegate:Button { required property var modelData; objectName:"lodSelect"+modelData.index; text:"LOD"+modelData.index; enabled:lodView.ready; checked:lodView.currentLevel===modelData.index; checkable:true; onClicked:lodView.selectLevel(modelData.index) } }
    }
    Button { objectName:"lodApplySwitching"; text:qsTr("Apply hints to this view"); enabled:lodView.ready; Layout.fillWidth:true; onClicked:lodView.setSwitching([Number(threshold1.text),Number(threshold2.text),Number(threshold3.text)].slice(0,lodView.levels.length-1),Number(hysteresis.text)) }
    Label { text:qsTr("Auto uses projected height of the shared LOD0 box / viewport height. Thresholds are demonstration policy; 5% relative deadband. Crossing the near plane conservatively selects LOD0; LOD3 stays available at distance."); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11; color:Studio.secondary }
    Label { objectName:"lodResident"; visible:lodView.hasSet; text:lodView.statistics+"\n"+qsTr("All levels are loaded in advance. The limit is 512 MiB of CPU resources. GPU mipmaps and the driver require additional memory. VRAM was not measured."); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11 }
    Label { visible:lodView.levels.length>0; text:qsTr("Historical source quality: %1").arg(JSON.stringify(lodView.levels.length ? lodView.levels[0].source_quality : {})); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11 }
    Repeater { model:lodView.levels; delegate:Label { required property var modelData; text:panel.levelText(modelData); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11 } }
    Item { Layout.preferredHeight:12 }
    Rectangle { Layout.fillWidth:true; height:1; color:Studio.divider }
}
