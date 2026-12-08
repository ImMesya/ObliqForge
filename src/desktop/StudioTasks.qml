import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: panel
    property bool expanded: false
    property int openedPage: -1
    required property var activeJob
    required property string visibleError
    color: Studio.panel
    function show(index) {
        tabs.setCurrentIndex(index);
        openedPage = index;
        expanded = true;
        if (index === 2)
            controller.readLogs();
    }
    function showArtifact(id) {
        show(1);
        results.showArtifact(id);
    }
    function showLog(id) {
        if (id)
            controller.selectJob(id);
        show(2);
    }

    function elapsed(job) {
        const ms = job.progress?.elapsed_ms;
        return typeof ms === "number" && ms >= 0 && job.state !== "queued" ? qsTr("%1 s elapsed").arg(Math.floor(ms / 1000)) : "";
    }
    function integrityText(record) {
        const integrity = record.integrity || {};
        const issues = (integrity.issues || []).map(issue => typeof issue === "string" ? issue : JSON.stringify(issue));
        return qsTr("Integrity: %1").arg(integrity.state || "not_checked") + (record.effective_usability === false ? " · " + qsTr("Use blocked") : "") + (integrity.timestamp_utc ? " · " + integrity.timestamp_utc : "") + (issues.length ? "\n" + issues.join("\n") : "");
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 1
            color: Studio.divider
        }
        RowLayout {
            id: drawerNavigation
            Layout.fillWidth: true
            Layout.leftMargin: 8
            Layout.rightMargin: 8
            Layout.preferredHeight: Studio.status
            spacing: 4
            TabBar {
                id: tabs
                objectName: "workspaceTabs"
                background: Rectangle {
                    color: Studio.panel
                }
                currentIndex: 0
                implicitHeight: Studio.status
                DrawerTab {
                    page: 0
                    text: qsTr("Tasks")
                }
                DrawerTab {
                    page: 1
                    text: qsTr("Results")
                }
                DrawerTab {
                    page: 2
                    text: qsTr("Logs")
                }
            }
            Item {
                Layout.fillWidth: true
            }
        }
        RowLayout {
            id: activityStatus
            parent: panel.expanded ? bottomStatus : drawerNavigation
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 8
            Label {
                id: status
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                elide: Text.ElideRight
                font.pointSize: Studio.secondaryPt
                color: panel.visibleError ? Studio.error : Studio.secondary
                textFormat: Text.PlainText
                text: panel.visibleError || (panel.activeJob ? Studio.jobName(panel.activeJob) + " · " + (controller.cancellingJob === panel.activeJob.job_id ? qsTr("Cancelling…") : Studio.runningText(panel.activeJob)) : controller.submittingOperation ? qsTr("Submitting task…") : "")
                ToolTip.visible: statusHover.hovered && !!text
                ToolTip.text: text
                HoverHandler {
                    id: statusHover
                }
            }
            Rectangle {
                width: 7
                height: 7
                radius: 4
                color: controller.connected ? (panel.activeJob || controller.submittingOperation ? Studio.accent : Studio.success) : controller.hasRuntime ? Studio.warning : Studio.disabled
            }
            Label {
                font.pointSize: Studio.secondaryPt
                color: Studio.secondary
                text: controller.connected ? (panel.activeJob || controller.submittingOperation ? qsTr("Local · Processing") : qsTr("Local · Ready")) : !controller.hasRuntime ? qsTr("Portable viewer") : controller.startupStatus && !controller.error ? qsTr("Local · Starting") : qsTr("Worker disconnected")
            }
        }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 1
            color: Studio.divider
            visible: panel.expanded
        }
        StackLayout {
            id: pages
            visible: panel.expanded
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: tabs.currentIndex
            ListView {
                objectName: "jobQueue"
                clip: true
                model: controller.jobs
                spacing: 1
                delegate: Rectangle {
                    required property var modelData
                    width: ListView.view.width
                    height: Math.max(55, taskRow.implicitHeight + 12)
                    color: modelData.job_id === controller.selectedJob ? Studio.selection : Studio.panel
                    border.color: Studio.divider
                    RowLayout {
                        id: taskRow
                        anchors.fill: parent
                        anchors.margins: 8
                        StudioIcon {
                            name: "cube"
                            ink: Studio.secondary
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            Label {
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                                textFormat: Text.PlainText
                                font.weight: Font.DemiBold
                                readonly property string stage: modelData.stage || modelData.progress?.stage || ""
                                readonly property string state: controller.cancellingJob === modelData.job_id ? qsTr("Cancelling…") : Studio.jobState(modelData)
                                text: Studio.jobName(modelData) + " · " + state + (stage && stage !== modelData.state ? " · " + stage : "")
                            }
                            Label {
                                objectName: "jobDetail-" + modelData.job_id
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                                font.pointSize: Studio.secondaryPt
                                textFormat: Text.PlainText
                                color: modelData.error ? Studio.error : Studio.secondary
                                text: modelData.type === "import" && modelData.state === "succeeded" && modelData.result?.imported !== undefined ? qsTr("%1 added · %2 already in project").arg(modelData.result.imported).arg(modelData.result.duplicates) : (modelData.error || panel.elapsed(modelData))
                                visible: !!text
                            }
                            ProgressBar {
                                Layout.fillWidth: true
                                Layout.maximumWidth: 336
                                Layout.preferredHeight: 4
                                palette.dark: Studio.accent
                                palette.midlight: Studio.divider
                                from: 0
                                to: 100
                                readonly property var percent: modelData.progress?.percent
                                indeterminate: typeof percent !== "number"
                                value: indeterminate ? 0 : percent
                                visible: ["running", "cancel_requested"].includes(modelData.state)
                            }
                        }
                        StudioButton {
                            text: qsTr("Logs")
                            flat: true
                            linkStyle: true
                            onClicked: panel.showLog(modelData.job_id)
                        }
                        StudioButton {
                            text: controller.cancellingJob === modelData.job_id ? qsTr("Cancelling…") : qsTr("Cancel")
                            visible: !modelData.parent_job_id && ["queued", "running"].includes(modelData.state)
                            enabled: controller.connected && !controller.cancellingJob
                            onClicked: controller.cancelJob(modelData.job_id)
                        }
                    }
                }
                Label {
                    anchors.centerIn: parent
                    visible: !parent.count
                    text: qsTr("Project tasks appear here.")
                    color: Studio.secondary
                }
                ScrollBar.vertical: ScrollBar {}
            }
            ListView {
                id: results
                objectName: "artifactList"
                model: controller.artifacts
                spacing: 1
                clip: true
                function showArtifact(id) {
                    for (let index = 0; index < model.length; ++index)
                        if (model[index].artifact_id === id) {
                            positionViewAtIndex(index, ListView.Contain);
                            return;
                        }
                }
                delegate: Rectangle {
                    objectName: "artifactRowDelegate"
                    required property var modelData
                    readonly property string artifactId: modelData.artifact_id
                    width: ListView.view.width
                    height: Math.max(72, artifactRow.implicitHeight + 16)
                    color: artifactId === controller.selectedArtifactId ? Studio.selection : Studio.app
                    RowLayout {
                        id: artifactRow
                        anchors.fill: parent
                        anchors.margins: 8
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            Label {
                                Layout.fillWidth: true
                                wrapMode: Text.Wrap
                                textFormat: Text.PlainText
                                font.weight: Font.DemiBold
                                text: Studio.artifactName(modelData.kind) + (modelData.mesh_profile ? " · " + Studio.profile(modelData.mesh_profile) : "") + (modelData.actual_triangles ? " · " + qsTr("%1 triangles").arg(modelData.actual_triangles) : "")
                            }
                            Label {
                                Layout.fillWidth: true
                                wrapMode: Text.Wrap
                                font.pointSize: Studio.secondaryPt
                                color: modelData.quality_status === "quality_limited" ? Studio.warning : modelData.quality_status === "failed" ? Studio.error : Studio.secondary
                                text: modelData.state + " · " + Studio.quality(modelData.quality_status) + (modelData.created_utc ? " · " + modelData.created_utc : "")
                            }
                            Label {
                                objectName: "artifactIntegrityStatus"
                                Layout.fillWidth: true
                                wrapMode: Text.WrapAnywhere
                                font.pointSize: Studio.secondaryPt
                                color: modelData.effective_usability === false ? Studio.error : Studio.secondary
                                textFormat: Text.PlainText
                                text: panel.integrityText(modelData)
                            }
                            Label {
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                                font.pointSize: Studio.secondaryPt
                                color: Studio.secondary
                                text: modelData.artifact_id
                            }
                        }
                        StudioButton {
                            text: qsTr("Open folder")
                            visible: artifactId === controller.selectedArtifactId && !!controller.selectedArtifact.directory
                            enabled: modelData.effective_usability !== false
                            onClicked: controller.showModelFiles()
                        }
                        StudioButton {
                            objectName: "verifyArtifactButton"
                            text: qsTr("Verify integrity")
                            enabled: controller.connected && !panel.activeJob && !controller.submittingOperation
                            onClicked: controller.verifyArtifact(modelData.artifact_id)
                        }
                        StudioButton {
                            objectName: "openArtifactButton"
                            text: qsTr("Select result")
                            enabled: modelData.state === "ready" && modelData.effective_usability !== false
                            onClicked: controller.openArtifact(modelData.artifact_id)
                        }
                    }
                }
                Label {
                    anchors.centerIn: parent
                    visible: !parent.count
                    text: qsTr("Published results appear here.")
                    color: Studio.secondary
                }
                ScrollBar.vertical: ScrollBar {}
            }
            ColumnLayout {
                spacing: 4
                RowLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: 8
                    Layout.rightMargin: 8
                    Label {
                        text: controller.selectedJob || qsTr("Choose a task to read its logs.")
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                        font.pointSize: Studio.secondaryPt
                    }
                    StudioButton {
                        text: qsTr("Refresh log")
                        enabled: controller.connected && !!controller.selectedJob
                        onClicked: controller.readLogs()
                    }
                }
                ScrollView {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    TextArea {
                        readOnly: true
                        text: controller.logText
                        selectByMouse: true
                        font.family: "Consolas"
                        font.pointSize: Studio.secondaryPt
                        wrapMode: Text.WrapAnywhere
                    }
                }
            }
        }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 1
            color: Studio.divider
            visible: panel.expanded
        }
        RowLayout {
            id: bottomStatus
            visible: panel.expanded
            Layout.fillWidth: true
            Layout.leftMargin: 12
            Layout.rightMargin: 12
            Layout.preferredHeight: Studio.status
        }
    }
    component DrawerTab: StudioTab {
        required property int page
        width: implicitWidth
        height: Studio.status
        glyph: panel.expanded && checked ? "down" : "right"
        background.visible: panel.expanded && checked || hovered || visualFocus
        onClicked: {
            if (panel.expanded && panel.openedPage === page)
                panel.expanded = false;
            else
                panel.show(page);
        }
    }
}
