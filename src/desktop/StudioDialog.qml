import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: dialog
    padding: 16
    background: Rectangle {
        color: Studio.panel
        radius: 8
        border.color: Studio.border
    }
    header: Rectangle {
        implicitHeight: Studio.header
        color: "transparent"
        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 16
            anchors.rightMargin: 8
            Label {
                Layout.fillWidth: true
                text: dialog.title
                font.pointSize: 16
                font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
            StudioButton {
                glyph: "close"
                flat: true
                hint: qsTr("Close dialog")
                Accessible.name: qsTr("Close dialog")
                onClicked: dialog.close()
            }
        }
        Rectangle {
            anchors.bottom: parent.bottom
            width: parent.width
            height: 1
            color: Studio.divider
        }
    }
}
