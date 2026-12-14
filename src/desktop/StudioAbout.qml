import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

StudioDialog {
    id: about
    objectName: "studioAbout"
    parent: Overlay.overlay
    anchors.centerIn: parent
    title: qsTr("About ObliqForge")
    modal: true
    width: parent ? Math.min(500, parent.width - 32) : 500
    closePolicy: Popup.CloseOnEscape

    component AboutLink: StudioButton {
        required property url destination
        linkStyle: true
        onClicked: Qt.openUrlExternally(destination)
    }

    contentItem: ScrollView {
        id: aboutScroll
        contentWidth: availableWidth
        implicitHeight: about.parent ? Math.min(aboutContent.implicitHeight,
                                                Math.max(0, about.parent.height - about.header.implicitHeight
                                                         - about.topPadding - about.bottomPadding - 32)) : aboutContent.implicitHeight
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ColumnLayout {
            id: aboutContent
            width: aboutScroll.availableWidth
            spacing: 8
            RowLayout {
                spacing: 10
                Image {
                    Layout.preferredWidth: 40
                    Layout.preferredHeight: 40
                    source: "brand/obliqforge_mark.png"
                    fillMode: Image.PreserveAspectFit
                }
                Label {
                    text: qsTr("Version %1").arg(Qt.application.version)
                    font.pointSize: Studio.sectionPt
                    font.weight: Font.DemiBold
                }
            }
            Label {
                Layout.fillWidth: true
                text: qsTr("Optimize static 3D models for games on your computer. Simplify meshes, bake textures, compare fine details, and export GLB, OBJ, or FBX.")
                color: Studio.text
                wrapMode: Text.Wrap
            }
            Flow {
                Layout.fillWidth: true
                spacing: 8
                AboutLink {
                    objectName: "aboutGitHub"
                    text: "GitHub"
                    destination: "https://github.com/ImMesya/ObliqForge"
                }
                AboutLink {
                    objectName: "aboutPatreon"
                    text: qsTr("Support on Patreon")
                    destination: "https://www.patreon.com/mesya"
                }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Studio.divider
            }
            Label {
                text: qsTr("License")
                color: Studio.text
                font.weight: Font.DemiBold
            }
            Flow {
                Layout.fillWidth: true
                spacing: 8
                AboutLink {
                    objectName: "aboutLicense"
                    text: "AGPL-3.0-or-later"
                    flat: true
                    destination: "https://github.com/ImMesya/ObliqForge/blob/main/LICENSE"
                }
                AboutLink {
                    objectName: "aboutNotices"
                    text: qsTr("Third-party notices")
                    flat: true
                    destination: "https://github.com/ImMesya/ObliqForge/blob/main/THIRD_PARTY_NOTICES.md"
                }
            }
        }
    }
}
