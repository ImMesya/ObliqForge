import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

ScrollView {
    id: panel
    objectName: "gameOptimizationPanel"
    required property bool busy
    required property bool usableResult
    required property var resultInfo
    required property string comparisonSource
    required property string comparisonResult
    required property bool comparisonPending
    signal setupToolsRequested
    signal compareRequested
    signal detailsRequested
    signal exportRequested
    signal logsRequested(string jobId)

    property string sourceId: ""
    property string importJobId: ""
    property double importSelection: 0
    readonly property var importJob: importJobId ? controller.jobs.find(job => job.job_id === importJobId) : null
    readonly property bool importFailed: ["failed", "interrupted"].includes(importJob?.state)
    readonly property var source: sources.model[sources.currentIndex] || null
    readonly property int sourceTriangles: source?.actual_triangles || 0
    readonly property bool validLimit: limit.text === "" || (limit.acceptableInput && /^[0-9]+$/.test(limit.text))
    readonly property int triangleLimit: validLimit ? Number(limit.text) : 0
    readonly property int resolution: maps.currentValue || defaultSize(preset.currentValue)
    readonly property int initialTarget: {
        if (!validLimit || !sourceTriangles)
            return 0;
        const goal = preset.currentValue === "game" ? Math.min(25000, Math.max(500, Math.floor(sourceTriangles * 0.15)))
            : preset.currentValue === "balanced" ? Math.min(100000, Math.max(500, Math.floor(sourceTriangles * 0.45))) : sourceTriangles;
        return Math.min(goal, sourceTriangles, triangleLimit || sourceTriangles);
    }

    // A later failed run must not silently fall back to a previous success.
    readonly property var latestBuild: source && validLimit ? controller.jobs.find(job => matchesSettings(job)) : null
    readonly property string resultId: latestBuild?.state === "succeeded" ? latestBuild.result?.artifact_id || latestBuild.artifact_id || "" : ""
    readonly property var resultRecord: resultId ? controller.artifacts.find(entry => entry.artifact_id === resultId) : null
    readonly property bool ready: !!resultId && resultRecord?.state === "ready" && resultRecord.effective_usability !== false
    readonly property bool exportSelected: usableResult && resultInfo.kind === "asset_export"
    readonly property bool previousExport: exportSelected && (!ready || resultId !== controller.selectedArtifactId)
    readonly property var displayed: exportSelected ? resultInfo.job?.result : ready ? latestBuild.result : null

    contentWidth: availableWidth
    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
    clip: true

    function defaultSize(profile) {
        return profile === "quality" ? 4096 : profile === "game" ? 1024 : 2048;
    }
    function matchesSettings(job) {
        const params = job.params;
        return job.type === "optimize_game_asset" && params?.source_artifact_id === source.artifact_id
            && params.mesh_profile === preset.currentValue && (params.triangle_limit || 0) === triangleLimit
            && (params.texture_size || defaultSize(params.mesh_profile)) === resolution
            && (params.bake_device || "gpu_preferred") === device.currentValue;
    }
    function toolsReady() {
        if (controller.blenderLocation.executable_verified === undefined)
            controller.inspectBlenderLocation();
        if (controller.blenderLocation.executable_verified)
            return true;
        setupToolsRequested();
        return false;
    }
    function selectImport() {
        if (!importJobId || importJob?.state !== "succeeded")
            return;
        const id = importJob.artifact_id || importJob.result?.artifact_id;
        const record = controller.artifacts.find(entry => entry.artifact_id === id);
        if (!record || record.state !== "ready")
            return;
        importJobId = "";
        // An explicit user selection during import takes precedence.
        if (record.effective_usability === false || controller.artifactPending || controller.selectionRevision !== importSelection)
            return;
        sourceId = id;
        controller.openArtifact(id);
    }
    Connections {
        target: controller
        function onProjectChanged() {
            panel.importJobId = "";
            panel.sourceId = "";
            preset.currentIndex = 2;
            advanced.checked = false;
            limit.clear();
            maps.currentIndex = 0;
            device.currentIndex = 0;
            if (panel.contentItem)
                panel.contentItem.contentY = 0;
        }
        function onMeshImportAccepted(project, job) {
            if (project === controller.projectId)
                panel.importJobId = job;
        }
        function onChanged() { panel.selectImport() }
        function onArtifactReady(artifact) {
            const manifest = artifact.manifest || {};
            const id = manifest.method === "external_mesh" ? artifact.artifact_id : manifest.lineage?.master_artifact_id;
            if (id)
                panel.sourceId = id;
        }
    }
    FileDialog {
        id: modelFile
        title: qsTr("Import a static 3D model")
        nameFilters: [qsTr("3D models with embedded textures (*.fbx *.FBX *.glb *.GLB)")]
        onAccepted: {
            panel.importJobId = "";
            panel.importSelection = controller.selectionRevision;
            controller.importMesh(selectedFile.toString());
        }
    }
    component Note: Label {
        Layout.fillWidth: true
        font.pointSize: Studio.secondaryPt
        textFormat: Text.PlainText
        color: Studio.secondary
        wrapMode: Text.Wrap
    }
    component Divider: Rectangle {
        Layout.fillWidth: true
        Layout.topMargin: 4
        Layout.bottomMargin: 4
        implicitHeight: 1
        color: Studio.divider
    }

    ColumnLayout {
        width: panel.availableWidth
        spacing: 6
        Label {
            text: qsTr("Source model")
            font.weight: Font.DemiBold
        }
        StudioButton {
            objectName: "importGameMeshButton"
            text: qsTr("Import 3D model…")
            Layout.fillWidth: true
            enabled: !panel.busy && controller.gameOptimizationAvailable
            onClicked: if (panel.toolsReady()) modelFile.open()
        }
        Note {
            visible: !sources.count
            text: qsTr("Static FBX or GLB with embedded textures. Up to 512 MiB and 2 million triangles.")
        }
        Note {
            visible: panel.importFailed
            color: Studio.error
            text: panel.importFailed ? panel.importJob.error || Studio.jobState(panel.importJob) : ""
        }
        StudioButton {
            visible: panel.importFailed
            text: qsTr("View import log…")
            flat: true
            linkStyle: true
            onClicked: panel.logsRequested(panel.importJobId)
        }
        StudioCombo {
            id: sources
            objectName: "gameOptimizationSource"
            model: controller.artifacts.filter(entry => entry.method === "external_mesh" && entry.state === "ready" && entry.effective_usability !== false)
            visible: count > 0
            currentIndex: panel.sourceId ? model.findIndex(entry => entry.artifact_id === panel.sourceId) : count > 0 ? 0 : -1
            textRole: "source_name"
            valueRole: "artifact_id"
            Accessible.name: qsTr("Source model")
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            enabled: !panel.busy && !panel.comparisonPending
            optionLabel: (index, label) => !label || !model[index] || model.filter(entry => entry.source_name === label).length < 2
                ? label : label + " · " + model[index].artifact_id.slice(0, 8)
            onActivated: panel.sourceId = currentValue
        }
        StudioButton {
            text: qsTr("View source mesh")
            visible: !!panel.source && panel.source.artifact_id !== controller.selectedArtifactId
            enabled: controller.connected && !controller.artifactPending && !panel.comparisonPending
            onClicked: controller.openArtifact(panel.source.artifact_id)
        }
        Divider {}
        Label {
            text: qsTr("Optimization preset")
            font.weight: Font.DemiBold
        }
        StudioCombo {
            id: preset
            objectName: "gameOptimizationPreset"
            Layout.fillWidth: true
            model: ["quality", "balanced", "game"]
            optionLabel: index => Studio.profile(model[index])
            Accessible.name: qsTr("Optimization preset")
            currentIndex: 2
        }
        Note {
            visible: !panel.source
            text: [qsTr("Start with the full mesh."), qsTr("Balance detail and file size."),
                qsTr("Use a smaller mesh and textures for a game prop.")][preset.currentIndex] || ""
        }
        StudioButton {
            id: advanced
            objectName: "gameSettingsToggle"
            text: qsTr("Optimization settings")
            hint: qsTr("Triangle limit, map size and bake device")
            glyph: checked ? "down" : "right"
            flat: true
            leftPadding: 4
            checkable: true
            Layout.maximumWidth: panel.availableWidth
        }
        ColumnLayout {
            visible: advanced.checked
            Layout.fillWidth: true
            spacing: 6
            StudioField {
                Layout.fillWidth: true
                label: qsTr("Triangle limit")
                TextField {
                    id: limit
                    objectName: "gameTriangleLimit"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    placeholderText: qsTr("Automatic")
                    Accessible.name: qsTr("Triangle limit")
                    inputMethodHints: Qt.ImhDigitsOnly
                    validator: IntValidator { bottom: 500; top: 1000000 }
                    selectByMouse: true
                }
            }
            StudioField {
                Layout.fillWidth: true
                label: qsTr("Map size")
                StudioCombo {
                    id: maps
                    objectName: "gameTextureSize"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    model: [0, 1024, 2048, 4096]
                    currentIndex: 0
                    optionLabel: index => index === 0 ? qsTr("Preset") : model[index] + " × " + model[index]
                    Accessible.name: qsTr("Map size")
                }
            }
            StudioField {
                Layout.fillWidth: true
                label: qsTr("Bake device")
                StudioCombo {
                    id: device
                    objectName: "gameBakeDevice"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    model: controller.cyclesHipSupported ? ["gpu_preferred", "cpu_only", "gpu_required", "cuda_required", "hip_required"]
                        : ["gpu_preferred", "cpu_only", "gpu_required"]
                    currentIndex: 0
                    optionLabel: index => Studio.bakeDeviceLabel(model[index])
                    Accessible.name: qsTr("Bake device")
                }
            }
            Note {
                visible: ["hip_required","cuda_required","gpu_required"].includes(device.currentValue)
                text: qsTr("A compatible GPU is required. The job will stop if it is unavailable.")
            }
        }
        Note {
            visible: !panel.validLimit
            color: Studio.error
            text: qsTr("Enter a triangle limit from 500 to 1,000,000.")
        }
        Note {
            visible: !!panel.initialTarget
            color: Studio.text
            text: qsTr("Starting estimate · %1 → %2 triangles").arg(Studio.count(panel.sourceTriangles)).arg(Studio.count(panel.initialTarget))
        }
        Note {
            text: [panel.resolution + " × " + panel.resolution, device.displayText,
                panel.triangleLimit ? qsTr("Limit %1").arg(Studio.count(panel.triangleLimit)) : ""].filter(Boolean).join(" · ")
        }
        Note {
            visible: !!panel.initialTarget && !panel.ready
            text: qsTr("Preparation and quality checks can change the final count.")
        }
        StudioButton {
            objectName: "runGameOptimizationButton"
            text: qsTr("Optimize and bake")
            highlighted: true
            Layout.fillWidth: true
            enabled: !panel.busy && !!panel.source && controller.gameOptimizationAvailable && panel.validLimit
            onClicked: if (panel.toolsReady()) controller.optimizeGameAsset(panel.source.artifact_id, preset.currentValue,
                maps.currentValue || 0, panel.triangleLimit, device.currentValue)
        }
        Note {
            visible: ["failed", "interrupted"].includes(panel.latestBuild?.state)
            color: Studio.error
            text: visible ? panel.latestBuild?.error || Studio.jobState(panel.latestBuild) : ""
        }
        StudioButton {
            text: qsTr("View optimization error…")
            Layout.fillWidth: true
            visible: ["failed", "interrupted"].includes(panel.latestBuild?.state)
            onClicked: panel.logsRequested(panel.latestBuild.job_id)
        }
        StudioButton {
            objectName: "openGameResult"
            text: qsTr("Open optimized result")
            Layout.fillWidth: true
            visible: panel.ready && panel.resultId !== controller.selectedArtifactId
            enabled: controller.connected && !controller.artifactPending && !panel.comparisonPending
            onClicked: controller.openArtifact(panel.resultId)
        }
        Divider { visible: panel.exportSelected || !!panel.displayed }
        Note {
            visible: panel.exportSelected
            text: panel.resultInfo.title
            font.weight: Font.DemiBold
            color: Studio.text
        }
        Note {
            objectName: "gamePreviousExport"
            visible: panel.previousExport
            color: Studio.warning
            text: qsTr("Export uses the open result. It differs from the latest run or the settings above.")
        }
        Note {
            visible: !!panel.displayed?.source_triangles
            text: visible ? qsTr("%1 → %2 triangles").arg(Studio.count(panel.displayed.source_triangles))
                .arg(Studio.count(panel.displayed.actual_triangles)) + " · " + Studio.quality(panel.displayed.quality_status) : ""
            color: Studio.qualityColor(panel.displayed?.quality_status)
        }
        Note {
            visible: !!text
            text: Studio.optimizationMetrics(panel.displayed)
        }
        Note {
            visible: !!text
            text: Studio.budgetChange(panel.displayed)
        }
        Note {
            readonly property var fidelity: panel.exportSelected ? controller.selectedArtifact.manifest?.quality?.normal_fidelity : null
            visible: fidelity?.status === "quality_limited" && Number.isFinite(fidelity.value) && Number.isFinite(fidelity.threshold)
            color: Studio.warning
            text: visible ? qsTr("Fine detail loss · normal error P95 %1° (limit %2°). Try larger maps or a denser preset.")
                .arg(fidelity.value.toFixed(1)).arg(fidelity.threshold) : ""
        }
        StudioButton {
            visible: panel.exportSelected
            text: qsTr("Details")
            flat: true
            leftPadding: 0
            linkStyle: true
            onClicked: panel.detailsRequested()
        }
        StudioButton {
            objectName: "compareOptimizationSource"
            text: panel.comparisonSource ? qsTr("Compare to source") : qsTr("Back to optimized")
            Layout.fillWidth: true
            visible: !!panel.comparisonSource || !!panel.comparisonResult
            enabled: controller.connected && panel.usableResult && !viewer.loading && !panel.comparisonPending
            onClicked: panel.compareRequested()
        }
        StudioButton {
            objectName: "exportGameResult"
            text: qsTr("Export selected result…")
            Layout.fillWidth: true
            enabled: panel.exportSelected && !panel.busy
            onClicked: panel.exportRequested()
        }
    }
}
