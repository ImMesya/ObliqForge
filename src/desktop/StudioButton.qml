import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Button {
    id: control
    property string glyph: ""
    property string endGlyph: ""
    property string hint: ""
    property bool alignLeft: false
    property bool linkStyle: false
    property int iconSpacing: 8
    readonly property color ink: !enabled ? Studio.disabled : highlighted ? Studio.primaryText : linkStyle ? Studio.focus : Studio.text
    implicitHeight: highlighted ? Studio.action : Studio.control
    leftPadding: 12
    rightPadding: 12
    font.weight: highlighted ? Font.DemiBold : Font.Normal
    contentItem: Item {
        implicitWidth: caption.implicitWidth + (control.glyph ? Studio.icon + (control.text ? control.iconSpacing : 0) : 0) + (control.endGlyph ? Studio.icon + control.iconSpacing : 0)
        implicitHeight: Math.max(Studio.icon, caption.implicitHeight)
        RowLayout {
            anchors.fill: parent
            spacing: 0
            Item {
                Layout.fillWidth: true
                visible: !control.alignLeft
            }
            StudioIcon {
                name: control.glyph
                ink: control.ink
                visible: !!name
                Layout.rightMargin: control.text ? control.iconSpacing : 0
            }
            Label {
                id: caption
                visible: !!text
                Layout.fillWidth: control.alignLeft
                Layout.maximumWidth: parent.width - (control.glyph ? Studio.icon + control.iconSpacing : 0) - (control.endGlyph ? Studio.icon + control.iconSpacing : 0)
                text: control.text
                textFormat: Text.PlainText
                font: control.font
                color: control.ink
                elide: Text.ElideRight
            }
            StudioIcon {
                name: control.endGlyph
                ink: control.ink
                visible: !!name
                Layout.leftMargin: control.iconSpacing
            }
            Item {
                Layout.fillWidth: true
                visible: !control.alignLeft
            }
        }
    }
    background: Rectangle {
        radius: Studio.radius
        color: !control.enabled ? (control.flat ? "transparent" : Studio.panel) : control.highlighted ? (control.down ? Studio.primaryPressed : control.hovered ? Studio.primaryHover : Studio.primary) : control.checked ? Studio.selection : control.hovered || control.down ? Studio.raised : "transparent"
        border.width: control.visualFocus ? 2 : control.flat ? 0 : 1
        border.color: control.visualFocus ? Studio.focus : control.checked ? Studio.accent : control.highlighted && control.enabled ? "transparent" : control.enabled ? Studio.border : Studio.divider
    }
    ToolTip.visible: hovered && (!!hint || caption.truncated)
    ToolTip.text: hint || text
}
