import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: form
    required property string format
    readonly property bool valid: unknownScale.checked && scale.acceptableInput && roughness.acceptableInput && metallic.acceptableInput
    spacing: 8

    function submit(sourceId) {
        if (valid)
            controller.processArtifact("export_asset", sourceId, {
                format: bundle.checked ? "both" : format,
                allow_unknown_scale: unknownScale.checked,
                scale: Number(scale.text),
                roughness: Number(roughness.text),
                metallic: Number(metallic.text)
            });
    }

    CheckBox {
        id: bundle
        objectName: "studioExportBundle"
        text: qsTr("Include both GLB and OBJ")
    }
    CheckBox {
        id: unknownScale
        objectName: "allowUnknownScale"
        text: qsTr("Accept arbitrary source scale")
    }
    StudioButton {
        id: options
        text: qsTr("Format options")
        glyph: checked ? "down" : "right"
        flat: true
        checkable: true
    }
    GridLayout {
        columns: 2
        visible: options.checked
        Layout.fillWidth: true
        Label {
            text: qsTr("Scale factor")
        }
        TextField {
            id: scale
            objectName: "exportScale"
            text: "1"
            Layout.fillWidth: true
            validator: DoubleValidator {
                locale: "C"
                bottom: 0.000001
                top: 1000000
            }
        }
        Label {
            text: qsTr("Roughness")
        }
        TextField {
            id: roughness
            objectName: "exportRoughness"
            text: "0.8"
            Layout.fillWidth: true
            validator: DoubleValidator {
                locale: "C"
                bottom: 0
                top: 1
            }
        }
        Label {
            text: qsTr("Metallic")
        }
        TextField {
            id: metallic
            objectName: "exportMetallic"
            text: "0"
            Layout.fillWidth: true
            validator: DoubleValidator {
                locale: "C"
                bottom: 0
                top: 1
            }
        }
    }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: Studio.warning
        text: qsTr("The scan has no measured physical scale.")
    }
}
