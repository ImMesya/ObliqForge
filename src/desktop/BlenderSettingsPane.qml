import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

ColumnLayout {
    id: pane
    spacing: 4
    FileDialog {
        id: blenderFile
        objectName: "blenderFilePicker"
        title: qsTr("Choose Blender executable")
        fileMode: FileDialog.OpenFile
        nameFilters: [Qt.platform.os === "windows" ? "Blender (blender.exe)" : "Blender (blender)"]
        onAccepted: controller.chooseBlender(selectedFile.toString())
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        Label {
            Layout.preferredWidth: 88
            text: qsTr("Blender")
            font.weight: Font.DemiBold
        }
        TextField {
            id: path
            objectName: "blenderLocationPath"
            implicitHeight: 32
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            readOnly: true
            selectByMouse: true
            placeholderText: qsTr("Choose installed Blender…")
            text: controller.blenderLocation.path || ""
            ToolTip.visible: path.hovered && !!text
            ToolTip.text: text
        }
        Button {
            implicitHeight: 32
            text: qsTr("Browse…")
            onClicked: blenderFile.open()
        }
    }
    Label {
        Layout.leftMargin: 96
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: palette.placeholderText
        font.pointSize: 9.5
        text: {
            const location = controller.blenderLocation
            if (!location.path)
                return qsTr("Choose Blender to optimize meshes, create UVs and bake textures.")
            if (!location.expected_version)
                return qsTr("Build not reported")
            const executable = location.executable_verified ? qsTr("Executable verified") : qsTr("Executable unavailable")
            const fbx = location.fbx_modules_verified ? qsTr("FBX modules verified") : qsTr("FBX modules unavailable")
            return location.expected_version + " · " + executable + (location.fbx_configured ? " · " + fbx : "")
        }
    }
    Label {
        Layout.leftMargin: 96
        Layout.fillWidth: true
        wrapMode: Text.WrapAnywhere
        color: palette.link
        text: controller.blenderLocation.message || ""
        visible: !!text
    }
    Button {
        objectName: "resetBlenderLocation"
        Layout.leftMargin: 96
        visible: !!controller.blenderLocation.custom
        implicitHeight: 28
        flat: true
        text: qsTr("Use runtime default")
        onClicked: controller.chooseBlender("")
    }
}
