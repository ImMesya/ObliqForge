import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

StudioDialog {
    id: guide
    objectName: "studioFirstRun"
    property int step: 0
    property bool toolsOnly: false
    required property bool projectsEnabled
    signal newProjectRequested()
    signal openProjectRequested()
    readonly property bool workerStarting: !controller.connected && !!controller.startupStatus && !controller.error
    readonly property bool otherWorkspace: controller.error.includes("A worker already owns this user's runtime")
    readonly property bool blenderReady: controller.blenderLocation.executable_verified === true
    readonly property string scanProfile: Studio.scanProfileKey(controller, true)
    readonly property var titles: [qsTr("Local worker"), qsTr("Modeling tools"), qsTr("Import a model")]

    modal: true
    width: Math.min(600, parent.width - 24)
    height: Math.min(510, parent.height - 24)
    title: toolsOnly ? qsTr("Modeling tools") : qsTr("Getting started")
    closePolicy: Popup.CloseOnEscape

    function present() {
        toolsOnly = false;
        step = 0;
        open();
    }
    function configureTools() {
        toolsOnly = true;
        step = 1;
        open();
        controller.inspectBlenderLocation();
        studioSetup.findTools();
    }
    onClosed: studioSetup.finishGuide()
    onStepChanged: if (step === 1 && visible) {
        controller.inspectBlenderLocation();
        studioSetup.findTools();
    }
    FileDialog {
        id: blenderPicker
        title: qsTr("Choose Blender executable")
        fileMode: FileDialog.OpenFile
        nameFilters: [Qt.platform.os === "windows" ? "Blender (blender.exe)" : "Blender (blender)"]
        onAccepted: controller.chooseBlender(selectedFile.toString())
    }
    FileDialog {
        id: archivePicker
        title: qsTr("Choose the Blender ZIP archive")
        fileMode: FileDialog.OpenFile
        nameFilters: ["Blender (*.zip)"]
        onAccepted: studioSetup.importArchive(selectedFile)
    }
    component BodyText: Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        color: Studio.secondary
    }
    component SectionTitle: Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        font.pointSize: Studio.sectionPt
        font.weight: Font.DemiBold
    }

    contentItem: ColumnLayout {
        spacing: 10
        RowLayout {
            Layout.fillWidth: true
            visible: !guide.toolsOnly
            Repeater {
                model: guide.titles
                delegate: ColumnLayout {
                    id: tab
                    required property int index
                    required property string modelData
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    spacing: 5
                    Label {
                        Layout.fillWidth: true
                        text: (tab.index + 1) + ". " + tab.modelData
                        font.weight: tab.index === guide.step ? Font.DemiBold : Font.Normal
                        color: tab.index === guide.step ? Studio.text : Studio.secondary
                        wrapMode: Text.Wrap
                    }
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 2
                        color: tab.index <= guide.step ? Studio.accent : Studio.divider
                    }
                }
            }
        }
        ScrollView {
            id: scroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                width: scroll.availableWidth
                spacing: 9
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: guide.step === 0
                    spacing: 9
                    SectionTitle {
                        text: qsTr("Connect to the local worker")
                    }
                    BodyText {
                        text: qsTr("The worker processes models on this computer. Studio starts the included worker and connects automatically.")
                    }
                    Label {
                        objectName: "setupWorkerStatus"
                        Layout.fillWidth: true
                        color: controller.connected ? Studio.success : Studio.warning
                        text: controller.connected ? qsTr("Connected to the local worker.") : guide.workerStarting ? Studio.startupLabel(controller.startupStatus) : qsTr("Worker offline")
                        wrapMode: Text.Wrap
                    }
                    ProgressBar {
                        visible: guide.workerStarting
                        indeterminate: visible
                        Layout.fillWidth: true
                    }
                    BodyText {
                        visible: guide.workerStarting
                        text: qsTr("Opening saved projects can take a few minutes. You can review the tools while Studio connects.")
                    }
                    BodyText {
                        visible: !controller.connected && !guide.workerStarting
                        text: guide.otherWorkspace ? qsTr("Another ObliqForge workspace is using the worker for this account. Open that copy of Studio to continue working there.")
                                                   : qsTr("Extract the entire ObliqForge archive into one folder. Keep the worker next to Studio, then start it here.")
                    }
                    BodyText {
                        visible: !controller.connected && (!!controller.error || !!studioSetup.error)
                        text: Studio.controllerMessage(studioSetup.error || controller.error)
                        color: Studio.error
                        wrapMode: Text.WrapAnywhere
                    }
                    StudioButton {
                        objectName: "setupOpenRunningWorkspace"
                        visible: Qt.platform.os === "windows" && !controller.connected && guide.otherWorkspace
                        text: qsTr("Open running workspace")
                        onClicked: studioSetup.openRunningWorkspace()
                    }
                    StudioButton {
                        objectName: "setupWorkerAction"
                        visible: !controller.connected && !guide.workerStarting
                        enabled: controller.hasRuntime
                        text: qsTr("Start local worker")
                        onClicked: studioSetup.startWorker()
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: guide.step === 1
                    spacing: 8
                    SectionTitle { text: qsTr("Blender") }
                    BodyText {
                        text: guide.blenderReady ? qsTr("Blender is ready to use in this workspace.") : qsTr("Choose Blender to optimize meshes, create UVs and bake textures.")
                    }
                    BodyText {
                        visible: guide.blenderReady
                        text: controller.blenderLocation.path || ""
                        color: Studio.success
                        wrapMode: Text.WrapAnywhere
                    }
                    StudioBlenderSearch {
                        id: blenderSearch
                        Layout.fillWidth: true
                        guideMode: true
                        visible: !guide.blenderReady && !studioSetup.busy
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 6
                        visible: (!guide.blenderReady || guide.toolsOnly) && !studioSetup.busy
                        StudioButton {
                            objectName: "setupSelectBlender"
                            text: qsTr("Choose installed Blender…")
                            highlighted: !guide.blenderReady && !blenderSearch.selection
                            onClicked: blenderPicker.open()
                        }
                        StudioButton {
                            objectName: "setupInstallBlender"
                            visible: studioSetup.downloadAvailable
                            text: qsTr("Download Blender %1 (%2 MiB)").arg(studioSetup.version).arg(studioSetup.downloadMiB)
                            onClicked: studioSetup.installBlender()
                        }
                        StudioButton {
                            objectName: "setupImportArchive"
                            visible: studioSetup.downloadAvailable
                            text: qsTr("Use an existing ZIP…")
                            onClicked: archivePicker.open()
                        }
                    }
                    BodyText {
                        visible: !guide.blenderReady && !studioSetup.downloadAvailable && !studioSetup.busy
                        text: qsTr("Automatic Blender installation is unavailable for this platform or workspace.")
                    }
                    StudioButton {
                        visible: !guide.blenderReady && !studioSetup.downloadAvailable && !studioSetup.busy
                        flat: true
                        text: qsTr("Open the Blender download page")
                        onClicked: Qt.openUrlExternally("https://www.blender.org/download/")
                    }
                    BodyText {
                        visible: !guide.blenderReady && !studioSetup.busy && !!controller.blenderLocation.message
                        wrapMode: Text.WrapAnywhere
                        text: controller.blenderLocation.message || ""
                    }
                    RowLayout {
                        visible: studioSetup.busy
                        Layout.fillWidth: true
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                            text: studioSetup.phase === "downloading" ? qsTr("Downloading Blender…") : studioSetup.phase === "verifying" ? qsTr("Verifying the download…") : qsTr("Preparing Blender…")
                        }
                        StudioButton {
                            visible: studioSetup.phase === "downloading"
                            text: qsTr("Cancel")
                            onClicked: studioSetup.cancelInstall()
                        }
                    }
                    ProgressBar {
                        visible: studioSetup.busy
                        indeterminate: visible && (studioSetup.phase !== "downloading" || studioSetup.progress < 0)
                        value: Math.max(0, studioSetup.progress)
                        Layout.fillWidth: true
                    }
                    BodyText {
                        visible: !!studioSetup.error
                        text: studioSetup.error
                        color: Studio.error
                        wrapMode: Text.WrapAnywhere
                    }
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 1
                        color: Studio.divider
                    }
                    StudioPhotoTools { Layout.fillWidth: true }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: guide.step === 2
                    spacing: 10
                    SectionTitle { text: qsTr("Optimize your first model") }
                    BodyText {
                        text: qsTr("Create a project. In Optimize, import a static FBX or GLB, choose a preset, then select Optimize and bake. Compare fine details before exporting.")
                    }
                    BodyText {
                        text: qsTr("To view an existing result, open its ObliqForge project folder.")
                    }
                    BodyText {
                        visible: !controller.connected
                        text: qsTr("Project actions become available when the local worker connects.")
                        color: Studio.warning
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 6
                        StudioButton {
                            objectName: "setupNewProject"
                            text: qsTr("New project")
                            highlighted: true
                            enabled: guide.projectsEnabled
                            onClicked: { guide.close(); guide.newProjectRequested() }
                        }
                        StudioButton {
                            objectName: "setupOpenProject"
                            text: qsTr("Open project")
                            enabled: guide.projectsEnabled
                            onClicked: { guide.close(); guide.openProjectRequested() }
                        }
                        StudioButton {
                            visible: !controller.connected
                            text: qsTr("Return to worker setup")
                            onClicked: guide.step = 0
                        }
                    }
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            StudioButton {
                objectName: "setupSkip"
                visible: !guide.toolsOnly
                flat: true
                text: guide.step < 2 ? qsTr("Skip guide") : qsTr("Close")
                onClicked: guide.close()
            }
            Item { Layout.fillWidth: true }
            StudioButton {
                visible: guide.step > 0 && !guide.toolsOnly
                text: qsTr("Back")
                onClicked: guide.step--
            }
            StudioButton {
                objectName: "setupNext"
                visible: guide.step < 2
                text: guide.toolsOnly ? qsTr("Close") : guide.step === 0 ? qsTr("Review tools") : qsTr("Continue to project")
                highlighted: true
                onClicked: if (guide.toolsOnly) guide.close(); else guide.step++
            }
        }
    }
}
