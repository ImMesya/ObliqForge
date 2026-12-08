import QtQuick
import QtQuick.Controls

ComboBox {
    id: control
    property var optionLabel: (index, label) => label
    displayText: optionLabel(currentIndex, currentText)
    delegate: ItemDelegate {
        required property int index
        required property var model
        width: ListView.view.width
        text: control.optionLabel(index, model[control.textRole] ?? "")
        palette.text: control.palette.text
        palette.highlightedText: control.palette.highlightedText
        font.weight: control.currentIndex === index ? Font.DemiBold : Font.Normal
        highlighted: control.highlightedIndex === index
        hoverEnabled: control.hoverEnabled
    }
    implicitHeight: Studio.control
    leftPadding: 8
    rightPadding: 24
    indicator: StudioIcon {
        x: control.width - width - 8
        y: (control.height - height) / 2
        name: "down"
        rotation: control.popup.visible ? 180 : 0
        ink: control.enabled ? Studio.secondary : Studio.disabled
    }
    background: Rectangle {
        color: control.hovered ? Studio.raised : Studio.viewport
        radius: Studio.radius
        border.width: control.visualFocus ? 2 : 1
        border.color: control.visualFocus ? Studio.focus : control.enabled ? Studio.border : Studio.divider
    }
}
