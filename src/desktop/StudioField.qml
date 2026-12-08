import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: field
    required property string label
    property int labelWidth: 96
    default property alias controls: value.data
    spacing: 12
    data: [
        Label {
            Layout.preferredWidth: field.labelWidth
            Layout.alignment: Qt.AlignTop
            Layout.minimumHeight: Studio.control
            verticalAlignment: Text.AlignVCenter
            wrapMode: Text.Wrap
            text: field.label
        },
        ColumnLayout {
            id: value
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 4
        }
    ]
}
