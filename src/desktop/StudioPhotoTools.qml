import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: panel
    readonly property string profile: Studio.scanProfileKey(controller, true)
    readonly property var tools: ["colmap", "InterfaceCOLMAP", "DensifyPointCloud", "ReconstructMesh", "TextureMesh"]
    readonly property int found: tools.filter(name => studioSetup.foundTools[name]?.length).length
    spacing: 5
    Label {
        text: qsTr("Optional photo reconstruction")
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        font.pointSize: Studio.sectionPt
        font.weight: Font.DemiBold
    }
    Label {
        text: qsTr("FBX and GLB optimization needs only Blender.")
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: Studio.secondary
    }
    Label {
        text: !controller.connected ? qsTr("Connect the worker to check the photo-set tools.")
            : panel.profile ? qsTr("COLMAP and OpenMVS are available in the %1 profile.").arg(panel.profile)
                + (panel.profile === controller.portableCpuProfile ? "\n" + Studio.portableScanLabel() : "")
            : qsTr("Photo scans need an ObliqForge package with a matching COLMAP and OpenMVS profile. Finding individual files does not activate a profile.")
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        color: Studio.secondary
    }
    StudioButton {
        id: showComponents
        visible: !panel.profile
        flat: true
        checkable: true
        glyph: checked ? "down" : "right"
        text: qsTr("Detected photo tools (%1/5)").arg(panel.found)
        Layout.maximumWidth: panel.width
    }
    Repeater {
        model: showComponents.visible && showComponents.checked ? panel.tools : []
        delegate: Label {
            required property string modelData
            Layout.fillWidth: true
            text: (modelData === "colmap" ? "COLMAP" : modelData) + " · "
                + ((studioSetup.foundTools[modelData] || [])[0] || qsTr("File unavailable"))
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            font.pointSize: Studio.secondaryPt
        }
    }
}
