import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: panel
    objectName: "exportProfilePanel"
    property bool externalAction: false
    readonly property alias submitAction: submit
    readonly property alias planAction: preflight
    readonly property var selected: controller.selectedArtifact.manifest || {}
    readonly property string sourceId: controller.selectedArtifactId
    readonly property string sourceKind: selected.kind || ""
    readonly property bool sourceValid: ["asset_export", "lod_set"].includes(sourceKind) && controller.selectedArtifact.effective_usability !== false
    readonly property var profile: controller.exportProfiles[profilePicker.currentIndex] || {}
    readonly property var plan: controller.exportPlan
    readonly property string unrealStatus: plan.unreal_import || profile.unreal_import || "unverified"
    readonly property bool valid: sourceValid && !!profile.export_profile && profile.available === true && axes.currentIndex >= 0 && units.currentIndex >= 0 && positive(scale) && (units.currentIndex === 0 ? unknown.checked : positive(meters))
    spacing: 8

    function positive(field) {
        return field.acceptableInput && Number(field.text) > 0;
    }
    function invalidate() {
        controller.invalidateExportPlan();
    }
    function parameters() {
        return {
            format: "fbx",
            export_profile: profile.export_profile,
            units: units.currentIndex === 0 ? {
                mode: "source_units_unknown",
                acknowledge: unknown.checked
            } : {
                mode: "user_declared_units",
                meters_per_source_unit: Number(meters.text)
            },
            source_axes: axes.values[axes.currentIndex],
            uniform_scale: Number(scale.text)
        };
    }
    onSourceIdChanged: invalidate()

    StudioField {
        label: qsTr("Profile")
        Layout.fillWidth: true
        StudioCombo {
            id: profilePicker
            objectName: "fbxProfile"
            Layout.fillWidth: true
            model: controller.exportProfiles
            textRole: "label"
            currentIndex: -1
            displayText: currentIndex < 0 ? qsTr("Choose export profile") : currentText
            onCurrentIndexChanged: panel.invalidate()
        }
        StudioButton {
            text: qsTr("Refresh profiles")
            visible: controller.exportProfiles.length === 0
            flat: true
            linkStyle: true
            enabled: controller.connected
            onClicked: controller.refreshExportProfiles()
        }
    }
    StudioField {
        label: qsTr("Source units")
        Layout.fillWidth: true
        StudioCombo {
            id: units
            objectName: "fbxUnits"
            Layout.fillWidth: true
            model: ["source_units_unknown", "user_declared_units"]
            currentIndex: -1
            optionLabel: index => index === 0 ? qsTr("Unknown source units")
                               : index === 1 ? qsTr("User-declared meters per source unit") : qsTr("Choose unit provenance")
            onCurrentIndexChanged: panel.invalidate()
        }
        CheckBox {
            id: unknown
            objectName: "fbxUnknownUnits"
            visible: units.currentIndex === 0
            text: qsTr("Accept the profile’s arbitrary-unit convention")
            onCheckedChanged: panel.invalidate()
        }
        TextField {
            id: meters
            objectName: "fbxMetersPerUnit"
            visible: units.currentIndex === 1
            Layout.fillWidth: true
            text: "1"
            Accessible.name: qsTr("Meters per source unit")
            validator: DoubleValidator {
                bottom: 0
                notation: DoubleValidator.ScientificNotation
                locale: "C"
            }
            onTextChanged: panel.invalidate()
        }
    }
    StudioField {
        label: qsTr("Source axes")
        Layout.fillWidth: true
        StudioCombo {
            id: axes
            objectName: "fbxSourceAxes"
            Layout.fillWidth: true
            readonly property var values: ["z_up_y_forward", "y_up_minus_z_forward"]
            model: values
            currentIndex: -1
            optionLabel: index => index === 0 ? qsTr("Z up, +Y forward")
                               : index === 1 ? qsTr("Y up, −Z forward") : qsTr("Declare the source numeric basis")
            onCurrentIndexChanged: panel.invalidate()
        }
    }
    StudioField {
        label: qsTr("Uniform scale")
        Layout.fillWidth: true
        TextField {
            id: scale
            objectName: "fbxUniformScale"
            Layout.fillWidth: true
            text: "1"
            Accessible.name: qsTr("Uniform scale")
            validator: DoubleValidator {
                bottom: 0
                notation: DoubleValidator.ScientificNotation
                locale: "C"
            }
            onTextChanged: panel.invalidate()
        }
        Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: Studio.secondary
            font.pointSize: Studio.secondaryPt
            text: qsTr("The source has no measured physical scale. Enter decimals with a point.")
        }
    }
    StudioButton {
        id: showDetails
        text: qsTr("Format details")
        glyph: checked ? "down" : "right"
        flat: true
        checkable: true
    }
    ColumnLayout {
        visible: showDetails.checked
        Layout.fillWidth: true
        Label {
            objectName: "fbxSource"
            Layout.fillWidth: true
            text: [panel.sourceId, controller.selectedArtifact.manifest_sha256].filter(Boolean).join("\n")
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            color: Studio.secondary
            font.pointSize: Studio.secondaryPt
        }
        Label {
            objectName: "fbxProfilePolicy"
            Layout.fillWidth: true
            text: panel.profile.export_profile ? JSON.stringify(panel.profile, null, 2) : qsTr("Choose an available pinned profile")
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            font.pointSize: Studio.secondaryPt
        }
        Label {
            objectName: "fbxExportPlan"
            Layout.fillWidth: true
            text: controller.exportPlanReady ? JSON.stringify(panel.plan, null, 2) : qsTr("Any parameter change requires a fresh verification.")
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            font.pointSize: Studio.secondaryPt
        }
    }
    Label {
        objectName: "fbxUnrealStatus"
        Layout.fillWidth: true
        readonly property string statusCode: panel.unrealStatus
        text: qsTr("Unreal import: %1").arg(statusCode === "unverified" ? qsTr("Unverified") : statusCode)
        wrapMode: Text.Wrap
        color: Studio.warning
        font.pointSize: Studio.secondaryPt
    }
    StudioButton {
        id: preflight
        objectName: "planFbxExport"
        visible: !panel.externalAction
        text: controller.exportPlanning ? qsTr("Verifying…") : qsTr("Verify source")
        enabled: controller.connected && panel.valid && !controller.exportPlanning
        onClicked: controller.planExport(panel.sourceId, panel.parameters())
    }
    StudioButton {
        id: submit
        objectName: "submitFbxExport"
        visible: !panel.externalAction
        text: qsTr("Export FBX")
        enabled: controller.connected && panel.valid && controller.exportPlanReady
        onClicked: controller.submitPlannedExport(panel.sourceId, panel.parameters())
    }
}
