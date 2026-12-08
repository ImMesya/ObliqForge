import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

Dialog {
    id: blenderDialog
    objectName: "blenderSettingsDialog"
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: 580
    modal: true
    title: qsTr("Blender settings")
    standardButtons: Dialog.Close
    onOpened: controller.inspectBlenderLocation()
    contentItem: BlenderSettingsPane {}
}
