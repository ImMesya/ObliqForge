import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

Rectangle {
    id: panel
    required property string projectName
    required property bool busy
    required property bool referenceMode
    required property var assignments
    property bool showPhotoControls: true
    property string photoId: ""
    readonly property var selectedPhoto: photoWorkspace.photos.find(photo => photo.image_id === photoId) || ({})
    function chooseFirst() {
        const first = grid.model.find(entry => entry.photo?.image_id);
        if (first) {
            photoId = first.photo.image_id;
            photoChosen();
        }
    }
    signal photoChosen
    signal newProject
    signal openProject
    signal openMasks
    signal collapse
    color: Studio.panel

    FolderDialog {
        id: folder
        objectName: "guidedFolderPicker"
        title: qsTr("Choose a photo folder")
        onAccepted: if (!panel.busy)
            controller.importPhotos(selectedFolder.toString())
    }
    FileDialog {
        id: files
        objectName: "guidedFilesPicker"
        title: qsTr("Choose photographs")
        fileMode: FileDialog.OpenFiles
        nameFilters: [qsTr("Photographs (*.jpg *.jpeg *.png)")]
        onAccepted: if (!panel.busy)
            controller.importPhotos(selectedFiles.join("\n"))
    }
    Connections {
        target: controller
        function onProjectChanged() {
            panel.photoId = "";
            grid.currentIndex = -1;
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 12
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            StudioButton {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: panel.projectName
                glyph: "folder"
                endGlyph: "down"
                alignLeft: true
                enabled: !panel.busy
                Accessible.name: qsTr("Project menu")
                onClicked: projects.popup(0, height)
                Menu {
                    id: projects
                    StudioMenuItem {
                        text: qsTr("New project…")
                        onTriggered: panel.newProject()
                    }
                    StudioMenuItem {
                        text: qsTr("Open project…")
                        onTriggered: panel.openProject()
                    }
                }
            }
            StudioButton {
                glyph: "left"
                leftPadding: 4
                rightPadding: 4
                flat: true
                hint: qsTr("Hide photos")
                Accessible.name: qsTr("Hide photos")
                onClicked: panel.collapse()
            }
        }
        RowLayout {
            visible: panel.showPhotoControls
            Layout.fillWidth: true
            spacing: 4
            Label {
                Layout.fillWidth: true
                text: qsTr("Source photos")
                font.pointSize: Studio.sectionPt
                font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
            StudioButton {
                objectName: "studioAddPhotos"
                text: panel.width < 232 ? "" : qsTr("Add photos")
                Accessible.name: qsTr("Add photos")
                hint: qsTr("Add photos")
                glyph: "image-add"
                leftPadding: 4
                rightPadding: 4
                iconSpacing: 4
                highlighted: photoWorkspace.photosReady && !photoWorkspace.photos.length
                enabled: controller.connected && !panel.busy
                onClicked: addMenu.popup(0, height)
                Menu {
                    id: addMenu
                    StudioMenuItem {
                        objectName: "guidedAddFolder"
                        text: qsTr("Folder…")
                        onTriggered: folder.open()
                    }
                    StudioMenuItem {
                        objectName: "guidedAddFiles"
                        text: qsTr("Files…")
                        onTriggered: files.open()
                    }
                    MenuSeparator {}
                    StudioMenuItem {
                        objectName: "openPhotoMasks"
                        text: qsTr("Photo masks…")
                        enabled: controller.connected && !!controller.maskTransferRoot && !panel.busy
                        onClicked: panel.openMasks()
                    }
                }
            }
        }
        Label {
            Layout.fillWidth: true
            visible: panel.showPhotoControls && photoWorkspace.photosReady && !photoWorkspace.photos.length && !panel.referenceMode
            text: qsTr("Add a folder or choose individual image files.")
            wrapMode: Text.Wrap
            color: Studio.secondary
        }
        GridView {
            id: grid
            objectName: "studioPhotoGrid"
            visible: panel.showPhotoControls
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(contentHeight, Math.max(0, panel.height - 128))
            Layout.rightMargin: -8
            clip: true
            cellWidth: Math.floor(width / 2)
            cellHeight: Math.round((cellWidth - 8) * 0.76) + 32
            currentIndex: -1
            keyNavigationEnabled: true
            model: panel.referenceMode ? (panel.assignments.slots || []) : photoWorkspace.photos.map(photo => ({
                        photo: photo
                    }))
            ScrollBar.vertical: ScrollBar {}
            delegate: Item {
                id: tile
                required property var modelData
                required property int index
                readonly property var photo: modelData.photo || ({})
                readonly property string title: modelData.role || photo.name || qsTr("Photo")
                readonly property string issue: modelData.issue || (thumbnail.status === Image.Error ? qsTr("Photo could not be displayed") : "")
                width: grid.cellWidth
                height: grid.cellHeight
                AbstractButton {
                    id: card
                    anchors.fill: parent
                    anchors.rightMargin: 8
                    anchors.bottomMargin: 8
                    hoverEnabled: true
                    enabled: !!tile.photo.image_id
                    checked: enabled && panel.photoId === tile.photo.image_id
                    text: tile.title
                    Accessible.description: tile.issue || tile.photo.display_path || qsTr("Missing view")
                    onClicked: {
                        grid.currentIndex = tile.index;
                        panel.photoId = tile.photo.image_id;
                        panel.photoChosen();
                    }
                    background: Rectangle {
                        radius: Studio.thumbnailRadius
                        color: card.checked ? Studio.selection : Studio.raised
                    }
                    contentItem: Item {
                        clip: true
                        Image {
                            id: thumbnail
                            anchors.fill: parent
                            anchors.margins: 2
                            anchors.bottomMargin: 24
                            source: controller.photoUrl(tile.photo.thumbnail_path || tile.photo.display_path || "")
                            sourceSize.width: 256
                            sourceSize.height: 256
                            fillMode: Image.PreserveAspectFit
                            asynchronous: true
                            autoTransform: !tile.photo.thumbnail_path
                        }
                        Label {
                            anchors.centerIn: thumbnail
                            text: !tile.photo.image_id ? qsTr("Missing") : tile.issue ? "!" : ""
                            color: tile.issue ? Studio.error : Studio.secondary
                        }
                        Label {
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.bottom: parent.bottom
                            anchors.margins: 4
                            horizontalAlignment: Text.AlignHCenter
                            text: tile.title
                            color: tile.issue ? Studio.error : Studio.text
                            font.pointSize: Studio.secondaryPt
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                        }
                    }
                    Rectangle {
                        anchors.fill: parent
                        color: "transparent"
                        radius: Studio.thumbnailRadius
                        border.width: card.checked || card.visualFocus ? 2 : 1
                        border.color: card.visualFocus ? Studio.focus : card.checked ? Studio.accent : tile.issue ? Studio.error : Studio.divider
                    }
                    ToolTip.visible: card.hovered
                    ToolTip.text: [tile.title, tile.photo.name, tile.photo.display_path, tile.issue].filter(s => !!s).join("\n")
                }
            }
        }
        RowLayout {
            visible: panel.showPhotoControls
            Layout.fillWidth: true
            Layout.minimumHeight: 28
            StudioIcon {
                name: "check"
                ink: Studio.secondary
                visible: panel.referenceMode && photoWorkspace.photosReady && !panel.assignments.error && !controller.importingPhotos
            }
            Label {
                objectName: "guidedPhotoCount"
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: photoWorkspace.error ? Studio.error : Studio.secondary
                font.pointSize: Studio.secondaryPt
                text: controller.importingPhotos ? qsTr("Adding photos…") : !photoWorkspace.photosReady ? (photoWorkspace.error || qsTr("Reading project photos…")) : panel.referenceMode ? qsTr("%1 of 8 views assigned").arg(panel.assignments.assigned || 0) : photoWorkspace.photos.length === 1 ? qsTr("1 photo in this project") : qsTr("%1 photos in this project").arg(photoWorkspace.photos.length)
            }
        }
        Item {
            Layout.fillHeight: true
        }
    }
}
