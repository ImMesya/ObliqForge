import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

StudioDialog {
    id: dialog
    objectName: "studioExport"
    required property var resultInfo
    required property bool busy
    readonly property var files: resultInfo.files || {}
    readonly property bool availableGlb: Object.keys(files).some(name => name.toLowerCase().endsWith(".glb"))
    readonly property bool availableObj: Object.keys(files).some(name => name.toLowerCase().endsWith(".obj"))
    readonly property bool availableFbx: Object.keys(files).some(name => name.toLowerCase().endsWith(".fbx"))
    readonly property bool buildGlbObj: resultInfo.kind === "baked_mesh"
    readonly property bool buildFbx: ["asset_export", "lod_set"].includes(resultInfo.kind)
    readonly property var formatList: ["GLB", "OBJ", "FBX"]
    readonly property bool producing: formatTabs.currentIndex === 2 ? buildFbx : buildGlbObj
    readonly property bool availableFile: [availableGlb, availableObj, availableFbx][formatTabs.currentIndex]
    readonly property string publishedFile: Object.keys(files).find(name => !name.includes("/") && name.toLowerCase().endsWith("." + (formatList[formatTabs.currentIndex] || "").toLowerCase())) || ""
    readonly property bool exportEnabled: formatTabs.currentIndex === 2 ? fbx.submitAction.enabled : glb.valid
    property bool submitted: false
    property string errorText: ""
    property string sourceId: ""
    signal jobSubmitted
    modal: true
    width: parent ? Math.min(620, parent.width - 32) : 620
    height: {
        const preferred = formatTabs.currentIndex === 2 && buildFbx ? 660 : producing ? 540 : 410;
        return parent ? Math.min(preferred, parent.height - 32) : preferred;
    }
    title: qsTr("Export model")
    closePolicy: Popup.CloseOnEscape
    onAboutToShow: {
        sourceId = controller.selectedArtifactId;
        submitted = false;
        errorText = "";
        formatTabs.setCurrentIndex(buildGlbObj || availableGlb ? 0 : availableObj ? 1 : 2);
    }
    onClosed: {
        submitted = false;
        controller.invalidateExportPlan();
    }
    function submit() {
        if (busy || sourceId !== controller.selectedArtifactId || !exportEnabled)
            return;
        errorText = "";
        submitted = true;
        if (formatTabs.currentIndex === 2)
            fbx.submitAction.clicked();
        else
            glb.submit(sourceId);
    }
    Connections {
        target: controller
        function onChanged() {
            if (dialog.visible && dialog.submitted && !controller.submittingOperation && controller.error) {
                dialog.submitted = false;
                dialog.errorText = controller.error;
            }
        }
        function onProjectChanged() {
            if (dialog.visible)
                dialog.close();
        }
        function onArtifactSelectionChanged() {
            if (dialog.visible)
                dialog.close();
        }
        function onRpcCompleted(method) {
            if (method === "export_asset" && dialog.visible && dialog.submitted) {
                dialog.close();
                dialog.jobSubmitted();
            }
        }
        function onRpcFailed(method, error) {
            if (!dialog.visible || !["export_asset", "plan_export"].includes(method))
                return;
            dialog.submitted = false;
            dialog.errorText = error.message || controller.error;
        }
    }
    contentItem: ColumnLayout {
        spacing: 8
        ScrollView {
            id: exportScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                width: exportScroll.availableWidth
                spacing: 12
                StudioField {
                    label: qsTr("Source")
                    Layout.fillWidth: true
                    TextField {
                        Layout.fillWidth: true
                        readOnly: true
                        selectByMouse: true
                        text: dialog.resultInfo.title || qsTr("No result selected")
                    }
                    Label {
                        Layout.fillWidth: true
                        text: dialog.resultInfo.metrics
                        color: Studio.secondary
                        font.pointSize: Studio.secondaryPt
                        wrapMode: Text.Wrap
                    }
                }
                StudioField {
                    label: qsTr("Format")
                    Layout.fillWidth: true
                    TabBar {
                        id: formatTabs
                        objectName: "studioExportFormats"
                        Layout.fillWidth: true
                        spacing: 1
                        background: Rectangle {
                            color: Studio.viewport
                            border.color: Studio.divider
                            radius: Studio.radius
                        }
                        StudioTab {
                            text: "GLB"
                            selectionDot: true
                        }
                        StudioTab {
                            text: "OBJ"
                            selectionDot: true
                        }
                        StudioTab {
                            text: "FBX"
                            selectionDot: true
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: Studio.secondary
                        font.pointSize: Studio.secondaryPt
                        text: dialog.producing ? (formatTabs.currentIndex === 0 ? qsTr("Model and textures in a single GLB.") : formatTabs.currentIndex === 1 ? qsTr("OBJ geometry with companion material files and textures.") : qsTr("Static mesh with the existing triangles and maps.")) : dialog.availableFile ? qsTr("Published %1 files are available in the result folder.").arg(dialog.formatList[formatTabs.currentIndex]) : formatTabs.currentIndex === 2 ? qsTr("Select a verified runtime asset or LOD set to export FBX.") : qsTr("Select a baked mesh to export this format.")
                    }
                }
                StudioField {
                    label: qsTr("File name")
                    visible: !!dialog.publishedFile && !dialog.producing
                    Layout.fillWidth: true
                    TextField {
                        Layout.fillWidth: true
                        readOnly: true
                        selectByMouse: true
                        text: dialog.publishedFile
                    }
                }
                StudioField {
                    label: qsTr("Destination")
                    visible: !!dialog.resultInfo.directory
                    Layout.fillWidth: true
                    TextField {
                        Layout.fillWidth: true
                        readOnly: true
                        selectByMouse: true
                        text: dialog.producing ? controller.projectPath : dialog.resultInfo.directory || ""
                        Accessible.name: qsTr("Result destination")
                    }
                    Label {
                        visible: dialog.producing
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: Studio.secondary
                        font.pointSize: Studio.secondaryPt
                        text: qsTr("The worker assigns file names and publishes to a new result directory.")
                    }
                }
                StudioLegacyExport {
                    id: glb
                    Layout.fillWidth: true
                    format: formatTabs.currentIndex === 1 ? "obj" : "glb"
                    visible: formatTabs.currentIndex < 2 && dialog.buildGlbObj
                    enabled: !dialog.busy && !dialog.submitted
                }
                ExportProfilePanel {
                    id: fbx
                    Layout.fillWidth: true
                    externalAction: true
                    visible: formatTabs.currentIndex === 2 && dialog.buildFbx
                    enabled: !dialog.busy && !dialog.submitted
                }
            }
        }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 1
            color: Studio.divider
        }
        Label {
            Layout.fillWidth: true
            visible: !!text
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            color: dialog.errorText ? Studio.error : Studio.qualityColor(dialog.resultInfo.quality)
            text: Studio.controllerMessage(dialog.errorText) || (["quality_limited", "failed", "unverified"].includes(dialog.resultInfo.quality) ? qsTr("Source · %1").arg(Studio.quality(dialog.resultInfo.quality)) : "")
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 4
            StudioButton {
                text: qsTr("Cancel")
                Layout.preferredWidth: 88
                onClicked: dialog.close()
            }
            Item {
                Layout.fillWidth: true
            }
            StudioButton {
                objectName: "studioPlanFbx"
                visible: formatTabs.currentIndex === 2 && dialog.buildFbx
                text: controller.exportPlanReady ? qsTr("Source verified") : fbx.planAction.text
                glyph: controller.exportPlanReady ? "check" : ""
                enabled: fbx.planAction.enabled && !controller.exportPlanReady
                onClicked: fbx.planAction.clicked()
            }
            StudioButton {
                objectName: "studioExportSubmit"
                Layout.preferredWidth: 116
                highlighted: true
                text: dialog.submitted ? qsTr("Submitting…") : !dialog.producing && dialog.availableFile ? qsTr("Open folder") : qsTr("Export")
                enabled: !dialog.busy && !dialog.submitted && (dialog.producing ? controller.connected && dialog.exportEnabled : dialog.availableFile)
                onClicked: dialog.producing ? dialog.submit() : controller.showModelFiles()
            }
        }
    }
}
