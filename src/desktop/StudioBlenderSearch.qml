import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: panel
    required property bool guideMode
    property string chosen: ""
    readonly property var candidates: Array.from(studioSetup.foundTools.blender || [])
        .filter(path => !controller.blenderLocation.executable_verified || path !== controller.blenderLocation.path)
    readonly property string selection: candidates[choices.currentIndex] || ""
    spacing: 5
    Label {
        text: studioSetup.searching ? qsTr("Looking for installed tools…") : panel.candidates.length
            ? qsTr("Blender found on this computer") : qsTr("Blender was not found in common locations. Choose its executable manually.")
        visible: studioSetup.searching || !!panel.candidates.length || !controller.blenderLocation.executable_verified
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: Studio.secondary
    }
    StudioCombo {
        id: choices
        objectName: panel.guideMode ? "setupDiscoveredBlenders" : "settingsDiscoveredBlenders"
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        visible: count > 1 && !studioSetup.searching
        model: panel.candidates
        currentIndex: model.length ? Math.max(0, model.indexOf(panel.chosen)) : -1
        optionLabel: index => model[index] || ""
        Accessible.name: qsTr("Blender found on this computer")
        onActivated: index => panel.chosen = model[index]
    }
    Label {
        visible: !!panel.selection && !studioSetup.searching
        Layout.fillWidth: true
        text: panel.selection
        textFormat: Text.PlainText
        wrapMode: Text.WrapAnywhere
    }
    Label {
        visible: !!panel.selection && !studioSetup.searching
        Layout.fillWidth: true
        text: qsTr("Choose a trusted copy. Checking the version may start Blender.")
        wrapMode: Text.Wrap
        font.pointSize: Studio.secondaryPt
        color: Studio.secondary
    }
    StudioButton {
        objectName: panel.guideMode ? "setupUseBlender" : "settingsUseBlender"
        readonly property string executablePath: panel.selection
        visible: !!executablePath && !studioSetup.searching
        enabled: !studioSetup.busy && !controller.submittingOperation
        text: qsTr("Use this Blender")
        highlighted: panel.guideMode
        onClicked: controller.chooseBlender(executablePath)
    }
}
