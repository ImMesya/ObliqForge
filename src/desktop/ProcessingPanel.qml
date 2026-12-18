import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: panel
    property int section: 2
    property bool externalAction: false
    readonly property var primaryAction: ({2: sourceKind === "mesh_analysis" ? applyCleanup : analyzeMesh,
        3: optimizeMesh, 4: remeshQuad, 5: unwrapUv, 6: bakeTextures})[section] || null
    objectName: "processingPanel"
    spacing: 9
    property var selected: controller.selectedArtifact.manifest || ({})
    property var processing: selected.processing || ({})
    property var quality: processing.quality || ({})
    property var uv: processing.uv || ({})
    property var representations: processing.representations || ({})
    property var nativeTopology: processing.native_topology || selected.native_topology || ({})
    property string comparisonId: ""
    property string sourceId: controller.selectedArtifactId
    property string sourceKind: selected.kind || ""
    property bool sourceUsable: controller.selectedArtifact.effective_usability !== false
    property string previewSourceId: ""
    property string recipeSourceId: ""
    property var components: processing.components || (processing.analysis || {}).components || []
    property var candidates: controller.artifacts.filter(a => a.state === "ready" && a.effective_usability !== false)
    function ids(text) { return text.split(",").map(s => s.trim()).filter(s => s.length > 0) }
    function number(field) { return Number(field.text) }
    function finite(field) { return field.text.trim().length > 0 && Number.isFinite(number(field)) }
    function recipe() {
        const r = { remove_components: ids(removeComponents.text), planes: [] }
        const keep = ids(keepComponents.text)
        if (keep.length) r.keep_components = keep
        if (clipPlane.checked) r.planes.push({ normal: [number(nx),number(ny),number(nz)], offset: number(planeOffset), keep: planeSide.currentIndex === 0 ? "positive" : "negative" })
        return r
    }
    function recipeValid() {
        return !clipPlane.checked || (finite(nx) && finite(ny) && finite(nz) && finite(planeOffset) && Math.hypot(number(nx),number(ny),number(nz)) > 0)
    }
    function cleanupSource() { return sourceKind === "mesh_analysis" ? (selected.source_artifact_id || previewSourceId) : sourceId }
    function uvSource() { return ["optimized_mesh","quad_mesh"].indexOf(sourceKind)>=0 ? sourceId : (selected.lineage || {}).quad_artifact_id || (selected.lineage || {}).optimized_artifact_id || "" }
    function synchronizeRecipeSource() {
        if(!sourceId.length)return
        const next = ["master","prepared_mesh","mesh_analysis"].indexOf(sourceKind)>=0 ? cleanupSource() : ""
        if(next!==recipeSourceId){keepComponents.text="";removeComponents.text="";clipPlane.checked=false;recipeSourceId=next}
    }
    onSelectedChanged: Qt.callLater(synchronizeRecipeSource)
    function run(method,params,source) { if(sourceUsable)controller.processArtifact(method,source || sourceId,params) }
    function activeMaps() {
        const maps=[]; if(colorMap.checked)maps.push("color");if(normalMap.checked)maps.push("normal");if(aoMap.checked)maps.push("ao");return maps
    }
    function unwrapParameters() {
        const params={resolution:Number(resolution.currentText),padding_px:padding.value,uv_profile:uvProfile.currentText,shading_policy:shadingPolicy.currentText}
        if(uvProfile.currentText==="smart66-clearance-v1"){params.required_padding_px=padding.value;params.bake_dilation_px=bakeDilation.value;params.packing_guard_px=packingGuard.value}
        return params
    }
    function bakePadding() { return uv.clearance && uv.clearance.bake_dilation_px!==undefined?uv.clearance.bake_dilation_px:padding.value }
    function qualityText() {
        const dimensions = {
            geometry: qsTr("Geometry"),
            uv_validity: qsTr("UV validity"),
            uv_efficiency: qsTr("UV efficiency"),
            normal_transfer: qsTr("Normal transfer"),
            normal_fidelity: qsTr("Normal fidelity"),
            export_structure: qsTr("Export structure")
        };
        const status = Object.keys(dimensions).filter(key => quality[key])
            .map(key => qsTr("%1: %2").arg(dimensions[key]).arg(Studio.quality(quality[key].status))).join(" · ");
        const reasons = (quality.limitations || []).map(r =>
            qsTr("%1 · %2\n%3: %4 · Threshold: %5\nSource: %6 · Scope: %7").arg(r.code).arg(r.stage)
                .arg(r.metric).arg(JSON.stringify(r.value)).arg(JSON.stringify(r.threshold))
                .arg(r.source_artifact_id || qsTr("Not recorded")).arg(r.scope)).join("\n\n");
        const result = selected.quality_status || processing.quality_status;
        return [result ? Studio.quality(result) : "", status,
                reasons || JSON.stringify(processing.warnings || selected.warnings || [])].filter(Boolean).join("\n");
    }
    function representationText() {
        return Object.entries(representations).map(([kind, r]) =>
            qsTr("%1 · Geometry vertices: %2 · Render vertices: %3 · Face corners: %4 · Triangles: %5\n%6")
                .arg(kind).arg(Studio.count(r.geometry_vertices)).arg(Studio.count(r.render_vertices))
                .arg(Studio.count(r.corners)).arg(Studio.count(r.triangles))
                .arg(r.boundary_scope || r.scope || qsTr("Boundary scope not recorded"))).join("\n\n");
    }
    function uvText() {
        if (!Object.keys(uv).length)
            return "";
        const d = uv.diagnostics || {};
        const c = uv.clearance;
        const lines = [
            qsTr("UV profile: %1 · Shading: %2").arg(uv.profile || qsTr("Not recorded")).arg(uv.shading_policy || qsTr("Not recorded")),
            qsTr("Atlas coverage: %1 · Sampling grid: %2²").arg(uv.raster_coverage_fraction === undefined
                ? qsTr("Not recorded") : (uv.raster_coverage_fraction * 100).toFixed(2) + "%").arg(Studio.count(uv.raster_resolution)),
            qsTr("UV islands: %1 · Resolution: %2").arg(Studio.count(uv.islands)).arg(Studio.count(uv.resolution)),
            qsTr("Packing gap: %1 px · Dilation: %2 px · Border: %3 px")
                .arg(uv.packing_margin_pixels ?? qsTr("Not recorded")).arg(uv.bake_dilation_pixels ?? qsTr("Not recorded"))
                .arg(uv.border_margin_pixels ?? qsTr("Not recorded")),
            qsTr("Overlap fraction: %1").arg(uv.raster_overlap_fraction ?? qsTr("Not recorded")),
            qsTr("Smaller than one texel · Triangles: %1 · Islands: %2")
                .arg(Studio.count(d.triangles_below_one_texel)).arg(Studio.count(d.islands_below_one_texel)),
            qsTr("Area-weighted stretch quantiles: %1").arg(JSON.stringify(d.conformal_stretch_area_weighted_quantiles || {})),
            uv.island_padding_method || uv.precision
        ];
        if (c) {
            lines.push(qsTr("Required padding / bake dilation / packing guard: %1 / %2 / %3 px")
                .arg(c.required_padding_px).arg(c.bake_dilation_px).arg(c.packing_guard_px));
            lines.push(qsTr("Measured gap / border: %1 / %2 px").arg(c.observed_minimum_gap_pixels).arg(c.atlas_border_pixels));
            lines.push(c.applied_strategy + " · " + c.scope);
            if (c.fallback_reason)
                lines.push(qsTr("Fallback: %1").arg(c.fallback_reason));
            lines.push(qsTr("UV serialization: %1").arg(JSON.stringify(uv.serialization || {})));
        }
        return lines.filter(Boolean).join("\n");
    }
    Connections { target: controller; function onProjectChanged() { panel.previewSourceId="";panel.recipeSourceId="";panel.comparisonId="";keepComponents.text="";removeComponents.text="";clipPlane.checked=false } }

    Label { text: qsTr("Source model"); font.pixelSize: 19; font.weight: Font.DemiBold }
    Label { text: qsTr("Every operation creates a new artifact. Choose its result in Results before the next step."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 12; color: Studio.secondary }
    StudioCombo {
        id: sourcePicker; objectName: "processingSource"; Layout.fillWidth: true; model: panel.candidates; textRole: "artifact_id"
        optionLabel: (index, identifier) => {
            const candidate = model[index];
            if (!candidate)
                return qsTr("Choose a source artifact");
            const label = Studio.artifactName(candidate.kind) + " · " + identifier.slice(0, 8);
            return candidate.actual_triangles ? label + " · " + qsTr("%1 triangles").arg(Studio.count(candidate.actual_triangles)) : label;
        }
        function synchronize() { for(let i=0;i<model.length;++i)if(model[i].artifact_id===panel.sourceId){currentIndex=i;return}currentIndex=-1 }
        onModelChanged: synchronize()
        onActivated: if(currentIndex>=0)controller.openArtifact(model[currentIndex].artifact_id)
        Connections { target: controller; function onChanged() { sourcePicker.synchronize() } }
    }
    Label { objectName: "processingSourceLabel"; text: panel.sourceId ? Studio.artifactName(panel.sourceKind) + " · " + panel.sourceId : qsTr("Open a ready master or derivative."); Layout.fillWidth: true; wrapMode: Text.WrapAnywhere; font.pixelSize: 11; color: Studio.secondary }
    ColumnLayout {
        visible:panel.section===10; Layout.fillWidth:true; spacing:10
        CheckBox { objectName: "holdComparisonCamera"; text: qsTr("Keep camera and lighting when switching"); checked: viewer.holdCamera; onToggled: viewer.holdCamera=checked }
        ColumnLayout {
            Layout.fillWidth: true
            Button { objectName: "rememberComparison"; Layout.fillWidth: true; text: qsTr("Remember this variant"); enabled: panel.sourceId.length>0&&!viewer.loading; onClicked: { panel.comparisonId=panel.sourceId;viewer.holdCamera=true } }
            Button { objectName: "switchComparison"; Layout.fillWidth: true; text: qsTr("Swap comparison"); enabled: panel.comparisonId.length>0&&panel.sourceId.length>0&&panel.comparisonId!==panel.sourceId&&!viewer.loading
                onClicked: { const next=panel.comparisonId;panel.comparisonId=panel.sourceId;viewer.holdCamera=true;controller.openArtifact(next) } }
        }
        Label { text: panel.comparisonId ? qsTr("Comparison: %1\nCamera, clipping range and material switches stay fixed. Compare variants in the same source frame and export scale.").arg(panel.comparisonId) : qsTr("Remember one variant, then select another. Fit explicitly changes the camera."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: Studio.secondary }
        Label {
            objectName: "processingQuality"; Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 12
            text: panel.qualityText()
            visible: panel.sourceId.length > 0; color: Studio.warning
        }
        Label { objectName: "representationStatistics"; text: panel.representationText(); visible: text.length>0; Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11 }
        Label { objectName: "nativeTopologyStatistics"; visible: Object.keys(panel.nativeTopology).length>0; Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 12
            text: qsTr("Native faces: %1 · quads: %2 · triangles: %3 · n-gons: %4\nNative vertices: %5 · render triangles: %6 · render vertices: %7").arg(Studio.count(panel.nativeTopology.faces)).arg(Studio.count(panel.nativeTopology.quads)).arg(Studio.count(panel.nativeTopology.triangles)).arg(Studio.count(panel.nativeTopology.ngons)).arg(Studio.count(panel.nativeTopology.geometry_vertices)).arg(Studio.count(panel.nativeTopology.render_triangles)).arg(Studio.count(panel.nativeTopology.render_vertices)) }
        Label { visible: Object.keys(panel.representations).length>0; text: qsTr("Native/editable geometry retains its own topology. Render vertices may split at UV seams, normals and tangent signs. Render-index boundaries are not a count of physical holes. The viewer buffer uses separate face corners."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: Studio.secondary }
        Image { objectName: "uvPreview"; source: viewer.uvPreview; visible: source.toString().length>0; Layout.fillWidth: true; Layout.preferredHeight: visible?220:0; fillMode: Image.PreserveAspectFit; cache: false }
        Label { objectName: "uvStatistics"; text: panel.uvText(); visible: text.length>0; Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11 }
        Label {
            objectName: "processingStatistics"; Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11
            text: qsTr("Geometry: %1\nSource: %2").arg(JSON.stringify(panel.processing.geometry || panel.processing.statistics || panel.processing.after || {})).arg(panel.selected.source_artifact_id || qsTr("Original"))
            visible: panel.sourceId.length > 0
        }
    }
    ColumnLayout {
        visible:panel.section===2; Layout.fillWidth:true; spacing:10
        Button { id: analyzeMesh; objectName: "analyzeMeshButton"; visible: !panel.externalAction || panel.primaryAction !== analyzeMesh; text: qsTr("Analyze components"); Layout.fillWidth: true; enabled: controller.connected && panel.sourceUsable && panel.sourceId.length > 0 && panel.sourceKind!=="mesh_analysis"; onClicked: panel.run("analyze_mesh",{}) }
        Label { text: qsTr("Cleanup recipe · source coordinates"); font.weight: Font.DemiBold }
        Label { text: qsTr("Component IDs apply only to this mesh version. No component is selected automatically."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 12; color: Studio.secondary }
        ScrollView {
            Layout.fillWidth: true; Layout.preferredHeight: panel.components.length ? 135 : 35; clip: true
            TextArea { objectName: "componentAnalysis"; readOnly: true; selectByMouse: true; wrapMode: Text.WrapAnywhere; font.family: "Consolas"; font.pixelSize: 11
                text: panel.components.length ? panel.components.map(c => qsTr("%1 · Faces: %2 · Area: %3 · Bounds: %4").arg(c.id || c.component_id).arg(Studio.count(c.triangles || c.faces)).arg(c.surface_area ?? c.area).arg(JSON.stringify(c.bounds || [c.bounds_min,c.bounds_max]))).join("\n") : qsTr("Run analysis and open its result.") }
        }
        TextField { id: keepComponents; objectName: "keepComponents"; Layout.fillWidth: true; placeholderText: qsTr("Keep IDs, comma-separated; empty = all"); selectByMouse: true }
        TextField { id: removeComponents; objectName: "removeComponents"; Layout.fillWidth: true; placeholderText: qsTr("Remove IDs, comma-separated"); selectByMouse: true }
        CheckBox { id: clipPlane; objectName: "clipPlaneEnabled"; text: qsTr("Clip with a plane (no cap)") }
        RowLayout {
            Layout.fillWidth: true
            TextField { id: nx; objectName: "planeNx"; text: "0"; placeholderText: "nx"; Layout.fillWidth: true; enabled: clipPlane.checked; validator: DoubleValidator { locale: "C" } }
            TextField { id: ny; objectName: "planeNy"; text: "0"; placeholderText: "ny"; Layout.fillWidth: true; enabled: clipPlane.checked; validator: DoubleValidator { locale: "C" } }
            TextField { id: nz; objectName: "planeNz"; text: "1"; placeholderText: "nz"; Layout.fillWidth: true; enabled: clipPlane.checked; validator: DoubleValidator { locale: "C" } }
        }
        RowLayout {
            TextField { id: planeOffset; objectName: "planeOffset"; text: "0"; placeholderText: qsTr("offset"); Layout.fillWidth: true; enabled: clipPlane.checked; validator: DoubleValidator { locale: "C" } }
            StudioCombo { id: planeSide; objectName: "planeSide"; model: ["ge","le"]; optionLabel: index => index === 0 ? qsTr("Keep ≥ offset") : qsTr("Keep ≤ offset"); enabled: clipPlane.checked }
        }
        Label { text: qsTr("dot(normal, source point) ≥ or ≤ offset. The viewer keeps source coordinates; camera orientation does not rotate the clipping plane. Cuts remain open."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: Studio.secondary }
        RowLayout {
            Button { objectName: "previewCleanupButton"; text: qsTr("Preview recipe"); enabled: controller.connected && panel.sourceUsable && ["master","prepared_mesh","mesh_analysis"].indexOf(panel.sourceKind)>=0 && panel.cleanupSource().length>0 && panel.recipeValid(); onClicked: { panel.previewSourceId=panel.cleanupSource();panel.run("analyze_mesh",{recipe:panel.recipe()},panel.previewSourceId) } }
            Button { id: applyCleanup; objectName: "applyCleanupButton"; visible: !panel.externalAction || panel.primaryAction !== applyCleanup; text: qsTr("Apply recipe"); enabled: controller.connected && panel.sourceUsable && ["master","prepared_mesh","mesh_analysis"].indexOf(panel.sourceKind)>=0 && panel.cleanupSource().length>0 && panel.recipeValid(); onClicked: panel.run("prepare_mesh",{recipe:panel.recipe()},panel.cleanupSource()) }
        }
        Label { text: qsTr("Preview is a separate artifact: kept geometry and removed geometry are colored distinctly. Apply uses the original selected source. Undo by reopening an earlier artifact."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: Studio.secondary }
    }
    ColumnLayout {
        visible:panel.section===3; Layout.fillWidth:true; spacing:10
        Label { text: qsTr("Triangle budget"); font.weight: Font.DemiBold }
        StudioCombo { id: budgetPreset; objectName: "trianglePreset"; Layout.fillWidth: true; model: ["10000","25000","50000","100000","250000","500000","Custom"]; optionLabel: (index, label) => index === 6 ? qsTr("Custom") : label; currentIndex: 2; onActivated: if(currentIndex < 6)budget.text=currentText }
        TextField { id: budget; objectName: "triangleBudget"; text: "50000"; Layout.fillWidth: true; selectByMouse: true; validator: IntValidator { bottom: 1; top: 10000000 } }
        Label { text: qsTr("Use the same prepared high-poly for every budget. Actual count and shape error determine quality; exact counts are not promised."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: Studio.secondary }
        Button { id: optimizeMesh; objectName: "optimizeMeshButton"; visible: !panel.externalAction; text: qsTr("Create triangle variant"); Layout.fillWidth: true; enabled: controller.connected && panel.sourceUsable && panel.sourceKind==="prepared_mesh" && budget.acceptableInput; onClicked: panel.run("optimize_mesh",{triangle_budget:Number(budget.text)}) }
    }
    ColumnLayout {
        visible:panel.section===4; Layout.fillWidth:true; spacing:10
        Label { text: qsTr("QuadriFlow · editable mesh"); font.weight: Font.DemiBold }
        Label { text: qsTr("Start each target from prepared high-poly. CPU remeshing creates new topology; it does not promise exact face count or animation-ready edge flow."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: Studio.secondary }
        TextField { id: quadFaces; objectName: "quadTargetFaces"; text: "25000"; Layout.fillWidth: true; placeholderText: qsTr("Approximate native faces"); selectByMouse: true; validator: IntValidator { bottom: 16; top: 1000000 } }
        TextField { id: quadSeed; objectName: "quadSeed"; text: "17"; Layout.fillWidth: true; placeholderText: qsTr("Seed"); selectByMouse: true; validator: IntValidator { bottom: 0; top: 2147483647 } }
        CheckBox { id: preserveBoundary; objectName: "quadPreserveBoundary"; text: qsTr("Preserve open boundaries"); checked: true }
        CheckBox { id: preserveSharp; objectName: "quadPreserveSharp"; text: qsTr("Preserve marked sharp features"); checked: false }
        CheckBox { id: quadSymmetry; objectName: "quadSymmetry"; text: qsTr("Impose X-axis symmetry"); checked: false }
        StudioCombo { id: quadShading; objectName: "quadShadingPolicy"; Layout.fillWidth: true; model: ["smooth","flat"]; optionLabel: index => index === 0 ? qsTr("Smooth") : qsTr("Flat") }
        Label { text: qsTr("Shading applies to the new mesh, with fresh tangents and normal bake. It does not smooth source positions. View progress and cancel the owned job in Queue."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: Studio.secondary }
        Button { id: remeshQuad; objectName: "remeshQuadButton"; visible: !panel.externalAction; text: qsTr("Create quad variant"); Layout.fillWidth: true; enabled: controller.connected && panel.sourceUsable && panel.sourceKind==="prepared_mesh" && quadFaces.acceptableInput && quadSeed.acceptableInput
            onClicked: panel.run("remesh_quad",{target_faces:Number(quadFaces.text),seed:Number(quadSeed.text),preserve_boundary:preserveBoundary.checked,preserve_sharp:preserveSharp.checked,symmetry:quadSymmetry.checked,shading_policy:quadShading.currentText}) }
    }
    ColumnLayout {
        visible:panel.section===5; Layout.fillWidth:true; spacing:10
        Label { text: qsTr("UV and maps"); font.weight: Font.DemiBold }
        ComboBox { id: uvProfile; objectName: "uvProfile"; Layout.fillWidth: true; currentIndex:3; model: ["legacy-smart66-v1","smart89-concave-v2","angle-seams-v2","smart66-concave-v2","smart66-clearance-v1"] }
        Label { text: uvProfile.currentIndex===0 ? qsTr("Preserved Stage 2 profile. Select a new profile explicitly for an A/B comparison.") : qsTr("Explicit UV candidate; inspect its measured coverage, padding, distortion and normal fidelity before choosing it."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: Studio.secondary }
        StudioCombo { id: shadingPolicy; objectName: "shadingPolicy"; Layout.fillWidth: true; model: ["preserve","smooth"]; optionLabel: index => index === 0 ? qsTr("Preserve") : qsTr("Smooth") }
        Label { text: shadingPolicy.currentIndex===0 ? qsTr("Preserve low-poly corner normals: compare only UV and dependent maps.") : qsTr("Separate smooth low-poly branch. Positions and source high-poly stay fixed; tangents and normal map must be rebuilt. This is not a UV-only comparison."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: shadingPolicy.currentIndex===0?Studio.secondary:Studio.warning }
        RowLayout {
            ComboBox { id: resolution; objectName: "textureResolution"; model: ["2048","4096","8192"]; currentIndex: 0 }
            SpinBox { id: padding; objectName: "texturePadding"; from: 2; to: 128; value: 16; editable: true }
            Label { text: qsTr("required px"); font.pixelSize: 11 }
        }
        GridLayout {
            visible:uvProfile.currentText==="smart66-clearance-v1"
            columns:2; Layout.fillWidth:true
            Label { text:qsTr("Bake dilation px"); font.pixelSize:11 }
            SpinBox { id:bakeDilation; objectName:"uvBakeDilation"; from:0; to:128; value:10; editable:true }
            Label { text:qsTr("Packing guard px"); font.pixelSize:11 }
            SpinBox { id:packingGuard; objectName:"uvPackingGuard"; from:0; to:16; value:1; editable:true }
        }
        Label { visible:uvProfile.currentText==="smart66-clearance-v1"; text:qsTr("Guard affects packing only. Required gap remains %1 px; final saved UV must pass measurement. Dilation cannot exceed required padding.").arg((2*padding.value-0.05).toFixed(2)); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11; color:Studio.secondary }
        Label { text: qsTr("8K requires a separate measured qualification. Resolution is never silently reduced."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: Studio.warning }
        Label { objectName: "textureResourceEstimate"; text: qsTr("Planning estimate: image working RAM ≈ %1 GiB plus 2 GiB reserve; image disk ≈ %2 GiB. Source atlases, geometry and driver need additional memory. These are estimates, not measured RAM/VRAM peaks.").arg((Number(resolution.currentText)**2*320/1073741824).toFixed(1)).arg((Number(resolution.currentText)**2*48/1073741824).toFixed(2)); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: Studio.warning }
        Button { id: unwrapUv; objectName: "unwrapUvButton"; visible: !panel.externalAction; text: qsTr("Create UV version"); Layout.fillWidth: true; enabled: controller.connected && panel.sourceUsable && panel.uvSource().length>0 && (uvProfile.currentText!=="smart66-clearance-v1" || bakeDilation.value<=padding.value); onClicked: panel.run("unwrap_uv",panel.unwrapParameters(),panel.uvSource()) }
    }
    ColumnLayout {
        visible:panel.section===6; Layout.fillWidth:true; spacing:10
        Label {text:qsTr("Map resolution"); font.weight:Font.DemiBold}
        StudioCombo {
            id:bakeSize; model:["Use UV size","2048","4096","8192"]; Layout.fillWidth:true
            readonly property int pixels: currentIndex>0 ? Number(currentText) : Number(panel.uv.resolution || panel.selected.parameters?.resolution || resolution.currentText)
            optionLabel: (index, label) => index === 0 ? qsTr("Use UV size") : qsTr("%1 px").arg(label)
            displayText: currentIndex === 0 ? qsTr("Use UV size (%1 px)").arg(pixels) : optionLabel(currentIndex, currentText)
        }
        Label { visible:!!panel.uv.clearance; text:qsTr("Selected UV uses saved bake dilation %1 px. Baking preserves its declared dilation independently of the packing guard.").arg(panel.bakePadding()); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11; color:Studio.secondary }
        RowLayout {
            CheckBox { id: colorMap; objectName: "bakeColor"; text: qsTr("Color"); checked: true }
            CheckBox { id: normalMap; objectName: "bakeNormal"; text: qsTr("Normal"); checked: true }
            CheckBox { id: aoMap; objectName: "bakeAo"; text: qsTr("AO"); checked: true }
        }
        StudioCombo {
            id: device
            objectName: "bakeDevice"
            Layout.fillWidth: true
            model: values
            property var values: controller.cyclesHipSupported ? ["gpu_required","gpu_preferred","cpu_only","cuda_required","hip_required"]
                                                               : ["gpu_required","gpu_preferred","cpu_only"]
            optionLabel: index => index === 1 ? qsTr("GPU preferred") : Studio.bakeDeviceLabel(values[index])
        }
        CheckBox { id: fallback; objectName: "allowCpuFallback"; text: qsTr("Allow CPU fallback"); checked: false; enabled: device.currentIndex===1 }
        GridLayout {
            columns: 2; Layout.fillWidth: true
            Label { text: qsTr("Ray / diagonal"); font.pixelSize: 11 }
            TextField { id: rayDistance; objectName: "rayDistance"; text: "0.01"; Layout.fillWidth: true; validator: DoubleValidator { locale: "C"; bottom: 0; top: 0.25 } }
            Label { text: qsTr("Cage / diagonal"); font.pixelSize: 11 }
            TextField { id: cage; objectName: "cageDistance"; text: "0.005"; Layout.fillWidth: true; validator: DoubleValidator { locale: "C"; bottom: 0; top: 0.1 } }
            Label { text: qsTr("AO / diagonal"); font.pixelSize: 11 }
            TextField { id: aoDistance; objectName: "aoDistance"; text: "0.05"; Layout.fillWidth: true; validator: DoubleValidator { locale: "C"; bottom: 0.000001; top: 1 } }
            Label { text: qsTr("Samples / seed"); font.pixelSize: 11 }
            RowLayout {
                SpinBox { id: samples; from: 1; to: 512; value: 32; editable: true }
                SpinBox { id: seed; from: 0; to: 2147483647; value: 17; editable: true }
            }
        }
        Label { text: qsTr("Color includes the lighting from the source photos. Normal maps use the OpenGL tangent-space convention. Ambient occlusion is a separate map."); Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: Studio.secondary }
        Button { id: bakeTextures; objectName: "bakeTexturesButton"; visible: !panel.externalAction; text: qsTr("Bake selected maps"); Layout.fillWidth: true; enabled: controller.connected && panel.sourceUsable && ["uv_mesh","baked_mesh"].indexOf(panel.sourceKind)>=0 && panel.activeMaps().length>0 && rayDistance.acceptableInput && cage.acceptableInput && aoDistance.acceptableInput
            onClicked: panel.run("bake_textures",{resolution:bakeSize.pixels,padding_px:panel.bakePadding(),maps:panel.activeMaps(),device_policy:device.values[device.currentIndex],allow_cpu_fallback:device.currentIndex===1&&fallback.checked,ray_distance_ratio:Number(rayDistance.text),cage_extrusion_ratio:Number(cage.text),ao_distance_ratio:Number(aoDistance.text),samples:samples.value,seed:seed.value}) }
    }
}

