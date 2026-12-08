import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: panel
    required property bool allowed
    signal masksRequested
    spacing: 6
    function roiLabel(policy) {
        return ({ disabled: qsTr("Disabled"), "legacy-auto": qsTr("Legacy automatic mode") })[policy] || policy;
    }
    function qualificationLabel(status) {
        return ({
            qualified: qsTr("Qualified"),
            candidate: qsTr("Candidate"),
            legacy_known_failure: qsTr("Known failure in the legacy profile")
        })[status] || Studio.quality(status);
    }
    Label {
        text: qsTr("Scan master and masks")
        font.weight: Font.DemiBold
    }
    StudioButton {
        text: qsTr("Photo masks…")
        enabled: panel.allowed && controller.connected && !!controller.maskTransferRoot
        onClicked: panel.masksRequested()
    }
    ComboBox {
        id: profile
        objectName: "profileSelector"
        Layout.fillWidth: true
        model: controller.profileDetails
        textRole: "label"
        valueRole: "key"
        property string selectedKey: ""
        property var detail: currentIndex >= 0 && currentIndex < model.length ? model[currentIndex] : ({})
        function synchronize() {
            if (!model.length) {
                currentIndex = -1;
                return;
            }
            if (!selectedKey) {
                selectedKey = Studio.scanProfileKey(controller, false);
                if (!selectedKey) {
                    currentIndex = -1;
                    return;
                }
            }
            for (let i = 0; i < model.length; ++i)
                if (model[i].key === selectedKey) {
                    currentIndex = i;
                    return;
                }
            currentIndex = -1;
        }
        onModelChanged: synchronize()
        onActivated: {
            selectedKey = detail.key || "";
            if (selectedKey === "cpu-masks-v1" || selectedKey === "cuda-masks-v1")
                fixture.currentIndex = 0;
        }
    }
    Connections {
        target: controller
        function onChanged() {
            profile.synchronize();
        }
    }
    Label {
        objectName: "profileQualification"
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        font.pixelSize: 12
        text: profile.detail.key ? qsTr("%1 v%2\nROI: %3 · qualification: %4").arg(profile.detail.profile_id).arg(profile.detail.profile_version).arg(panel.roiLabel(profile.detail.roi_policy)).arg(panel.qualificationLabel(profile.detail.qualification_status)) : qsTr("Waiting for worker profiles.")
        color: Studio.secondary
    }
    Label {
        objectName: "profileWarnings"
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        font.pixelSize: 12
        text: profile.detail.warning_text || ""
        visible: text.length > 0
        color: Studio.warning
    }
    StudioCombo {
        id: fixture
        Layout.fillWidth: true
        model: ["custom", "buddha"]
        enabled: !reconstructionMaskMode.maskProfile
        optionLabel: index => index === 1 ? qsTr("Buddha v1 qualification") : qsTr("My photographs")
    }
    StudioCombo {
        id: reconstructionMaskMode
        objectName: "reconstructionMaskMode"
        Layout.fillWidth: true
        property bool maskProfile: profile.detail.key === "cpu-masks-v1" || profile.detail.key === "cuda-masks-v1"
        visible: maskProfile
        model: ["full", "unmasked"]
        currentIndex: -1
        optionLabel: index => index === 0 ? qsTr("Published mask version") : index === 1 ? qsTr("No user masks / validity only") : qsTr("Choose mask policy explicitly")
        property string mode: currentIndex === 0 ? "full" : currentIndex === 1 ? "unmasked" : ""
        property var reference: photoWorkspace.selectedSet.artifact_id ? ({
                artifact_id: photoWorkspace.selectedSet.artifact_id,
                manifest_sha256: photoWorkspace.selectedSet.manifest_sha256
            }) : ({})
        property bool valid: !maskProfile || (currentIndex === 1 || (currentIndex === 0 && !!reference.artifact_id && photoWorkspace.entriesReady))
    }
    Label {
        visible: reconstructionMaskMode.maskProfile
        text: reconstructionMaskMode.currentIndex === 0 ? (photoWorkspace.selectedSet.artifact_id ? qsTr("Pinned mask set: %1").arg(photoWorkspace.selectedSet.artifact_id) : qsTr("Choose a published version in Photo masks…")) : qsTr("Mask mode is explicit. Drafts and overlay visibility never change a queued job.")
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        font.pixelSize: 11
    }
    ColumnLayout {
        objectName: "maskStageSupportPanel"
        Layout.fillWidth: true
        visible: reconstructionMaskMode.maskProfile
        Label {
            text: qsTr("Mask support by stage")
            font.weight: Font.DemiBold
            font.pixelSize: 12
        }
        Repeater {
            objectName: "maskStageSupportRows"
            model: controller.maskStageSupport
            delegate: Label {
                required property var modelData
                objectName: "maskStageSupport_" + modelData.id
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                font.pixelSize: 11
                text: modelData.label + " · " + (modelData.implemented ? qsTr("Implemented") : qsTr("Not implemented")) + " · " + modelData.execution_status + "\n" + modelData.scope
                color: modelData.execution_status === "failed" ? Studio.error : modelData.execution_status === "passed" ? Studio.success : Studio.warning
            }
        }
        Label {
            text: controller.maskStageSupport.length ? qsTr("Execution evidence applies only to its declared inputs and versions.") : qsTr("Stage-specific execution evidence has not been supplied by this worker.")
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            font.pixelSize: 11
        }
        Label {
            objectName: "maskCameraLimits"
            text: controller.maskCameraLimits
            visible: text.length > 0
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            font.pixelSize: 11
            color: Studio.warning
        }
        Button {
            objectName: "refreshMaskSupport"
            text: qsTr("Refresh support evidence")
            enabled: controller.connected
            onClicked: controller.refreshCapabilities()
        }
    }
    Button {
        objectName: "planReconstruction"
        text: qsTr("Plan reconstruction")
        Layout.fillWidth: true
        enabled: panel.allowed && controller.connected && !!controller.projectId && photoWorkspace.photosReady && photoWorkspace.photos.length >= 3 && profile.currentIndex >= 0 && reconstructionMaskMode.valid
        onClicked: controller.planReconstruction(profile.detail.key, fixture.currentText, reconstructionMaskMode.reference, reconstructionMaskMode.maskProfile ? reconstructionMaskMode.mode : "")
    }
    Label {
        text: controller.pipelinePlan
        visible: text.length > 0
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        font.pixelSize: 10
    }
    Label {
        text: qsTr("One reconstruction runs at a time. Closing this window leaves accepted jobs running.")
        wrapMode: Text.Wrap
        Layout.fillWidth: true
        color: Studio.secondary
        font.pixelSize: 12
    }
    Button {
        objectName: "startReconstruction"
        text: qsTr("Build scan master")
        Layout.fillWidth: true
        enabled: panel.allowed && controller.connected && controller.projectId.length > 0 && photoWorkspace.photosReady && photoWorkspace.photos.length >= 3 && !controller.submittingScan && profile.currentIndex >= 0 && reconstructionMaskMode.valid
        onClicked: {
            if (reconstructionMaskMode.maskProfile)
                controller.reconstructMasked(profile.detail.key, fixture.currentText, reconstructionMaskMode.reference, reconstructionMaskMode.mode);
            else
                controller.reconstruct(profile.detail.key, fixture.currentText);
        }
    }
}
