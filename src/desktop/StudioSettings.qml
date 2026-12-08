import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

StudioDialog {
    id: dialog
    objectName: "studioSettings"
    required property bool busy
    signal resetLayout
    signal showLogs
    property int page: 1
    readonly property var languageCodes: ["en", "ru", "uk", "de", "fr"]
    modal: true
    width: parent ? Math.min(740, parent.width - 32) : 740
    height: parent ? Math.min(496, parent.height - 32) : 496
    title: qsTr("Settings")
    onOpened: if (controller.hasRuntime)
        controller.inspectBlenderLocation()
    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 12
            ColumnLayout {
                Layout.alignment: Qt.AlignTop
                Layout.preferredWidth: 140
                spacing: 4
                Repeater {
                    model: [qsTr("General"), qsTr("Tools"), qsTr("Processing"), qsTr("Diagnostics")]
                    delegate: StudioButton {
                        required property int index
                        required property string modelData
                        Layout.fillWidth: true
                        text: modelData
                        alignLeft: true
                        flat: true
                        highlighted: dialog.page === index
                        implicitHeight: Studio.control
                        checkable: true
                        checked: dialog.page === index
                        onClicked: dialog.page = index
                    }
                }
            }
            Rectangle {
                Layout.fillHeight: true
                implicitWidth: 1
                color: Studio.divider
            }
            StackLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                currentIndex: dialog.page
                ColumnLayout {
                    Layout.alignment: Qt.AlignTop
                    Label {
                        objectName: "studioLocaleLabel"
                        text: qsTr("Interface language")
                        font.pointSize: Studio.sectionPt
                        font.weight: Font.DemiBold
                    }
                    StudioCombo {
                        id: languagePicker
                        objectName: "studioLanguage"
                        Layout.fillWidth: true
                        Accessible.name: qsTr("Interface language")
                        model: ["English", "Русский", "Українська", "Deutsch", "Français"]
                        currentIndex: dialog.languageCodes.indexOf(studioLocalization.language)
                        onActivated: function(index) {
                            if (!studioLocalization.setLanguage(dialog.languageCodes[index])) {
                                currentIndex = Qt.binding(() => dialog.languageCodes.indexOf(studioLocalization.language));
                                languageError.visible = true;
                            } else {
                                languageError.visible = false;
                            }
                        }
                    }
                    Label {
                        id: languageError
                        visible: false
                        Layout.fillWidth: true
                        text: qsTr("Could not save the interface language.")
                        color: Studio.error
                        wrapMode: Text.Wrap
                    }
                    Label {
                        text: qsTr("Workspace layout")
                        Layout.topMargin: 12
                        font.pointSize: Studio.sectionPt
                        font.weight: Font.DemiBold
                    }
                    Label {
                        Layout.fillWidth: true
                        text: qsTr("Restore the default panel widths and collapse the activity drawer.")
                        wrapMode: Text.Wrap
                        color: Studio.secondary
                    }
                    StudioButton {
                        text: qsTr("Reset layout")
                        onClicked: dialog.resetLayout()
                    }
                    CheckBox {
                        visible: studioUpdates.configured
                        text: qsTr("Check for updates at startup")
                        checked: studioUpdates.automatic
                        onToggled: {
                            studioUpdates.automatic = checked;
                            checked = Qt.binding(() => studioUpdates.automatic);
                        }
                    }
                    StudioButton {
                        visible: studioUpdates.configured
                        enabled: studioUpdates.state !== "checking"
                        text: studioUpdates.state === "checking" ? qsTr("Checking for updates…") : qsTr("Check for updates")
                        onClicked: studioUpdates.check()
                    }
                    Label {
                        Layout.fillWidth: true
                        visible: studioUpdates.state === "current" || studioUpdates.state === "failed"
                        text: studioUpdates.state === "current" ? qsTr("ObliqForge is up to date.")
                            : qsTr("Could not check for updates. Try again later.")
                        color: Studio.secondary
                        wrapMode: Text.Wrap
                    }
                    Item {
                        Layout.fillHeight: true
                    }
                }
                ScrollView {
                    id: toolsScroll
                    clip: true
                    contentWidth: availableWidth
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    ColumnLayout {
                        width: toolsScroll.availableWidth
                        spacing: 12
                        Label {
                            text: qsTr("Tools")
                            font.pointSize: 16
                            font.weight: Font.DemiBold
                        }
                        BlenderSettingsPane {
                            Layout.fillWidth: true
                            enabled: controller.hasRuntime && !dialog.busy
                        }
                        StudioField {
                            label: qsTr("Profile")
                            labelWidth: 84
                            Layout.fillWidth: true
                            StudioCombo {
                                id: toolProfile
                                Layout.fillWidth: true
                                model: Object.keys(controller.localTools)
                                optionLabel: index => {
                                    const key = model[index];
                                    return key === controller.portableCpuProfile && key ? Studio.portableScanLabel() :
                                           key || qsTr("No local profile information");
                                }
                            }
                        }
                        Repeater {
                            model: [
                                {
                                    label: "COLMAP",
                                    names: ["colmap"]
                                },
                                {
                                    label: "OpenMVS",
                                    names: ["DensifyPointCloud"]
                                }
                            ]
                            delegate: StudioField {
                                id: tool
                                required property var modelData
                                readonly property var entry: (controller.localTools[toolProfile.currentText] || []).find(item => modelData.names.includes(item.name))
                                label: modelData.label
                                labelWidth: 84
                                Layout.fillWidth: true
                                TextField {
                                    id: toolPath
                                    implicitHeight: Studio.control
                                    Layout.fillWidth: true
                                    text: tool.entry?.path || ""
                                    placeholderText: qsTr("Path not reported")
                                    readOnly: true
                                    selectByMouse: true
                                    ToolTip.visible: hovered && !!text
                                    ToolTip.text: text
                                }
                                Label {
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                    color: tool.entry && !tool.entry.exists ? Studio.error : Studio.secondary
                                    font.pointSize: Studio.secondaryPt
                                    text: tool.entry ? (tool.entry.version || qsTr("Version not recorded")) + " · " + (tool.entry.exists ? qsTr("File present") : qsTr("File unavailable")) : qsTr("No tool reported for this profile")
                                }
                            }
                        }
                        StudioButton {
                            id: moreTools
                            text: qsTr("OpenMVS components")
                            glyph: checked ? "down" : "right"
                            checkable: true
                            flat: true
                            visible: !!controller.localTools[toolProfile.currentText]
                        }
                        Repeater {
                            model: moreTools.checked ? (controller.localTools[toolProfile.currentText] || []).filter(item => item.name !== "colmap") : []
                            delegate: Label {
                                required property var modelData
                                Layout.fillWidth: true
                                text: modelData.name + " · " + (modelData.exists ? qsTr("File present") : qsTr("File unavailable")) + "\n" + modelData.path
                                textFormat: Text.PlainText
                                color: modelData.exists ? Studio.secondary : Studio.error
                                font.pointSize: Studio.secondaryPt
                                wrapMode: Text.WrapAnywhere
                            }
                        }
                    }
                }
                ScrollView {
                    id: processingScroll
                    clip: true
                    contentWidth: availableWidth
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    ColumnLayout {
                        width: processingScroll.availableWidth
                        spacing: 10
                        Label {
                            text: qsTr("Processing profiles")
                            font.pointSize: Studio.sectionPt
                            font.weight: Font.DemiBold
                        }
                        Label {
                            Layout.fillWidth: true
                            text: qsTr("The connected worker reports CPU and CUDA support per profile and operation.")
                            wrapMode: Text.Wrap
                            color: Studio.secondary
                        }
                        Repeater {
                            model: controller.profileDetails
                            delegate: Label {
                                required property var modelData
                                Layout.fillWidth: true
                                text: modelData.key + "  ·  " + modelData.label + (modelData.warning_text ? "\n" + modelData.warning_text : "")
                                wrapMode: Text.WrapAnywhere
                                textFormat: Text.PlainText
                                font.pointSize: Studio.secondaryPt
                            }
                        }
                    }
                }
                ColumnLayout {
                    Layout.alignment: Qt.AlignTop
                    spacing: 10
                    Label {
                        text: qsTr("Worker diagnostics")
                        font.pointSize: Studio.sectionPt
                        font.weight: Font.DemiBold
                    }
                    Label {
                        Layout.fillWidth: true
                        objectName: "studioWorkerStatus"
                        text: controller.connected ? qsTr("Connected to the local worker.") : Studio.startupLabel(controller.startupStatus) || qsTr("Worker disconnected")
                        wrapMode: Text.WrapAnywhere
                    }
                    Label {
                        visible: !!controller.error
                        Layout.fillWidth: true
                        text: Studio.controllerMessage(controller.error)
                        textFormat: Text.PlainText
                        wrapMode: Text.WrapAnywhere
                        color: Studio.error
                    }
                    StudioButton {
                        text: qsTr("Start local worker")
                        enabled: controller.hasRuntime && !controller.connected
                        onClicked: studioSetup.startWorker()
                    }
                    StudioButton {
                        text: qsTr("Refresh capabilities")
                        enabled: controller.connected
                        onClicked: controller.refreshCapabilities()
                    }
                    StudioButton {
                        text: qsTr("Open logs")
                        enabled: controller.hasRuntime
                        onClicked: {
                            dialog.close();
                            dialog.showLogs();
                        }
                    }
                    Item {
                        Layout.fillHeight: true
                    }
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            StudioButton {
                text: qsTr("Refresh checks")
                visible: dialog.page === 1 && controller.hasRuntime
                enabled: !dialog.busy
                onClicked: {
                    controller.inspectBlenderLocation();
                    if (controller.connected)
                        controller.refreshCapabilities();
                }
            }
            Item {
                Layout.fillWidth: true
            }
            StudioButton {
                text: qsTr("Done")
                highlighted: true
                Layout.preferredWidth: 88
                onClicked: dialog.close()
            }
        }
    }
}
