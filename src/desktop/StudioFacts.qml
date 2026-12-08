import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: rows
    required property var facts
    spacing: 0
    Repeater {
        model: rows.facts
        delegate: ColumnLayout {
            required property var modelData
            Layout.fillWidth: true
            spacing: 0
            RowLayout {
                Layout.fillWidth: true
                Layout.minimumHeight: 28
                spacing: 8
                Label {
                    text: modelData.label
                    color: Studio.secondary
                }
                Label {
                    Layout.fillWidth: true
                    text: modelData.value
                    horizontalAlignment: Text.AlignRight
                    elide: Text.ElideRight
                    textFormat: Text.PlainText
                }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Studio.divider
            }
        }
    }
}
