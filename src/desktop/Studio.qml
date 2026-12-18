pragma Singleton
import QtQuick

QtObject {
    function bakeDeviceLabel(policy) {
        switch (policy) {
        case "gpu_preferred": return qsTr("Auto (GPU preferred)");
        case "gpu_required": return qsTr("GPU required");
        case "cpu_only": return qsTr("CPU only");
        case "hip_required": return qsTr("AMD · HIP");
        case "cuda_required": return qsTr("NVIDIA · CUDA");
        default: return "";
        }
    }
    readonly property color app: "#202327"
    readonly property color panel: "#282C31"
    readonly property color viewport: "#191C20"
    readonly property color raised: "#30353B"
    readonly property color divider: "#404852"
    readonly property color border: "#687687"
    readonly property color text: "#ECEEF1"
    readonly property color secondary: "#A6ADB6"
    readonly property color disabled: "#7D8590"
    readonly property color accent: "#4C8FFB"
    readonly property color focus: "#8AB8FF"
    readonly property color selection: "#213753"
    readonly property color primary: "#2867C7"
    readonly property color primaryHover: "#3074D8"
    readonly property color primaryPressed: "#1E55AA"
    readonly property color primaryText: "#FFFFFF"
    readonly property color success: "#7CC68A"
    readonly property color warning: "#D9A24A"
    readonly property color error: "#F27F88"
    readonly property int control: 32
    readonly property int action: 40
    readonly property int header: 48
    readonly property int status: 28
    readonly property int radius: 4
    readonly property int thumbnailRadius: 6
    readonly property int icon: 16
    readonly property real secondaryPt: 9.5
    readonly property real sectionPt: 12
    function count(value) { return Number.isFinite(value) ? value.toLocaleString(Qt.locale(studioLocalization.language), "f", 0) : qsTr("Not recorded") }
    function controllerMessage(message) {
        return message ? qsTranslate("Studio", message) : "";
    }
    function startupLabel(state) {
        switch (state) {
        case "Waiting for the existing worker": return qsTr("Waiting for the existing worker");
        case "Waiting for another window to start the worker": return qsTr("Waiting for another window to start the worker");
        case "Starting worker and opening projects…": return qsTr("Starting worker and opening projects…");
        default: return state;
        }
    }
    function scanProfileKey(worker, checkFiles) {
        function toolsPresent(key) {
            const entries = worker.localTools[key] || [];
            return ["colmap", "InterfaceCOLMAP", "DensifyPointCloud", "ReconstructMesh", "TextureMesh"].every(
                name => entries.some(tool => tool.name === name && tool.exists));
        }
        const qualified = worker.recommendedProfiles.find(key =>
            worker.profileDetails.some(p => p.key === key && p.qualification_status === "qualified" && p.roi_policy === "disabled")
            && (!checkFiles || toolsPresent(key)));
        if (qualified)
            return qualified;
        const portable = worker.portableCpuProfile;
        return portable && toolsPresent(portable) ? portable : "";
    }
    function portableScanLabel() { return qsTr("Bundled CPU profile (candidate)") }
    function qualityColor(status) {
        return status === "failed" ? error : ["quality_limited", "unverified"].includes(status) ? warning : secondary
    }
    function runningText(job) {
        if (!job) return ""
        const stage = job.stage || job.progress?.stage || ""
        return jobState(job) + (stage && stage !== job.state ? " · " + stage : "")
    }
    readonly property var artifactNames: ({
            master: qsTr("Scan master"),
            mesh_analysis: qsTr("Mesh analysis"),
            prepared_mesh: qsTr("Cleaned mesh"),
            optimized_mesh: qsTr("Reduced mesh"),
            quad_mesh: qsTr("Editable quads"),
            uv_mesh: qsTr("UV mesh"),
            baked_mesh: qsTr("Baked mesh"),
            asset_export: qsTr("Runtime asset"),
            lod_set: qsTr("LOD set"),
            fbx_asset: qsTr("FBX asset"),
            fbx_lod_set: qsTr("FBX LOD set")
        })
    function artifactName(kind) {
        return artifactNames[kind] || kind || qsTr("Result");
    }
    function artifactJob(jobs, id) {
        if (!id)
            return null;
        // An automated export and its parent publish the same ID. The newer
        // export step lacks the user's preset and the source model ID.
        const matches = job => (job.artifact_id || job.result?.artifact_id) === id;
        return jobs.find(job => !job.parent_job_id && ["optimize_game_asset", "build_scan_model"].includes(job.type) && matches(job))
            || jobs.find(matches);
    }
    function assetTitle(kind, preset, sourceName) {
        const label = kind === "master" && sourceName ? qsTr("Imported model") : artifactName(kind);
        return [label, preset ? profile(preset) : "", sourceName].filter(Boolean).join(" · ");
    }
    function fractionPercent(fraction) {
        return fraction > 0 && fraction < 0.001 ? "<0.1%" : (fraction * 100).toLocaleString(Qt.locale(studioLocalization.language), "f", 1) + "%";
    }
    function optimizationMetrics(result) {
        if (!result)
            return "";
        return [result.texture_size ? result.texture_size + " × " + result.texture_size : "", result.bake_device_effective,
            Number.isFinite(result.uv_coverage_fraction) ? qsTr("UV coverage %1").arg(fractionPercent(result.uv_coverage_fraction)) : ""].filter(Boolean).join(" · ");
    }
    function budgetChange(result) {
        if (!result?.budget_change_reason || !result.initial_triangle_target)
            return "";
        const reason = ({
            GEOMETRY_CHECK: qsTr("surface or topology checks"),
            TRIANGLE_LIMIT: qsTr("the triangle limit"),
            UV_INVALID_TANGENT_FRAME: qsTr("an invalid tangent frame"),
            UV_ZERO_AREA: qsTr("zero-area UV triangles"),
            UV_OVERLAP: qsTr("overlapping UVs"),
            UV_ISLAND_PADDING: qsTr("insufficient UV spacing")
        })[result.budget_change_reason] || result.budget_change_reason;
        return qsTr("Adjusted the initial target of %1 triangles due to %2.").arg(count(result.initial_triangle_target)).arg(reason);
    }
    function profile(value) {
        return ({
                balanced: qsTr("Balanced"),
                game: qsTr("Game ready"),
                quality: qsTr("Quality")
            })[value] || qsTr("Not recorded");
    }
    function quality(value) {
        return ({
                quality_limited: qsTr("Completed with limitations"),
                failed: qsTr("Quality check failed"),
                unverified: qsTr("Unverified"),
                passed: qsTr("Quality checks passed")
            })[value] || value || qsTr("Not recorded");
    }
    function jobName(job) {
        return ({
                import: qsTr("Import photos"),
                import_mesh: qsTr("Import 3D model"),
                optimize_game_asset: qsTr("Optimize game asset"),
                reconstruct: qsTr("Reconstruct scan master"),
                build_scan_model: qsTr("Build model"),
                build_reference_model: qsTr("Build from reference views"),
                analyze_mesh: qsTr("Analyze mesh"),
                prepare_mesh: qsTr("Clean up mesh"),
                optimize_mesh: qsTr("Reduce triangles"),
                remesh_quad: qsTr("Create editable quads"),
                unwrap_uv: qsTr("Lay out UVs"),
                bake_textures: qsTr("Bake texture maps"),
                lod_generate: qsTr("Build LOD set"),
                export_asset: qsTr("Export asset"),
                verify_artifact: qsTr("Verify integrity")
            })[job.type || job.kind] || job.kind || job.type || qsTr("Task");
    }
    function jobState(job) {
        return ({
                queued: qsTr("Queued"),
                running: qsTr("Running"),
                cancel_requested: qsTr("Cancelling…"),
                succeeded: qsTr("Complete"),
                failed: qsTr("Failed"),
                cancelled: qsTr("Cancelled"),
                interrupted: qsTr("Interrupted")
            })[job.state] || job.state || "";
    }
}
