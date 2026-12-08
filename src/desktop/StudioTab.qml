import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

TabButton {
    id: control
    property bool selectionDot: false
    property string glyph: ""
    implicitHeight: Studio.control
    leftPadding: 12
    rightPadding: 12
    font.weight: checked ? Font.DemiBold : Font.Normal
    contentItem: RowLayout {
        spacing: 6
        Item {
            Layout.fillWidth: true
        }
        StudioIcon {
            name: control.glyph
            visible: !!name
            ink: control.enabled ? Studio.secondary : Studio.disabled
        }
        Rectangle {
            visible: control.selectionDot
            width: 14
            height: 14
            radius: 7
            color: "transparent"
            border.color: !control.enabled ? Studio.disabled : control.checked ? Studio.accent : Studio.secondary
            Rectangle {
                anchors.centerIn: parent
                visible: control.checked
                width: 6
                height: 6
                radius: 3
                color: control.enabled ? Studio.accent : Studio.disabled
            }
        }
        Label {
            text: control.text
            font: control.font
            color: !control.enabled ? Studio.disabled : control.checked || control.hovered ? Studio.text : Studio.secondary
            elide: Text.ElideRight
        }
        Item {
            Layout.fillWidth: true
        }
    }
    background: Rectangle {
        color: control.enabled && (control.checked || control.hovered) ? Studio.raised : "transparent"
        border.width: control.visualFocus ? 2 : 0
        border.color: Studio.focus
        Rectangle {
            anchors.bottom: parent.bottom
            width: parent.width
            height: 2
            color: Studio.accent
            visible: control.enabled && control.checked && !control.selectionDot
        }
    }
}
