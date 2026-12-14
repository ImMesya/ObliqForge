import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

ApplicationWindow {
    id: window
    width: 1280
    height: 840
    minimumWidth: 560
    minimumHeight: 360
    visible: !desktopAcceptance
    flags: Qt.Window | (studioAcceptance ? Qt.WindowDoesNotAcceptFocus : 0)
    title: projectName ? projectName + " — ObliqForge" : "ObliqForge"
    color: Studio.app
    font.family: "Segoe UI"
    font.pointSize: 10.5
    palette.window: Studio.app
    palette.windowText: Studio.text
    palette.base: Studio.viewport
    palette.alternateBase: Studio.panel
    palette.text: Studio.text
    palette.button: Studio.raised
    palette.buttonText: Studio.text
    palette.highlight: Studio.primary
    palette.highlightedText: Studio.primaryText
    palette.accent: Studio.accent
    palette.mid: Studio.border
    palette.dark: Studio.divider
    palette.light: Studio.focus
    palette.link: Studio.focus
    palette.placeholderText: Studio.secondary
    palette.disabled.text: Studio.disabled
    palette.disabled.buttonText: Studio.disabled
    palette.disabled.windowText: Studio.disabled

    readonly property var activeJob: controller.jobs.find(job => !job.parent_job_id && ["queued", "running", "cancel_requested"].includes(job.state)) || null
    readonly property bool busy: !!activeJob || controller.submittingOperation
    readonly property string projectName: {
        const project = controller.projects.find(entry => entry.project_id === controller.projectId);
        return project?.name || controller.projectPath.split(/[\\/]/).pop() || "";
    }
    readonly property bool workspaceOpen: !!controller.projectId || lodView.hasSet || lodView.loading
    readonly property var assignments: controller.referenceAssignments(photoWorkspace.photos)
    readonly property bool usableResult: !!controller.selectedArtifactId && controller.selectedArtifact.effective_usability !== false
    readonly property var resultInfo: {
        const selected = controller.selectedArtifact;
        const manifest = selected.manifest || {};
        const record = controller.artifacts.find(entry => entry.artifact_id === controller.selectedArtifactId) || {};
        const job = controller.jobs.find(entry => (entry.artifact_id || entry.result?.artifact_id) === controller.selectedArtifactId);
        const reference = manifest.reference || {};
        const processing = manifest.processing || {};
        const referenceWarnings = Array.from(reference.input_check?.warnings || []).map(code => {
            switch (code) {
            case "close_oblique_poses":
                return qsTr("The two fitted oblique views are close together. Check the left and right assignments or add more widely separated views.");
            case "upper_hull_truncation":
                return qsTr("The estimated surface reaches the upper reconstruction boundary. Check the top in the source comparison.");
            default:
                return "";
            }
        }).filter(Boolean);
        const profile = record.mesh_profile || reference.mesh_profile || job?.result?.mesh_profile || job?.params?.mesh_profile || "";
        const triangles = record.actual_triangles || reference.triangles || job?.result?.actual_triangles || processing.statistics?.triangles;
        const resolution = reference.atlas || job?.result?.texture_size || processing.uv?.resolution || processing.parameters?.resolution;
        const dimensions = resolution && resolution.length === 2 ? resolution[0] + " × " + resolution[1] : Number.isFinite(resolution) ? resolution + " × " + resolution : qsTr("Not recorded");
        const referenceMethod = manifest.method && manifest.method.startsWith("reference_silhouettes");
        const external = manifest.method === "external_mesh" || job?.type === "optimize_game_asset";
        const method = external ? qsTr("Imported model") : referenceMethod || job?.type === "build_reference_model" ? qsTr("Reference views") : ["build_scan_model", "reconstruct"].includes(job?.type) ? qsTr("Photo set") : qsTr("Method not recorded");
        const files = manifest.files || {};
        const formats = ["GLB", "OBJ", "FBX"].filter(format => (format === "FBX" ? ["asset_export", "lod_set"].includes(manifest.kind) : manifest.kind === "baked_mesh") || Object.keys(files).some(path => path.toLowerCase().endsWith("." + format.toLowerCase())));
        const triangleSummary = Number.isFinite(triangles) ? qsTr("%1 triangles").arg(Studio.count(triangles)) : "";
        return {
            title: manifest.imported_mesh?.name || (manifest.kind ? Studio.artifactName(manifest.kind) + (profile ? " · " + Studio.profile(profile) : "") : ""),
            kind: manifest.kind || "",
            profile: profile,
            method: method,
            quality: record.quality_status || manifest.quality_status || "",
            metrics: [triangleSummary, dimensions].filter(Boolean).join(" · "),
            trianglesText: Studio.count(triangles),
            triangleSummary: triangleSummary,
            dimensions: dimensions,
            formats: formats,
            buildType: ["build_scan_model", "build_reference_model", "reconstruct"].includes(job?.type) ? job.type : "",
            job: job,
            files: files,
            referenceWarnings: referenceWarnings,
            comparisonRoles: Object.keys(reference.source_comparison?.views || {}).filter(role =>
                ["front", "back", "left", "right", "left_front", "right_front", "top", "bottom", "high_angle"].includes(role)
                && files["comparisons/" + role + ".png"]),
            silhouetteFits: Object.values(reference.source_comparison?.views || {}).map(view => view.silhouette_iou).filter(Number.isFinite),
            directory: selected.directory || ""
        };
    }
    readonly property string blockedExportReason: !usableResult ? qsTr("Select an available result in Results.") : resultInfo.formats.length ? "" : qsTr("Use Prepare to create a baked mesh for export.")
    readonly property var latestTask: controller.jobs.find(job => !job.parent_job_id)
    readonly property string visibleError: Studio.controllerMessage(controller.error) || viewer.error || lodView.error || (!activeJob && !usableResult && ["failed", "interrupted"].includes(latestTask?.state) ? latestTask.error || Studio.jobState(latestTask) : "")
    readonly property var preparationTools: [
        {
            section: 2,
            label: qsTr("Clean up mesh"),
            glyph: "brush",
            hint: qsTr("Analyze components and apply a cleanup recipe."),
            subtitle: qsTr("Remove unwanted geometry")
        },
        {
            section: 3,
            label: qsTr("Reduce triangles"),
            glyph: "triangle",
            hint: qsTr("Create a triangle variant from a cleaned mesh."),
            subtitle: qsTr("Adjust mesh density")
        },
        {
            section: 4,
            label: qsTr("Editable quads"),
            glyph: "quads",
            hint: qsTr("Create editable quad topology from a cleaned mesh.")
        },
        {
            section: 5,
            label: qsTr("UV layout"),
            glyph: "uv",
            hint: qsTr("Create UVs for a compatible triangle or quad variant.")
        },
        {
            section: 6,
            label: qsTr("Bake texture maps"),
            glyph: "layers",
            hint: qsTr("Bake maps from a UV or baked mesh.")
        },
        {
            section: 9,
            label: qsTr("Levels of detail"),
            glyph: "layers",
            hint: qsTr("Build from a verified runtime asset or open a saved LOD set.")
        },
        {
            section: 10,
            label: qsTr("Inspect geometry"),
            glyph: "search",
            hint: qsTr("Read measurements and compare model variants.")
        }
    ]
    property alias texturesEnabled: centerPane.texturesEnabled
    property var pendingProjectAction: null
    property bool allowDraftClose: false
    property bool photoCollapsed: false
    property bool compactOverride: false
    readonly property bool compact: width < 920
    readonly property bool optimizerActive: inspectorTabs.currentIndex === 0 && controller.gameOptimizationAvailable
    readonly property bool showSources: !!controller.projectId && !optimizerActive && !photoCollapsed && (!compact || compactOverride)
    property int preparationSection: -1
    property string optimizationComparisonResult: ""
    property string optimizationComparisonPending: ""
    property bool previousCameraHold: false
    readonly property var comparisonManifest: controller.selectedArtifact.manifest || {}
    readonly property string optimizationComparisonSource: comparisonManifest.kind === "asset_export"
        ? comparisonManifest.lineage?.master_artifact_id || "" : ""
    readonly property var selectedTool: preparationTools.find(tool => tool.section === preparationSection)
    readonly property var preparationAction: preparationSection === 9 ? lodTools.primaryAction : preparationForm.primaryAction

    function projectAction(action) {
        if (photoMaskPanel.transferring)
            return;
        if (photoMaskPanel.unsaved) {
            pendingProjectAction = action;
            projectDraftDialog.open();
            return;
        }
        action();
    }
    function openExport() {
        if (!busy && !blockedExportReason)
            exportDialog.open();
    }
    function showResults() {
        tasks.showArtifact(controller.selectedArtifactId);
    }
    function showResultDetails() {
        if (usableResult)
            resultDetails.open();
    }
    function showPreparation() {
        inspectorTabs.setCurrentIndex(2);
    }
    function finishOptimizationComparison() {
        if (!optimizationComparisonPending)
            return;
        optimizationComparisonPending = "";
        viewer.holdCamera = previousCameraHold;
    }
    function toggleOptimizationComparison() {
        let destination = optimizationComparisonResult;
        if (optimizationComparisonSource) {
            optimizationComparisonResult = controller.selectedArtifactId;
            destination = optimizationComparisonSource;
        }
        if (!destination || optimizationComparisonPending || !usableResult || viewer.loading)
            return;
        previousCameraHold = viewer.holdCamera;
        optimizationComparisonPending = destination;
        viewer.holdCamera = true;
        controller.openArtifact(destination);
    }
    function revealSourcePhotos() {
        if (window.optimizerActive)
            inspectorTabs.setCurrentIndex(1);
        window.photoCollapsed = false;
        window.compactOverride = true;
    }

    function resetLayout() {
        photoCollapsed = false;
        compactOverride = false;
        savedPhotos = 240;
        savedInspector = 320;
        drawerHeight = 220;
        sources.SplitView.preferredWidth = 240;
        inspector.SplitView.preferredWidth = compact ? 280 : 320;
        tasks.SplitView.preferredHeight = Studio.status + 1;
        tasks.expanded = false;
        controller.saveStudioLayout({
            photos: 240,
            inspector: 320,
            drawer: 220
        });
    }
    function openPortable(path) {
        controller.clearArtifactSelection();
        centerPane.showModel();
        lodView.openPortable(path);
    }

    onClosing: close => {
        if (!allowDraftClose && (photoMaskPanel.unsaved || photoMaskPanel.transferring)) {
            close.accepted = false;
            pendingProjectAction = function () {
                window.allowDraftClose = true;
                window.close();
            };
            projectDraftDialog.open();
        }
    }
    Connections {
        target: controller
        function onProjectChanged() {
            window.optimizationComparisonResult = "";
            window.optimizationComparisonPending = "";
            window.preparationSection = -1;
            importedSource.sourceId = "";
            optimizePanel.advanced = false;
            gameTriangleLimit.text = "";
            gameTextureSize.currentIndex = 0;
            inspectorTabs.setCurrentIndex(controller.gameOptimizationAvailable ? 0 : 1);
            tasks.expanded = false;
        }
        function onImportedPhotosChanged() {
            if (inspectorTabs.currentIndex === 0 && !window.usableResult
                    && controller.jobs.some(job => job.type === "import" && job.state === "succeeded"))
                inspectorTabs.setCurrentIndex(1);
        }
        function onArtifactReady(artifact) {
            if (artifact.artifact_id !== window.optimizationComparisonPending) {
                window.finishOptimizationComparison();
                window.optimizationComparisonResult = "";
            }
            const manifest = artifact.manifest || {};
            const source = manifest.method === "external_mesh" ? artifact.artifact_id : manifest.lineage?.master_artifact_id;
            if (source)
                importedSource.sourceId = source;
            centerPane.showModel();
        }
        function onChanged() {
            if (controller.error && !controller.artifactPending)
                window.finishOptimizationComparison();
        }
    }
    Connections {
        target: viewer
        function onChanged() {
            if (!viewer.loading && (viewer.error || viewer.parts.length))
                window.finishOptimizationComparison();
        }
    }

    PhotoMaskPanel {
        id: photoMaskPanel
    }
    Dialog {
        id: projectDraftDialog
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(480, window.width - 32)
        modal: true
        title: qsTr("Unpublished photo masks")
        closePolicy: Popup.NoAutoClose
        contentItem: Label {
            wrapMode: Text.Wrap
            text: photoMaskPanel.transferring ? qsTr("A photo transfer is running. Wait before changing project or closing the application.") : qsTr("Discard the unpublished mask edits and continue?")
        }
        footer: RowLayout {
            StudioButton {
                text: qsTr("Discard and continue")
                enabled: !photoMaskPanel.transferring
                onClicked: {
                    photoMaskPanel.discardForProjectChange();
                    projectDraftDialog.close();
                    const action = window.pendingProjectAction;
                    window.pendingProjectAction = null;
                    if (action)
                        action();
                }
            }
            StudioButton {
                text: qsTr("Stay")
                onClicked: {
                    window.pendingProjectAction = null;
                    projectDraftDialog.close();
                }
            }
        }
    }
    StudioDialog {
        id: newProject
        objectName: "studioNewProject"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(480, window.width - 32)
        modal: true
        title: qsTr("New project")
        onOpened: {
            projectNameField.clear();
            projectNameField.forceActiveFocus();
        }
        contentItem: ColumnLayout {
            spacing: 8
            Label {
                text: qsTr("Project name")
            }
            TextField {
                id: projectNameField
                objectName: "guidedProjectName"
                Layout.fillWidth: true
                Layout.minimumHeight: Studio.control
                maximumLength: 100
                selectByMouse: true
            }
            StudioButton {
                id: customProjectFolder
                text: checked ? qsTr("▾  Custom project folder") : qsTr("›  Custom project folder")
                checkable: true
                flat: true
            }
            TextField {
                id: newProjectPath
                Layout.fillWidth: true
                visible: customProjectFolder.checked
                placeholderText: qsTr("Full path for the new project")
                selectByMouse: true
            }
            Label {
                Layout.fillWidth: true
                color: Studio.secondary
                wrapMode: Text.WrapAnywhere
                textFormat: Text.PlainText
                text: controller.projectStorage || qsTr("Waiting for project storage…")
            }
            RowLayout {
                Layout.fillWidth: true
                StudioButton {
                    text: qsTr("Cancel")
                    onClicked: newProject.close()
                }
                Item {
                    Layout.fillWidth: true
                }
                StudioButton {
                    objectName: "guidedCreate"
                    text: qsTr("Create project")
                    enabled: controller.connected && !!projectNameField.text.trim() && !window.busy && (customProjectFolder.checked ? !!newProjectPath.text.trim() : !!controller.projectStorage)
                    highlighted: true
                    onClicked: {
                        const name = projectNameField.text;
                        const path = customProjectFolder.checked ? newProjectPath.text.trim() : "";
                        newProject.close();
                        window.projectAction(function () {
                            if (path)
                                controller.createProject(path, name);
                            else
                                controller.createNamedProject(name);
                        });
                    }
                }
            }
        }
    }
    StudioDialog {
        id: openProject
        objectName: "studioOpenProject"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(500, window.width - 32)
        modal: true
        title: qsTr("Open project")
        function openPath(path) {
            close();
            window.projectAction(function () {
                controller.openProject(path);
            });
        }
        contentItem: ColumnLayout {
            spacing: 8
            StudioCombo {
                id: projects
                objectName: "guidedExistingProjects"
                Layout.fillWidth: true
                Layout.minimumHeight: Studio.control
                model: controller.projects
                textRole: "name"
                currentIndex: -1
                displayText: currentIndex >= 0 ? currentText : qsTr("Choose a recent project")
                onActivated: index => openProject.openPath(model[index].path)
            }
            TextField {
                id: projectPath
                objectName: "projectPathInput"
                Layout.fillWidth: true
                Layout.minimumHeight: Studio.control
                placeholderText: qsTr("Project folder path")
                selectByMouse: true
            }
            RowLayout {
                Layout.fillWidth: true
                StudioButton {
                    text: qsTr("Browse…")
                    enabled: controller.connected
                    onClicked: projectFolder.open()
                }
                Item {
                    Layout.fillWidth: true
                }
                StudioButton {
                    objectName: "openProjectButton"
                    text: qsTr("Open")
                    highlighted: true
                    enabled: controller.connected && !!projectPath.text.trim()
                    onClicked: openProject.openPath(projectPath.text.trim())
                }
            }
        }
    }
    FolderDialog {
        id: projectFolder
        title: qsTr("Choose an ObliqForge project folder")
        onAccepted: openProject.openPath(selectedFolder.toString())
    }
    FileDialog {
        id: portableFile
        title: qsTr("Open portable LOD manifest")
        nameFilters: [qsTr("ObliqForge LOD manifest (lods.json fbxlods.json)")]
        onAccepted: window.openPortable(selectedFile.toString())
    }
    FileDialog {
        id: modelFile
        title: qsTr("Import a static 3D model")
        nameFilters: [qsTr("3D models with embedded textures (*.fbx *.FBX *.glb *.GLB)")]
        onAccepted: controller.importMesh(selectedFile.toString())
    }
    StudioSettings {
        id: settings
        parent: Overlay.overlay
        anchors.centerIn: parent
        busy: window.busy
        onResetLayout: window.resetLayout()
        onShowLogs: tasks.show(2)
    }
    StudioFirstRun {
        id: firstRun
        parent: Overlay.overlay
        anchors.centerIn: parent
        projectsEnabled: createAction.enabled
        onNewProjectRequested: createAction.trigger()
        onOpenProjectRequested: openAction.trigger()
    }
    Connections {
        target: studioUpdates
        function onUpdateAvailable() { updateDialog.open() }
    }
    StudioDialog {
        id: updateDialog
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        width: Math.min(460, window.width - 32)
        title: qsTr("Update available")
        onOpened: downloadError.visible = false
        contentItem: ColumnLayout {
            Label {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: qsTr("ObliqForge %1 is available. You have version %2.")
                    .arg(studioUpdates.availableVersion).arg(studioUpdates.installedVersion)
            }
            Label {
                id: downloadError
                Layout.fillWidth: true
                visible: false
                color: Studio.error
                wrapMode: Text.Wrap
                text: qsTr("Could not open the download in your browser.")
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                StudioButton {
                    text: qsTr("Later")
                    onClicked: updateDialog.close()
                }
                StudioButton {
                    highlighted: true
                    text: qsTr("Download update")
                    onClicked: {
                        if (studioUpdates.openDownload())
                            updateDialog.close();
                        else
                            downloadError.visible = true;
                    }
                }
            }
        }
    }
    StudioExport {
        id: exportDialog
        parent: Overlay.overlay
        anchors.centerIn: parent
        resultInfo: window.resultInfo
        busy: window.busy
        onJobSubmitted: tasks.show(0)
    }
    StudioDialog {
        id: resultDetails
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: qsTr("Result details")
        modal: true
        width: Math.min(560, window.width - 32)
        height: Math.min(420, window.height - 32)
        contentItem: ColumnLayout {
            StudioResultSummary {
                Layout.fillWidth: true
                result: window.resultInfo
                showDetails: false
            }
            StudioButton {
                objectName: "openSourceComparison"
                visible: window.resultInfo.comparisonRoles.length > 0
                text: qsTr("Compare with source photos")
                onClicked: sourceComparison.open()
            }
            ScrollView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentWidth: availableWidth
                clip: true
                TextArea {
                    readOnly: true
                    selectByMouse: true
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                    text: {
                        const selected = controller.selectedArtifact;
                        const manifest = selected.manifest || {};
                        const warnings = manifest.processing?.quality?.limitations || manifest.quality?.limitations || manifest.reference?.limitations || manifest.limitations || [];
                        const details = typeof warnings === "string" ? [warnings] : typeof warnings.length === "number" ? Array.from(warnings).map(item => typeof item === "string" ? item : [item.code, item.scope].filter(Boolean).join(" · ")) : [];
                        const generatedExport = ["fbx_asset", "fbx_lod_set"].includes(manifest.kind);
                        const parameters = manifest.parameters || {};
                        const exportInfo = generatedExport ? [parameters.export_profile, parameters.source_axes, parameters.units?.mode, parameters.uniform_scale !== undefined ? qsTr("Uniform scale · %1").arg(parameters.uniform_scale) : ""] : [];
                        return [window.resultInfo.title, window.resultInfo.method, ...window.resultInfo.referenceWarnings, ...details, ...exportInfo, controller.selectedArtifactId, selected.manifest_sha256, window.resultInfo.directory].filter(Boolean).join("\n\n");
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                StudioButton {
                    text: qsTr("Results")
                    onClicked: {
                        resultDetails.close();
                        window.showResults();
                    }
                }
                Item {
                    Layout.fillWidth: true
                }
                StudioButton {
                    text: qsTr("Open result folder")
                    enabled: !!window.resultInfo.directory
                    onClicked: controller.showModelFiles()
                }
            }
        }
    }
    StudioDialog {
        id: sourceComparison
        objectName: "sourceComparison"
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        title: qsTr("Compare with source photos")
        width: Math.min(1000, window.width - 32)
        height: Math.min(520, window.height - 32)
        onOpened: comparisonRole.currentIndex = Math.max(0, window.resultInfo.comparisonRoles.indexOf("front"))
        contentItem: ColumnLayout {
            StudioCombo {
                id: comparisonRole
                objectName: "comparisonRole"
                Layout.preferredWidth: Math.min(240, sourceComparison.availableWidth)
                model: window.resultInfo.comparisonRoles
                optionLabel: (index, label) => (window.resultInfo.comparisonRoles[index] || "").replace(/_/g, " ")
            }
            Label {
                text: qsTr("Source photo   /   Exported color   /   Untextured shape")
                wrapMode: Text.Wrap
                Layout.fillWidth: true
            }
            Image {
                objectName: "comparisonImage"
                Layout.fillWidth: true
                Layout.fillHeight: true
                fillMode: Image.PreserveAspectFit
                asynchronous: true
                source: sourceComparison.visible && window.resultInfo.comparisonRoles.includes(comparisonRole.currentText)
                        ? controller.photoUrl(window.resultInfo.directory + "/comparisons/" + comparisonRole.currentText + ".png") : ""
            }
        }
    }
    StudioAbout { id: about }

    Action {
        id: createAction
        text: qsTr("New project…")
        shortcut: StandardKey.New
        enabled: controller.connected && !window.busy
        onTriggered: newProject.open()
    }
    Action {
        id: openAction
        text: qsTr("Open project…")
        shortcut: StandardKey.Open
        enabled: controller.connected && !window.busy
        onTriggered: openProject.open()
    }
    Action {
        id: settingsAction
        text: qsTr("Settings…")
        onTriggered: settings.open()
    }

    header: ToolBar {
        height: Studio.header
        background: Rectangle {
            color: Studio.app
            Rectangle {
                anchors.bottom: parent.bottom
                width: parent.width
                height: 1
                color: Studio.divider
            }
        }
        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 12
            anchors.rightMargin: 12
            spacing: 12
            Item {
                Layout.preferredWidth: 29
                Layout.preferredHeight: 28
                Image {
                    anchors.centerIn: parent
                    width: 40
                    height: 40
                    source: "brand/obliqforge_mark.png"
                    sourceSize.width: 128
                    sourceSize.height: 128
                    fillMode: Image.PreserveAspectFit
                }
            }
            Label {
                text: "ObliqForge"
                font.pointSize: 15
                font.weight: Font.DemiBold
            }
            Rectangle {
                Layout.preferredHeight: 21
                implicitWidth: 1
                color: Studio.divider
            }
            MenuBar {
                background: Rectangle {
                    color: Studio.app
                }
                Menu {
                    title: qsTr("&File")
                    StudioMenuItem {
                        action: createAction
                    }
                    StudioMenuItem {
                        action: openAction
                    }
                    StudioMenuItem {
                        text: qsTr("Open portable LOD…")
                        enabled: !window.busy
                        onTriggered: portableFile.open()
                    }
                    MenuSeparator {}
                    StudioMenuItem {
                        text: qsTr("Export selected result…")
                        enabled: !window.busy && !window.blockedExportReason
                        onTriggered: window.openExport()
                    }
                    MenuSeparator {}
                    StudioMenuItem {
                        text: qsTr("Exit")
                        onTriggered: window.close()
                    }
                }
                Menu {
                    title: qsTr("&Edit")
                    StudioMenuItem {
                        action: settingsAction
                    }
                    StudioMenuItem {
                        text: qsTr("Photo masks…")
                        enabled: !!controller.projectId && !!controller.maskTransferRoot && !window.busy
                        onTriggered: photoMaskPanel.open()
                    }
                }
                Menu {
                    title: qsTr("&View")
                    StudioMenuItem {
                        text: window.showSources ? qsTr("Hide source photos") : qsTr("Show source photos")
                        enabled: !!controller.projectId
                        onTriggered: {
                            if (window.showSources)
                                window.photoCollapsed = true;
                            else
                                window.revealSourcePhotos();
                        }
                    }
                    StudioMenuItem {
                        text: qsTr("Tasks")
                        onTriggered: tasks.show(0)
                    }
                    StudioMenuItem {
                        text: qsTr("Results")
                        onTriggered: window.showResults()
                    }
                    StudioMenuItem {
                        text: qsTr("Logs")
                        onTriggered: tasks.show(2)
                    }
                    MenuSeparator {}
                    StudioMenuItem {
                        text: qsTr("Reset layout")
                        onTriggered: window.resetLayout()
                    }
                }
                Menu {
                    title: qsTr("&Help")
                    StudioMenuItem {
                        objectName: "studioSetupGuideAction"
                        text: qsTr("Getting started")
                        enabled: controller.hasRuntime
                        onTriggered: firstRun.present()
                    }
                    StudioMenuItem {
                        text: qsTr("About ObliqForge")
                        onTriggered: about.open()
                    }
                }
            }
            Item {
                Layout.fillWidth: true
            }
            StudioButton {
                objectName: "openWorkspaceTools"
                action: settingsAction
                text: ""
                glyph: "settings"
                hint: qsTr("Settings")
                Accessible.name: qsTr("Settings")
                flat: true
            }
        }
    }

    SplitView {
        id: vertical
        anchors.fill: parent
        orientation: Qt.Vertical
        handle: Rectangle {
            implicitHeight: tasks.expanded ? 4 : 1
            color: SplitHandle.hovered && tasks.expanded ? Studio.focus : Studio.divider
        }
        Item {
            SplitView.fillHeight: true
            SplitView.minimumHeight: 205
            SplitView {
                id: workspace
                objectName: "studioWorkspace"
                anchors.fill: parent
                visible: window.workspaceOpen && !newProject.visible
                handle: Rectangle {
                    implicitWidth: 4
                    color: SplitHandle.hovered || SplitHandle.pressed ? Studio.focus : Studio.divider
                }
                onResizingChanged: if (!resizing && window.showSources && !window.compact) {
                    window.savedPhotos = sources.width;
                    window.savedInspector = inspector.width;
                    controller.saveStudioLayout({
                        photos: sources.width,
                        inspector: inspector.width,
                        drawer: tasks.expanded ? tasks.height : window.drawerHeight
                    });
                }
                StudioPhotos {
                    id: sources
                    objectName: "studioSources"
                    visible: window.showSources
                    SplitView.preferredWidth: 240
                    SplitView.minimumWidth: 200
                    SplitView.maximumWidth: 360
                    projectName: window.projectName
                    busy: window.busy
                    showPhotoControls: inspectorTabs.currentIndex !== 0
                    assignments: window.assignments
                    referenceMode: build.useReferences
                    onNewProject: newProject.open()
                    onOpenProject: openProject.open()
                    onOpenMasks: photoMaskPanel.open()
                    onCollapse: window.photoCollapsed = true
                    onPhotoChosen: centerPane.showPhoto()
                }
                StudioViewer {
                    id: centerPane
                    objectName: "studioViewer"
                    SplitView.fillWidth: true
                    SplitView.minimumWidth: 96
                    photo: sources.selectedPhoto
                    photoAvailable: photoWorkspace.photosReady && photoWorkspace.photos.length > 0
                    photoAssignment: build.useReferences ? (window.assignments.slots || []).find(item => item.photo.image_id === sources.photoId) : null
                    onChoosePhoto: {
                        inspectorTabs.setCurrentIndex(1);
                        sources.chooseFirst();
                    }
                    photosHidden: !window.showSources && !window.optimizerActive
                    emptyModelHint: window.optimizerActive ? qsTr("Import an FBX or GLB in Optimize, or open a result.") : qsTr("Build a model or choose a completed result.")
                    resultInfo: window.resultInfo
                    previous: window.usableResult && (window.busy || build.reconstructedSettingsChanged)
                    onRevealPhotos: window.revealSourcePhotos()
                }
                Rectangle {
                    id: inspector
                    objectName: "studioInspector"
                    SplitView.preferredWidth: window.compact ? 280 : 320
                    SplitView.minimumWidth: 280
                    SplitView.maximumWidth: window.compact ? 300 : 440
                    color: Studio.panel
                    ColumnLayout {
                        anchors.fill: parent
                        spacing: 0
                        TabBar {
                            id: inspectorTabs
                            objectName: "studioInspectorTabs"
                            Layout.fillWidth: true
                            background: Rectangle {
                                color: Studio.panel
                            }
                            StudioTab {
                                width: implicitWidth
                                text: qsTr("Optimize")
                                enabled: !!controller.projectId && controller.gameOptimizationAvailable
                            }
                            StudioTab {
                                width: implicitWidth
                                text: qsTr("Photos")
                                enabled: !!controller.projectId
                            }
                            StudioTab {
                                width: implicitWidth
                                text: qsTr("Prepare")
                            }
                        }
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: 1
                            color: Studio.divider
                        }
                        StackLayout {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            Layout.margins: 12
                            currentIndex: controller.projectId ? inspectorTabs.currentIndex : 2
                            ScrollView {
                                id: optimizePanel
                                objectName: "gameOptimizationPanel"
                                property bool advanced: false
                                readonly property var latestBuild: controller.jobs.find(job => job.type === "optimize_game_asset"
                                    && job.params?.source_artifact_id === importedSource.currentValue && job.params?.mesh_profile === gamePreset.currentValue)
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                contentWidth: availableWidth
                                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                                clip: true
                                ColumnLayout {
                                    width: optimizePanel.availableWidth
                                    spacing: 8
                                    Label {
                                        text: qsTr("Source model")
                                        font.weight: Font.DemiBold
                                    }
                                    StudioButton {
                                        objectName: "importGameMeshButton"
                                        text: qsTr("Import 3D model…")
                                        Layout.fillWidth: true
                                        enabled: !window.busy && controller.gameOptimizationAvailable
                                        onClicked: modelFile.open()
                                    }
                                    Label {
                                        text: qsTr("Use a static FBX or GLB. Embed any textures in the model file.")
                                        Layout.fillWidth: true
                                        color: Studio.secondary
                                        wrapMode: Text.Wrap
                                    }
                                    StudioCombo {
                                        id: importedSource
                                        property string sourceId: ""
                                        property int sourceIndex: model.findIndex(entry => entry.artifact_id === sourceId)
                                        model: controller.artifacts.filter(entry => entry.method === "external_mesh" && entry.effective_usability !== false)
                                        visible: count > 0
                                        currentIndex: count > 0 ? Math.max(0, sourceIndex) : -1
                                        textRole: "source_name"
                                        valueRole: "artifact_id"
                                        Layout.fillWidth: true
                                        onActivated: sourceId = currentValue
                                    }
                                    StudioButton {
                                        text: qsTr("View source mesh")
                                        visible: importedSource.visible
                                        onClicked: controller.openArtifact(importedSource.currentValue)
                                    }
                                    Label {
                                        text: qsTr("Optimization preset")
                                        font.weight: Font.DemiBold
                                    }
                                    StudioCombo {
                                        id: gamePreset
                                        objectName: "gameOptimizationPreset"
                                        Layout.fillWidth: true
                                        model: [{ label: qsTr("Quality"), key: "quality" }, { label: qsTr("Balanced"), key: "balanced" }, { label: qsTr("Game ready"), key: "game" }]
                                        textRole: "label"
                                        valueRole: "key"
                                        currentIndex: 2
                                    }
                                    Label {
                                        text: [qsTr("Start with the full mesh and bake 4K maps. If needed, try a lighter mesh for valid UVs."), qsTr("Reduce the mesh and bake 2K maps."), qsTr("Aim for a smaller mesh and 1K maps. Geometry checks may retain more triangles.")][gamePreset.currentIndex] || ""
                                        Layout.fillWidth: true
                                        color: Studio.secondary
                                        wrapMode: Text.Wrap
                                    }
                                    StudioButton {
                                        text: qsTr("Triangle limit and map size")
                                        glyph: optimizePanel.advanced ? "down" : "right"
                                        onClicked: optimizePanel.advanced = !optimizePanel.advanced
                                    }
                                    TextField {
                                        id: gameTriangleLimit
                                        visible: optimizePanel.advanced
                                        Layout.fillWidth: true
                                        placeholderText: qsTr("Triangle limit (optional)")
                                        inputMethodHints: Qt.ImhDigitsOnly
                                        validator: IntValidator { bottom: 500; top: 1000000 }
                                    }
                                    StudioCombo {
                                        id: gameTextureSize
                                        visible: optimizePanel.advanced
                                        Layout.fillWidth: true
                                        model: [{ label: qsTr("Preset map size"), size: 0 }, { label: "1024 × 1024", size: 1024 },
                                            { label: "2048 × 2048", size: 2048 }, { label: "4096 × 4096", size: 4096 }]
                                        textRole: "label"
                                        valueRole: "size"
                                    }
                                    StudioButton {
                                        objectName: "runGameOptimizationButton"
                                        text: qsTr("Optimize and bake")
                                        highlighted: true
                                        Layout.fillWidth: true
                                        enabled: !window.busy && importedSource.count > 0 && controller.gameOptimizationAvailable
                                            && (gameTriangleLimit.text === "" || (gameTriangleLimit.acceptableInput && /^[0-9]+$/.test(gameTriangleLimit.text)))
                                        onClicked: controller.optimizeGameAsset(importedSource.currentValue, gamePreset.currentValue,
                                            gameTextureSize.currentValue || 0, Number(gameTriangleLimit.text))
                                    }
                                    Label {
                                        readonly property var result: openGameResult.result?.result
                                        visible: !!result
                                        Layout.fillWidth: true
                                        wrapMode: Text.Wrap
                                        text: result ? qsTr("%1 → %2 triangles · %3").arg(Studio.count(result.source_triangles))
                                            .arg(Studio.count(result.actual_triangles)).arg(Studio.quality(result.quality_status)) : ""
                                        color: Studio.qualityColor(result?.quality_status)
                                    }
                                    StudioButton {
                                        id: openGameResult
                                        readonly property var result: controller.jobs.find(job => job.type === "optimize_game_asset"
                                            && job.state === "succeeded" && job.params?.source_artifact_id === importedSource.currentValue
                                            && job.params?.mesh_profile === gamePreset.currentValue)
                                        text: qsTr("Open optimized result")
                                        Layout.fillWidth: true
                                        visible: !!result
                                        onClicked: controller.openArtifact(result.result.artifact_id)
                                    }
                                    StudioButton {
                                        text: qsTr("View optimization error…")
                                        Layout.fillWidth: true
                                        visible: ["failed", "interrupted"].includes(optimizePanel.latestBuild?.state)
                                        onClicked: tasks.showLog(optimizePanel.latestBuild.job_id)
                                    }
                                    StudioButton {
                                        objectName: "compareOptimizationSource"
                                        text: window.optimizationComparisonSource ? qsTr("Compare to source") : qsTr("Back to optimized")
                                        Layout.fillWidth: true
                                        visible: !!window.optimizationComparisonSource || !!window.optimizationComparisonResult
                                        enabled: window.usableResult && !viewer.loading && !window.optimizationComparisonPending
                                        onClicked: window.toggleOptimizationComparison()
                                    }
                                    StudioButton {
                                        text: qsTr("Export selected result…")
                                        Layout.fillWidth: true
                                        enabled: window.usableResult && window.resultInfo.kind === "asset_export"
                                        onClicked: window.openExport()
                                    }
                                }
                            }
                            GuidedScan {
                                id: build
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                assignments: window.assignments
                                activeJob: window.activeJob
                                busy: window.busy
                                usableResult: window.usableResult
                                resultInfo: window.resultInfo
                                blockedExportReason: window.blockedExportReason
                                onTasksRequested: jobId => tasks.showLog(jobId)
                                onResultsRequested: window.showResultDetails()
                                onCompareRequested: sourceComparison.open()
                                onExportRequested: window.openExport()
                                onMasksRequested: photoMaskPanel.open()
                                onSetupToolsRequested: firstRun.configureTools()
                            }
                            ColumnLayout {
                                spacing: 8
                                Label {
                                    visible: window.preparationSection < 0
                                    text: qsTr("Prepare model")
                                    font.pointSize: Studio.sectionPt
                                    font.weight: Font.DemiBold
                                }
                                StudioButton {
                                    visible: window.preparationSection >= 0
                                    text: qsTr("All tools")
                                    glyph: "left"
                                    flat: true
                                    onClicked: window.preparationSection = -1
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: window.selectedTool?.label || (window.usableResult ? qsTr("Selected result") + " · " + window.resultInfo.title : lodView.hasSet ? qsTr("Portable LOD set") : qsTr("Choose a result to prepare"))
                                    wrapMode: Text.Wrap
                                    color: window.selectedTool ? Studio.text : Studio.secondary
                                    font.weight: window.selectedTool ? Font.DemiBold : Font.Normal
                                }
                                ScrollView {
                                    id: prepareScroll
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    clip: true
                                    contentWidth: availableWidth
                                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                                    Connections {
                                        target: window
                                        function onPreparationSectionChanged() {
                                            if (prepareScroll.contentItem)
                                                prepareScroll.contentItem.contentY = 0;
                                        }
                                    }
                                    ColumnLayout {
                                        width: prepareScroll.availableWidth
                                        spacing: 8
                                        Rectangle {
                                            Layout.fillWidth: true
                                            implicitHeight: 1
                                            color: Studio.divider
                                            visible: window.preparationSection < 0
                                        }
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            visible: window.preparationSection < 0
                                            spacing: 0
                                            Repeater {
                                                model: window.preparationTools
                                                delegate: AbstractButton {
                                                    id: toolRow
                                                    required property var modelData
                                                    Layout.fillWidth: true
                                                    implicitHeight: modelData.subtitle ? 48 : 40
                                                    hoverEnabled: true
                                                    text: modelData.label
                                                    Accessible.description: modelData.hint
                                                    enabled: modelData.section === 9 || controller.processingAvailable || (modelData.section === 5 && centerPane.hasModel)
                                                    onClicked: window.preparationSection = modelData.section
                                                    contentItem: RowLayout {
                                                        spacing: 12
                                                        StudioIcon {
                                                            name: toolRow.modelData.glyph
                                                            ink: toolRow.enabled ? Studio.text : Studio.disabled
                                                        }
                                                        ColumnLayout {
                                                            Layout.fillWidth: true
                                                            spacing: 2
                                                            Label {
                                                                Layout.fillWidth: true
                                                                text: toolRow.text
                                                                elide: Text.ElideRight
                                                            }
                                                            Label {
                                                                Layout.fillWidth: true
                                                                text: toolRow.modelData.subtitle || ""
                                                                visible: !!text
                                                                color: Studio.secondary
                                                                font.pointSize: Studio.secondaryPt
                                                                elide: Text.ElideRight
                                                            }
                                                        }
                                                        StudioIcon {
                                                            name: "right"
                                                            ink: Studio.secondary
                                                        }
                                                    }
                                                    background: Rectangle {
                                                        color: toolRow.hovered || toolRow.down ? Studio.raised : "transparent"
                                                        border.width: toolRow.visualFocus ? 2 : 0
                                                        border.color: Studio.focus
                                                        Rectangle {
                                                            anchors.bottom: parent.bottom
                                                            width: parent.width
                                                            height: 1
                                                            color: Studio.divider
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                        StudioResultSummary {
                                            Layout.fillWidth: true
                                            Layout.topMargin: 12
                                            visible: window.preparationSection < 0 && window.usableResult
                                            compact: true
                                            result: window.resultInfo
                                            onDetailsRequested: window.showResultDetails()
                                            onCompareRequested: sourceComparison.open()
                                        }
                                        Label {
                                            Layout.fillWidth: true
                                            visible: window.preparationSection < 0 && !controller.processingAvailable
                                            text: qsTr("Mesh preparation requires a connected worker with processing tools.")
                                            wrapMode: Text.Wrap
                                            color: Studio.secondary
                                        }
                                        Label {
                                            Layout.fillWidth: true
                                            visible: !!window.selectedTool
                                            text: window.selectedTool?.hint || ""
                                            wrapMode: Text.Wrap
                                            color: Studio.secondary
                                            font.pointSize: Studio.secondaryPt
                                        }
                                        StudioButton {
                                            objectName: "studioInspectExistingUv"
                                            Layout.fillWidth: true
                                            visible: window.preparationSection === 5 && centerPane.hasModel
                                            text: qsTr("View existing texture and UV")
                                            onClicked: centerPane.showUv()
                                        }
                                        Label {
                                            Layout.fillWidth: true
                                            visible: window.preparationSection === 5 && window.usableResult && !preparationForm.uvSource()
                                            text: qsTr("To create another layout, clean up the mesh and open a triangle or quad variant.")
                                            wrapMode: Text.Wrap
                                            color: Studio.secondary
                                        }
                                        ProcessingPanel {
                                            id: preparationForm
                                            Layout.fillWidth: true
                                            section: window.preparationSection
                                            externalAction: true
                                            visible: !!window.selectedTool && section !== 9
                                            enabled: !window.busy
                                        }
                                        LodPanel {
                                            id: lodTools
                                            Layout.fillWidth: true
                                            externalAction: true
                                            visible: window.preparationSection === 9
                                            enabled: !window.busy
                                        }
                                        ColumnLayout {
                                            id: prepareActionSlot
                                            Layout.fillWidth: true
                                        }
                                        ColumnLayout {
                                            id: prepareFolderSlot
                                            Layout.fillWidth: true
                                        }
                                    }
                                }
                                StudioButton {
                                    objectName: "studioPrepareAction"
                                    visible: !!window.preparationAction
                                    Layout.fillWidth: true
                                    highlighted: true
                                    text: window.preparationAction?.text || ""
                                    enabled: !window.busy && !!window.preparationAction && window.preparationAction.enabled
                                    onClicked: window.preparationAction.clicked()
                                }
                                StudioButton {
                                    parent: inspector.height >= 620 && window.preparationSection < 0 ? prepareActionSlot : prepareFooter
                                    objectName: "studioPrepareExport"
                                    visible: !window.preparationAction && !window.blockedExportReason
                                    Layout.fillWidth: true
                                    highlighted: true
                                    glyph: "export"
                                    Layout.topMargin: inspector.height >= 620 && window.preparationSection < 0 ? 8 : 0
                                    text: qsTr("Export…")
                                    enabled: !window.busy
                                    onClicked: window.openExport()
                                }
                                ColumnLayout {
                                    id: prepareFooter
                                    Layout.fillWidth: true
                                    spacing: 0
                                    StudioButton {
                                        objectName: "guidedOpenFiles"
                                        parent: inspector.height >= 620 && window.preparationSection < 0 ? prepareFolderSlot : prepareFooter
                                        visible: window.usableResult && !!window.resultInfo.directory
                                        Layout.fillWidth: true
                                        text: qsTr("Open result folder")
                                        flat: true
                                        linkStyle: true
                                        onClicked: controller.showModelFiles()
                                    }
                                }
                            }
                        }
                    }
                }
            }
            Rectangle {
                anchors.fill: parent
                color: Studio.viewport
                visible: !window.workspaceOpen || newProject.visible
                ColumnLayout {
                    anchors.centerIn: parent
                    width: Math.min(370, parent.width - 32)
                    spacing: 12
                    Image {
                        Layout.alignment: Qt.AlignHCenter
                        Layout.preferredWidth: 76
                        Layout.preferredHeight: 76
                        source: "brand/obliqforge_mark.png"
                        sourceSize.width: 152
                        sourceSize.height: 152
                    }
                    Label {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignHCenter
                        objectName: "studioWelcomeTitle"
                        text: qsTr("Optimize a game model")
                        font.pointSize: 16
                        font.weight: Font.DemiBold
                        wrapMode: Text.Wrap
                    }
                    Label {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignHCenter
                        color: Studio.secondary
                        objectName: "studioWelcomeDescription"
                        text: controller.connected ? (controller.gameOptimizationAvailable ? qsTr("Create a project and import a static FBX or GLB.") : qsTr("Create or open an asset project")) : controller.hasRuntime ? (Studio.startupLabel(controller.startupStatus) || qsTr("Waiting for the local worker…")) : qsTr("Open a portable LOD set from File.")
                        wrapMode: Text.Wrap
                    }
                    StudioButton {
                        objectName: "studioWelcomeNew"
                        action: createAction
                        text: qsTr("New project")
                        highlighted: true
                        Layout.fillWidth: true
                    }
                    StudioButton {
                        action: openAction
                        text: qsTr("Open project")
                        Layout.fillWidth: true
                    }
                    StudioButton {
                        text: qsTr("Start local worker")
                        visible: controller.hasRuntime && !controller.connected && (!controller.startupStatus || !!controller.error)
                        Layout.fillWidth: true
                        onClicked: studioSetup.startWorker()
                    }
                    StudioButton {
                        text: qsTr("Getting started")
                        flat: true
                        visible: controller.hasRuntime
                        Layout.fillWidth: true
                        onClicked: firstRun.present()
                    }
                }
            }
        }
        StudioTasks {
            id: tasks
            objectName: "studioActivity"
            activeJob: window.activeJob
            visibleError: window.visibleError
            SplitView.minimumHeight: Studio.status + 1
            SplitView.maximumHeight: expanded ? Math.max(Studio.status + 1, vertical.height - 208) : Studio.status + 1
            SplitView.preferredHeight: expanded ? window.drawerHeight : Studio.status + 1
            onExpandedChanged: SplitView.preferredHeight = expanded ? window.drawerHeight : Studio.status + 1
        }
        onResizingChanged: if (!resizing && tasks.expanded) {
            window.drawerHeight = tasks.height;
            controller.saveStudioLayout({
                photos: window.showSources && !window.compact ? sources.width : window.savedPhotos,
                inspector: !window.compact ? inspector.width : window.savedInspector,
                drawer: window.drawerHeight
            });
        }
    }
    property int drawerHeight: 220
    property int savedPhotos: 240
    property int savedInspector: 320
    Component.onCompleted: {
        if (studioSetup.showOnLaunch)
            Qt.callLater(firstRun.present);
        const saved = controller.studioLayout();
        if (Number.isFinite(saved.photos))
            savedPhotos = Math.min(360, Math.max(200, saved.photos));
        if (Number.isFinite(saved.inspector))
            savedInspector = Math.min(440, Math.max(280, saved.inspector));
        if (Number.isFinite(saved.drawer))
            drawerHeight = Math.max(100, saved.drawer);
        sources.SplitView.preferredWidth = savedPhotos;
        inspector.SplitView.preferredWidth = compact ? 280 : savedInspector;
    }
    onCompactChanged: inspector.SplitView.preferredWidth = compact ? 280 : savedInspector
}
