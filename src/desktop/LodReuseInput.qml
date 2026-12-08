import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: input
    required property int levelIndex
    property var artifacts: []
    readonly property int mode: method.currentIndex
    readonly property var reference: ({artifact_id: artifactId.text.trim(), manifest_sha256: manifestSha.text.trim()})
    readonly property bool valid: mode===0 || (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(reference.artifact_id) && reference.artifact_id!=="00000000-0000-0000-0000-000000000000" && /^[0-9a-f]{64}$/.test(reference.manifest_sha256))
    property var candidates: artifacts.filter(a=>a.state==="ready" && a.effective_usability!==false && a.kind===(mode===1?"asset_export":"optimized_mesh"))
    function reset() { method.currentIndex=0;artifactId.text="";manifestSha.text="";candidate.currentIndex=-1 }
    spacing: 4
    StudioCombo {
        id: method; objectName: "lodReuseMode"+input.levelIndex; Layout.fillWidth: true
        model: ["build", "reuse_export", "reuse_geometry"]
        optionLabel: index => (index === 1 ? qsTr("LOD%1: use saved export") : index === 2 ? qsTr("LOD%1: use saved geometry") : qsTr("LOD%1: build from LOD0")).arg(input.levelIndex)
        onActivated: { artifactId.text="";manifestSha.text="";candidate.currentIndex=-1 }
    }
    StudioCombo {
        id: candidate; objectName: "lodReuseCandidate"+input.levelIndex; visible: input.mode>0; Layout.fillWidth: true
        model: input.candidates; textRole: "artifact_id"; currentIndex: -1
        optionLabel: (index, label) => index < 0 ? qsTr("Choose saved artifact, or enter ID below")
            : label.slice(0, 8) + " · " + (model[index]?.actual_triangles ? qsTr("%1 triangles").arg(Studio.count(model[index].actual_triangles)) : qsTr("Not recorded"))
        onActivated: if(currentIndex>=0){artifactId.text=model[currentIndex].artifact_id;manifestSha.text=model[currentIndex].manifest_sha256 || ""}
    }
    TextField { id: artifactId; objectName: "lodReuseArtifact"+input.levelIndex; visible: input.mode>0; Layout.fillWidth: true; placeholderText: qsTr("Artifact UUID"); selectByMouse: true }
    TextField { id: manifestSha; objectName: "lodReuseSha"+input.levelIndex; visible: input.mode>0; Layout.fillWidth: true; placeholderText: qsTr("Expected manifest SHA256 (64 lowercase hex)"); selectByMouse: true }
    Label {
        visible: input.mode>0; Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 11; color: input.valid?Studio.secondary:Studio.warning
        text: input.mode===1? qsTr("Keep this export's original UV, maps and version. Worker checks its content and source before reuse.") : qsTr("Keep this geometry and corner normals; create new UV, maps and export. Worker checks its content and source.")
    }
}
