import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: panel
    objectName: "guidedScan"
    required property var assignments
    required property var activeJob
    required property bool busy
    required property bool usableResult
    required property var resultInfo
    required property string blockedExportReason
    signal tasksRequested(string jobId)
    signal resultsRequested
    signal compareRequested
    signal exportRequested
    signal masksRequested
    signal setupToolsRequested

    readonly property bool useReferences: method.currentIndex === 0
    readonly property bool labeledViews: photoWorkspace.photosReady && !assignments.error
    readonly property int photoCount: photoWorkspace.photos.length
    readonly property string profileKey: Studio.scanProfileKey(controller, false)
    readonly property bool profileVisible: useReferences ? controller.referenceMeshProfilesAvailable : controller.scanMeshProfilesAvailable
    readonly property bool validLimit: !customize.checked || !triangles.text.length || (/^[0-9]+$/.test(triangles.text) && triangles.acceptableInput)
    readonly property bool calibrationEnabled: useReferences && controller.referenceCalibrationAvailable && calibratedViews.checked
    readonly property bool calibrationValuesValid: referenceWidth.validMeasurement && referenceDepth.validMeasurement
        && referenceHeight.validMeasurement && referenceFrameWidth.validMeasurement
    readonly property real referenceLongestSide: Math.max(referenceWidth.measurement, referenceDepth.measurement, referenceHeight.measurement)
    readonly property real referenceShortestSide: Math.min(referenceWidth.measurement, referenceDepth.measurement, referenceHeight.measurement)
    readonly property string calibrationBlock: !calibrationEnabled ? ""
        : assignments.partial || assignments.assigned !== 8 ? qsTr("Calibrated mode needs the eight standard views. Remove any high-angle view.")
        : !calibrationValuesValid ? qsTr("Enter all four positive measurements in millimeters.")
        : referenceLongestSide >= 100000000 || referenceShortestSide / referenceLongestSide < 0.05 ? qsTr("The longest side must be below 100,000,000 mm, and each side must be at least 5% of the longest.")
        : referenceFrameWidth.measurement <= Math.hypot(referenceWidth.measurement, referenceDepth.measurement) ? qsTr("Frame width must exceed the object's footprint diagonal.")
        : ""
    readonly property string buildType: useReferences ? "build_reference_model" : controller.scanMeshProfilesAvailable ? "build_scan_model" : "reconstruct"
    readonly property var lastScan: controller.jobs.find(job => !job.parent_job_id && job.type === buildType)
    readonly property var completedBuild: controller.jobs.find(job => !job.parent_job_id && job.type === buildType && job.state === "succeeded")
    readonly property string finishedArtifactId: completedBuild ? artifactOf(completedBuild) : ""
    readonly property bool canOpenFinished: !!finishedArtifactId && controller.artifacts.some(artifact => artifact.artifact_id === finishedArtifactId && artifact.state === "ready" && artifact.effective_usability !== false)
    readonly property string buildBlock: !controller.connected ? qsTr("Connect to the local worker to build.") : !controller.projectId ? qsTr("Create or open a project.") : !photoWorkspace.photosReady ? (photoWorkspace.error || qsTr("Reading project photos…")) : !photoCount ? qsTr("Add photos to get started.") : useReferences && !controller.referenceModelsAvailable ? qsTr("The connected worker does not provide reference builds.") : useReferences && !labeledViews ? (assignments.error || qsTr("Add front, back, left-front and right-front views.")) : !useReferences && photoCount < 3 ? qsTr("Add at least 3 overlapping photos.") : !useReferences && !profileKey ? qsTr("Photo tools are unavailable. Open Getting started in Help to check the setup.") : profileVisible && !validLimit ? qsTr("Enter a triangle limit from 500 to 1,000,000.") : calibrationBlock

    // A manual choice lasts for the current project. Otherwise follow its loaded photographs.
    property int selectedMethod: -1
    property string autoOpenJob: ""
    property double selectionAtSubmit: 0
    property string draftAtSubmit: ""
    property string selectedDraft: ""
    property string selectedDraftId: ""
    readonly property string photoSignature: photoWorkspace.photosReady ? photoWorkspace.photos.map(photo => photo.image_id).sort().join("/") : ""
    readonly property string draftSignature: JSON.stringify([buildType, meshOptions(), calibrationEnabled, photoSignature])
    readonly property bool reconstructedSettingsChanged: {
        if (!usableResult)
            return false;
        if (selectedDraftId === controller.selectedArtifactId && selectedDraft && photoWorkspace.photosReady && draftSignature !== selectedDraft)
            return true;
        const params = (resultInfo.job || {}).params || {};
        if (resultInfo.profile && profileVisible && resultInfo.profile !== preset.currentValue)
            return true;
        if (resultInfo.buildType && resultInfo.buildType !== buildType)
            return true;
        const options = meshOptions();
        if (resultInfo.buildType === "build_reference_model" && useReferences && controller.referenceCalibrationAvailable
                && JSON.stringify(calibrationValues(params.reference_calibration))
                    !== JSON.stringify(calibrationValues(options.reference_calibration)))
            return true;
        if (resultInfo.job && resultInfo.buildType && profileVisible) {
            return (params.triangle_limit || 0) !== (options.triangle_limit || 0) || (params.texture_size || 0) !== (options.texture_size || 0) || (photoWorkspace.photosReady && typeof resultInfo.job.photo_count === "number" && resultInfo.job.photo_count !== photoCount);
        }
        return false;
    }
    readonly property bool exportFirst: usableResult && !reconstructedSettingsChanged && !blockedExportReason
    readonly property bool pinActions: height < (busy ? 410 : 580) || advanced.checked && !busy
    readonly property string buildMessage: busy ? "" : buildBlock || (reconstructedSettingsChanged ? qsTr("Settings changed — rebuild to apply") : usableResult ? blockedExportReason : "")
    readonly property string readiness: useReferences ? qsTr("%1 reference views assigned").arg(assignments.assigned || 0) : photoCount === 1 ? qsTr("1 source photo") : qsTr("%1 source photos").arg(photoCount)
    readonly property bool buildRunning: ["build_scan_model", "build_reference_model", "reconstruct"].includes(activeJob?.type)

    function artifactOf(job) {
        return job.artifact_id || (job.result || {}).artifact_id || "";
    }
    function calibrationValues(calibration) {
        return calibration ? [calibration.width_mm, calibration.depth_mm, calibration.height_mm, calibration.frame_width_mm] : [];
    }
    function meshOptions() {
        const options = {};
        if (profileVisible) {
            options.mesh_profile = preset.currentValue;
            if (customize.checked && triangles.text.length)
                options.triangle_limit = Number(triangles.text);
            if (customize.checked && texture.currentIndex > 0)
                options.texture_size = Number(texture.currentText);
        }
        if (calibrationEnabled && !calibrationBlock)
            options.reference_calibration = {
                width_mm: referenceWidth.measurement,
                depth_mm: referenceDepth.measurement,
                height_mm: referenceHeight.measurement,
                frame_width_mm: referenceFrameWidth.measurement
            };
        return options;
    }
    component MeasurementField: TextField {
        property string measurementLabel
        readonly property real measurement: Number(text.replace(",", "."))
        readonly property bool validMeasurement: /^(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)$/.test(text)
            && Number.isFinite(measurement) && measurement > 0
        Accessible.name: measurementLabel
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        maximumLength: 14
        inputMethodHints: Qt.ImhFormattedNumbersOnly
        selectByMouse: true
    }
    function submit() {
        if (buildType !== "reconstruct") {
            if (controller.blenderLocation.executable_verified === undefined)
                controller.inspectBlenderLocation();
            if (!controller.blenderLocation.executable_verified) {
                setupToolsRequested();
                return;
            }
        }
        selectionAtSubmit = controller.selectionRevision;
        draftAtSubmit = draftSignature;
        if (useReferences)
            controller.buildReferenceModel(meshOptions());
        else if (controller.scanMeshProfilesAvailable)
            controller.buildScanModel(profileKey, "custom", meshOptions());
        else
            controller.reconstruct(profileKey, "custom");
    }
    function observeResult() {
        if (autoOpenJob) {
            const job = controller.jobs.find(entry => entry.job_id === autoOpenJob);
            if (job && ["failed", "cancelled", "interrupted"].includes(job.state))
                autoOpenJob = "";
            if (job && job.state === "succeeded") {
                const id = artifactOf(job);
                const record = controller.artifacts.find(artifact => artifact.artifact_id === id);
                if (record) {
                    autoOpenJob = "";
                    if (record.state === "ready" && record.effective_usability !== false && !controller.artifactPending && controller.selectionRevision === selectionAtSubmit) {
                        selectedDraft = draftAtSubmit;
                        selectedDraftId = id;
                        controller.openArtifact(id);
                    }
                }
            }
        }
        if (photoWorkspace.photosReady && controller.selectedArtifactId && controller.selectedArtifactId !== selectedDraftId) {
            selectedDraftId = controller.selectedArtifactId;
            selectedDraft = draftSignature;
        }
    }
    Connections {
        target: controller
        function onChanged() {
            panel.observeResult();
        }
        function onScanAccepted(project, job) {
            if (project === controller.projectId && panel.draftAtSubmit)
                panel.autoOpenJob = job;
        }
        function onProjectChanged() {
            panel.selectedMethod = -1;
            panel.autoOpenJob = "";
            panel.draftAtSubmit = "";
            panel.selectedDraft = "";
            panel.selectedDraftId = "";
            preset.currentIndex = 0;
            customize.checked = false;
            triangles.clear();
            texture.currentIndex = 0;
            calibratedViews.checked = false;
            referenceWidth.clear();
            referenceDepth.clear();
            referenceHeight.clear();
            referenceFrameWidth.clear();
        }
    }
    Connections {
        target: photoWorkspace
        function onChanged() {
            panel.observeResult();
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        ScrollView {
            id: scroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            clip: true
            ColumnLayout {
                width: scroll.availableWidth
                spacing: 12
                ColumnLayout {
                    visible: !panel.activeJob && !controller.submittingOperation
                    Layout.fillWidth: true
                    spacing: 8
                    Label {
                        text: qsTr("Build setup")
                        font.pointSize: Studio.sectionPt
                        font.weight: Font.DemiBold
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12
                        Label {
                            text: qsTr("Method")
                            Layout.preferredWidth: 68
                        }
                        StudioCombo {
                            id: method
                            objectName: "guidedMethod"
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            Layout.minimumHeight: Studio.control
                            model: ["references", "photos"]
                            optionLabel: index => index === 0 ? qsTr("Reference views") : qsTr("Photo set")
                            currentIndex: panel.selectedMethod >= 0 ? panel.selectedMethod : panel.labeledViews ? 0 : 1
                            onActivated: index => panel.selectedMethod = index
                        }
                    }
                    Label {
                        text: panel.useReferences ? (panel.assignments.partial ? qsTr("Approximate shape. Missing sides limit depth and texture coverage.") : qsTr("Approximate shape from silhouettes")) : qsTr("Use overlapping photographs of the same object") + (panel.profileKey && panel.profileKey === controller.portableCpuProfile ? "\n" + Studio.portableScanLabel() : "")
                        Layout.fillWidth: true
                        Layout.leftMargin: 80
                        wrapMode: Text.Wrap
                        color: Studio.secondary
                        font.pointSize: Studio.secondaryPt
                    }
                    Label {
                        text: qsTr("Quality preset")
                        font.weight: Font.DemiBold
                        Layout.topMargin: 8
                        visible: panel.profileVisible
                    }
                    ComboBox {
                        id: preset
                        objectName: "guidedMeshProfile"
                        visible: false
                        model: ["balanced", "game", "quality"]
                        currentIndex: 0
                    }
                    ButtonGroup {
                        id: presets
                    }
                    Rectangle {
                        objectName: "studioQualityPresets"
                        visible: panel.profileVisible
                        Layout.fillWidth: true
                        implicitHeight: presetRows.implicitHeight + 2
                        color: Studio.viewport
                        border.color: Studio.divider
                        radius: Studio.radius
                        ColumnLayout {
                            id: presetRows
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 1
                            spacing: 0
                            Repeater {
                                model: [2, 0, 1]
                                delegate: RadioButton {
                                    id: choice
                                    required property int modelData
                                    Layout.fillWidth: true
                                    implicitHeight: Studio.control
                                    text: Studio.profile(preset.model[modelData])
                                    checked: preset.currentIndex === modelData
                                    ButtonGroup.group: presets
                                    onClicked: preset.currentIndex = modelData
                                    spacing: 8
                                    leftPadding: 10
                                    indicator: Rectangle {
                                        x: choice.leftPadding
                                        y: (choice.height - height) / 2
                                        width: 16
                                        height: 16
                                        radius: 8
                                        color: "transparent"
                                        border.color: choice.checked ? Studio.accent : Studio.secondary
                                        Rectangle {
                                            anchors.centerIn: parent
                                            visible: choice.checked
                                            width: 8
                                            height: 8
                                            radius: 4
                                            color: Studio.accent
                                        }
                                    }
                                    contentItem: Label {
                                        text: choice.text
                                        leftPadding: 24
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                    }
                                    background: Rectangle {
                                        color: choice.checked ? Studio.selection : choice.hovered ? Studio.raised : "transparent"
                                        border.width: choice.visualFocus ? 2 : choice.checked ? 1 : 0
                                        border.color: choice.visualFocus ? Studio.focus : Studio.accent
                                    }
                                }
                            }
                        }
                    }
                    Label {
                        visible: panel.profileVisible
                        text: [
                            qsTr("Balance detail and file size."),
                            qsTr("Use a smaller mesh and textures for a game prop."),
                            qsTr("Use the highest detail and texture resolution of the three presets.")
                        ][preset.currentIndex] || ""
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: Studio.secondary
                        font.pointSize: Studio.secondaryPt
                    }
                    StudioButton {
                        id: advanced
                        objectName: "studioAdvanced"
                        text: qsTr("Advanced")
                        glyph: checked ? "down" : "right"
                        leftPadding: 4
                        checkable: true
                        flat: true
                    }
                    ColumnLayout {
                        visible: advanced.checked
                        Layout.fillWidth: true
                        spacing: 6
                        CheckBox {
                            id: customize
                            objectName: "guidedCustomizeMesh"
                            text: qsTr("Customize mesh limits")
                            visible: panel.profileVisible
                        }
                        Label {
                            text: qsTr("Maximum triangles")
                            visible: panel.profileVisible && customize.checked
                        }
                        TextField {
                            id: triangles
                            objectName: "guidedTriangleLimit"
                            visible: panel.profileVisible && customize.checked
                            Layout.fillWidth: true
                            placeholderText: qsTr("Automatic")
                            selectByMouse: true
                            maximumLength: 7
                            validator: IntValidator {
                                bottom: 500
                                top: 1000000
                                locale: "C"
                            }
                        }
                        Label {
                            text: panel.useReferences ? qsTr("Color texture size") : qsTr("Texture map size")
                            visible: panel.profileVisible && customize.checked
                        }
                        StudioCombo {
                            id: texture
                            objectName: "guidedTextureSize"
                            visible: panel.profileVisible && customize.checked
                            Layout.fillWidth: true
                            model: ["auto", "1024", "2048", "4096"]
                            optionLabel: (index, label) => index === 0 ? qsTr("Automatic") : label
                        }
                        ColumnLayout {
                            visible: panel.useReferences && controller.referenceCalibrationAvailable
                            Layout.fillWidth: true
                            spacing: 6
                            CheckBox {
                                id: calibratedViews
                                objectName: "guidedReferenceCalibration"
                                text: qsTr("Use calibrated orthographic views")
                                Layout.fillWidth: true
                            }
                            Label {
                                visible: calibratedViews.checked
                                Layout.fillWidth: true
                                text: qsTr("Use eight centered orthographic renders of one object at the same frame width. Keep the original framing. Use level 45° left and right oblique views.")
                                wrapMode: Text.Wrap
                                font.pointSize: Studio.secondaryPt
                                color: Studio.secondary
                            }
                            GridLayout {
                                visible: calibratedViews.checked
                                Layout.fillWidth: true
                                columns: 2
                                columnSpacing: 8
                                rowSpacing: 4
                                Label { text: referenceWidth.measurementLabel }
                                MeasurementField {
                                    id: referenceWidth
                                    objectName: "guidedReferenceWidth"
                                    measurementLabel: qsTr("Width (mm)")
                                }
                                Label { text: referenceDepth.measurementLabel }
                                MeasurementField {
                                    id: referenceDepth
                                    objectName: "guidedReferenceDepth"
                                    measurementLabel: qsTr("Depth (mm)")
                                }
                                Label { text: referenceHeight.measurementLabel }
                                MeasurementField {
                                    id: referenceHeight
                                    objectName: "guidedReferenceHeight"
                                    measurementLabel: qsTr("Height (mm)")
                                }
                                Label { text: referenceFrameWidth.measurementLabel }
                                MeasurementField {
                                    id: referenceFrameWidth
                                    objectName: "guidedReferenceFrameWidth"
                                    measurementLabel: qsTr("Frame width (mm)")
                                }
                            }
                        }
                        StudioReconstruction {
                            visible: !panel.useReferences
                            Layout.fillWidth: true
                            allowed: !panel.busy
                            onMasksRequested: panel.masksRequested()
                        }
                    }
                }
                ColumnLayout {
                    visible: !!panel.activeJob || controller.submittingOperation
                    Layout.fillWidth: true
                    spacing: 12
                    Label {
                        Layout.fillWidth: true
                        text: panel.buildRunning ? qsTr("Building model") : panel.activeJob ? Studio.jobName(panel.activeJob) : qsTr("Submitting task…")
                        font.pointSize: 16
                        font.weight: Font.DemiBold
                        wrapMode: Text.Wrap
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        text: panel.activeJob && controller.cancellingJob === panel.activeJob.job_id ? qsTr("Cancelling…") : Studio.runningText(panel.activeJob)
                    }
                    ProgressBar {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 8
                        palette.dark: Studio.accent
                        palette.midlight: Studio.divider
                        readonly property var percent: panel.activeJob?.progress?.percent
                        indeterminate: typeof percent !== "number"
                        from: 0
                        to: 100
                        value: indeterminate ? 0 : percent
                    }
                    StudioFacts {
                        Layout.fillWidth: true
                        visible: panel.buildRunning
                        facts: {
                            const job = panel.activeJob || {};
                            const references = job.type === "build_reference_model";
                            const referenceCount = Object.keys(job.reference_binding?.images || {}).length;
                            const rows = [
                                {
                                    label: qsTr("Method"),
                                    value: references ? qsTr("Reference views") : qsTr("Photo set")
                                },
                                {
                                    label: qsTr("Profile"),
                                    value: Studio.profile(job.params?.mesh_profile)
                                }
                            ];
                            if (references && referenceCount)
                                rows.push({
                                    label: qsTr("Source"),
                                    value: qsTr("%1 assigned views").arg(referenceCount)
                                });
                            else if (!references && typeof job.photo_count === "number")
                                rows.push({
                                    label: qsTr("Source"),
                                    value: qsTr("%1 photos").arg(job.photo_count)
                                });
                            return rows;
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        visible: panel.usableResult && panel.buildRunning
                        text: qsTr("The previous result remains available.")
                        color: Studio.secondary
                        wrapMode: Text.Wrap
                    }
                    ColumnLayout {
                        id: cancelSlot
                        Layout.fillWidth: true
                    }
                    StudioButton {
                        text: qsTr("View details")
                        flat: true
                        linkStyle: true
                        Layout.fillWidth: true
                        visible: !!panel.activeJob
                        onClicked: panel.tasksRequested(panel.activeJob.job_id)
                    }
                }
                ColumnLayout {
                    id: rebuildSlot
                    Layout.fillWidth: true
                    visible: panel.exportFirst && !panel.busy && !panel.pinActions
                }
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 1
                    color: Studio.divider
                    visible: !panel.busy || panel.usableResult && !panel.buildRunning
                }
                Label {
                    Layout.fillWidth: true
                    visible: !panel.busy && panel.usableResult || !panel.busy && !panel.buildBlock
                    text: panel.usableResult ? qsTr("Current result") : qsTr("Ready to build")
                    font.pointSize: Studio.sectionPt
                    font.weight: Font.DemiBold
                }
                StudioResultSummary {
                    Layout.fillWidth: true
                    visible: panel.usableResult && !panel.buildRunning
                    result: panel.resultInfo
                    onDetailsRequested: panel.resultsRequested()
                    onCompareRequested: panel.compareRequested()
                }
                Repeater {
                    model: panel.usableResult && !panel.buildRunning ? panel.resultInfo.referenceWarnings || [] : []
                    delegate: Label {
                        required property string modelData
                        Layout.fillWidth: true
                        text: modelData
                        color: Studio.warning
                        wrapMode: Text.Wrap
                        font.pointSize: Studio.secondaryPt
                    }
                }
                Label {
                    Layout.fillWidth: true
                    visible: !panel.busy && !panel.usableResult && !panel.buildBlock
                    text: panel.readiness
                    color: Studio.secondary
                }
                StudioButton {
                    objectName: "guidedOpenMaster"
                    visible: panel.canOpenFinished && controller.selectedArtifactId !== panel.finishedArtifactId
                    text: qsTr("Open finished model")
                    Layout.fillWidth: true
                    onClicked: controller.openArtifact(panel.finishedArtifactId)
                }
                Label {
                    color: Studio.error
                    text: panel.lastScan ? Studio.jobState(panel.lastScan) : ""
                    visible: !panel.activeJob && !!panel.lastScan && ["failed", "cancelled", "interrupted"].includes(panel.lastScan.state)
                }
                StudioButton {
                    text: qsTr("Open task log")
                    visible: !panel.activeJob && !!panel.lastScan && ["failed", "cancelled", "interrupted"].includes(panel.lastScan.state)
                    onClicked: panel.tasksRequested(panel.lastScan.job_id)
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    ColumnLayout {
                        id: inlineReason
                        Layout.fillWidth: true
                        visible: !panel.pinActions && !!panel.buildMessage
                    }
                    ColumnLayout {
                        id: inlineBuild
                        Layout.fillWidth: true
                        visible: !panel.pinActions && !panel.busy && !panel.exportFirst
                    }
                    Label {
                        Layout.fillWidth: true
                        visible: !panel.pinActions && panel.exportFirst && !panel.busy
                        Layout.topMargin: 12
                        horizontalAlignment: Text.AlignHCenter
                        color: Studio.secondary
                        text: (panel.resultInfo.formats || []).join(" · ")
                    }
                    ColumnLayout {
                        id: inlineExport
                        Layout.fillWidth: true
                        visible: !panel.pinActions && !panel.busy && panel.usableResult && !panel.blockedExportReason
                    }
                }
            }
        }
        ColumnLayout {
            id: footer
            Layout.fillWidth: true
            visible: panel.pinActions
            spacing: 8
            ColumnLayout {
                id: pinnedCancel
                Layout.fillWidth: true
                visible: !!panel.activeJob && controller.connected
            }
            ColumnLayout {
                id: pinnedReason
                Layout.fillWidth: true
                visible: !!panel.buildMessage
            }
            ColumnLayout {
                id: pinnedBuild
                Layout.fillWidth: true
                visible: !panel.busy
            }
            ColumnLayout {
                id: pinnedExport
                Layout.fillWidth: true
                visible: !panel.busy && panel.usableResult && !panel.blockedExportReason
            }
            StudioButton {
                parent: panel.pinActions ? pinnedCancel : cancelSlot
                objectName: "studioCancelTask"
                visible: !!panel.activeJob && controller.connected
                Layout.fillWidth: true
                text: panel.activeJob && (panel.activeJob.state === "cancel_requested" || controller.cancellingJob === panel.activeJob.job_id) ? qsTr("Cancelling…") : qsTr("Cancel")
                enabled: !!panel.activeJob && !controller.cancellingJob && panel.activeJob.state !== "cancel_requested"
                onClicked: controller.cancelJob(panel.activeJob.job_id)
            }
            Label {
                parent: panel.pinActions ? pinnedReason : inlineReason
                visible: !panel.busy && !!text
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                font.pointSize: Studio.secondaryPt
                color: panel.reconstructedSettingsChanged ? Studio.warning : Studio.secondary
                text: panel.buildMessage
            }
            StudioButton {
                parent: panel.pinActions ? pinnedBuild : panel.exportFirst ? rebuildSlot : inlineBuild
                objectName: "guidedBuild"
                visible: !panel.busy
                Layout.fillWidth: true
                text: panel.reconstructedSettingsChanged ? qsTr("Build new result") : panel.usableResult ? qsTr("Build again") : panel.lastScan && panel.lastScan.state === "failed" ? qsTr("Try again") : qsTr("Build model")
                highlighted: !panel.exportFirst && !panel.buildBlock
                enabled: !panel.busy && !panel.buildBlock
                glyph: panel.usableResult ? "retry" : "cube"
                onClicked: panel.submit()
            }
            StudioButton {
                parent: panel.pinActions ? pinnedExport : inlineExport
                objectName: "studioBuildExport"
                visible: !panel.busy && panel.usableResult && !panel.blockedExportReason
                Layout.fillWidth: true
                highlighted: panel.exportFirst
                glyph: "export"
                text: panel.reconstructedSettingsChanged ? qsTr("Export selected result…") : qsTr("Export…")
                onClicked: panel.exportRequested()
            }
        }
    }
}
