import QtQuick
import QtQuick.Controls

MenuItem {
    id: control

    palette.windowText: enabled ? Studio.text : Studio.disabled
    palette.disabled.windowText: Studio.disabled

    background: Rectangle {
        implicitWidth: 200
        implicitHeight: 40
        x: 1
        y: 1
        width: control.width - 2
        height: control.height - 2
        color: control.enabled && control.highlighted ? Studio.selection : "transparent"
    }
}
