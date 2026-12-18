import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import QtQuick3D
import QtQuick3D.Helpers

Rectangle {
    id: panel
    required property var photo
    required property var resultInfo
    required property bool previous
    required property bool photosHidden
    required property bool photoAvailable
    required property string emptyModelHint
    required property var photoAssignment
    signal revealPhotos
    signal choosePhoto
    property int mode: 0
    property bool actualPhotoSize: false
    readonly property bool canZoomPhoto: photo.width > 0 && photo.height > 0 && photo.width * photo.height <= 16000000
    readonly property int fittedPercent: photo.width > 0 && photo.height > 0
        ? Math.round(100 * photoSurface.Screen.devicePixelRatio * Math.min(photoSurface.width / photo.width, photoSurface.height / photo.height)) : 0
    property alias texturesEnabled: textureToggle.checked
    property bool userDisplayMode: false
    readonly property var displayViewer: lodView.activeViewer || viewer
    readonly property bool hasModel: displayViewer.parts.length > 0
    readonly property bool photoReady: preview.status === Image.Ready
    color: Studio.viewport

    function showPhoto() {
        if (photo.image_id)
            mode = 1;
    }
    function showModel() {
        mode = 0;
    }
    function chooseDisplay(color, lighting) {
        userDisplayMode = true;
        textureToggle.checked = color;
        materialToggle.checked = lighting;
    }
    function defaultDisplay(imported) {
        if (!userDisplayMode && !lodView.hasSet) {
            textureToggle.checked = true;
            materialToggle.checked = imported;
        }
    }
    function showUv() {
        if (hasModel)
            mode = 2;
    }
    onHasModelChanged: if (!hasModel && mode === 2) showModel()
    onPhotoChanged: {
        actualPhotoSize = false;
        if (!photo.image_id && mode === 1)
            showModel();
    }
    onActualPhotoSizeChanged: Qt.callLater(() => {
        photoSurface.contentX = actualPhotoSize ? (photoSurface.contentWidth - photoSurface.width) / 2 : 0
        photoSurface.contentY = actualPhotoSize ? (photoSurface.contentHeight - photoSurface.height) / 2 : 0
    })

    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 8
            Layout.rightMargin: 8
            StudioButton {
                visible: panel.photosHidden && !!controller.projectId
                text: qsTr("Photos")
                Accessible.name: qsTr("Show source photos")
                onClicked: panel.revealPhotos()
            }
            TabBar {
                id: modeTabs
                currentIndex: panel.mode
                background: Rectangle {
                    color: Studio.viewport
                }
                StudioTab {
                    text: qsTr("Model")
                    width: implicitWidth
                    onClicked: panel.showModel()
                }
                StudioTab {
                    text: qsTr("Photo")
                    width: implicitWidth
                    enabled: panel.photoAvailable
                    onClicked: panel.photo.image_id ? panel.showPhoto() : panel.choosePhoto()
                }
                StudioTab {
                    objectName: "studioUvTab"
                    text: qsTr("Texture / UV")
                    width: implicitWidth
                    enabled: panel.hasModel
                    onClicked: panel.showUv()
                }
            }
            Item {
                Layout.fillWidth: true
            }
        }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 1
            color: Studio.divider
        }
        RowLayout {
            id: modelBar
            Layout.fillWidth: true
            Layout.leftMargin: 8
            Layout.rightMargin: 8
            Layout.topMargin: 6
            Layout.bottomMargin: 6
            visible: panel.mode === 0
            StudioButton {
                objectName: "studioDisplay"
                glyph: "layers"
                endGlyph: "down"
                text: materialToggle.checked ? qsTr("Material") : textureToggle.checked ? qsTr("Textured") : qsTr("Solid")
                enabled: panel.hasModel
                onClicked: displayMenu.popup(0, height)
                Menu {
                    id: displayMenu
                    objectName: "studioDisplayMenu"
                    StudioMenuItem {
                        objectName: "solidMode"
                        text: qsTr("Solid")
                        checkable: true
                        checked: !textureToggle.checked && !materialToggle.checked
                        enabled: !checked
                        onTriggered: panel.chooseDisplay(false, false)
                    }
                    StudioMenuItem {
                        text: qsTr("Base color")
                        checkable: true
                        checked: textureToggle.checked && !materialToggle.checked
                        enabled: !checked
                        onTriggered: panel.chooseDisplay(true, false)
                    }
                    StudioMenuItem {
                        id: materialToggle
                        objectName: "materialToggle"
                        text: panel.displayViewer.hasFinalMaterial ? qsTr("Final material") : qsTr("Lit texture")
                        checkable: true
                        enabled: panel.hasModel
                        onTriggered: panel.chooseDisplay(true, true)
                    }
                    MenuSeparator {}
                    StudioMenuItem {
                        id: textureToggle
                        objectName: "textureToggle"
                        text: qsTr("Captured color")
                        visible: materialToggle.checked
                        checkable: true
                        checked: true
                        onTriggered: panel.userDisplayMode = true
                    }
                    StudioMenuItem {
                        id: wireToggle
                        objectName: "wireToggle"
                        text: qsTr("Triangle wire")
                        checkable: true
                    }
                    StudioMenuItem {
                        id: gridToggle
                        objectName: "studioViewportGrid"
                        text: qsTr("Viewport grid and axes")
                        checkable: true
                        checked: true
                    }
                    MenuSeparator {}
                    StudioMenuItem {
                        id: normalToggle
                        objectName: "normalToggle"
                        text: qsTr("Normal")
                        checkable: true
                        checked: true
                        enabled: panel.displayViewer.hasNormalMap
                        visible: enabled
                        onTriggered: if (checked) panel.chooseDisplay(textureToggle.checked, true)
                    }
                    StudioMenuItem {
                        id: aoToggle
                        objectName: "aoToggle"
                        text: qsTr("Ambient occlusion")
                        checkable: true
                        checked: true
                        enabled: panel.displayViewer.hasAoMap
                        visible: enabled
                        onTriggered: if (checked) panel.chooseDisplay(textureToggle.checked, true)
                    }
                    StudioMenuItem {
                        id: nativeWireToggle
                        objectName: "nativeWireToggle"
                        text: qsTr("Native quad edges (%1)").arg(panel.displayViewer.nativeEdgeCount)
                        checkable: true
                        enabled: panel.displayViewer.nativeWireGeometry !== null
                    }
                }
            }
            Rectangle {
                visible: modelBar.width >= 470
                width: 1
                height: 20
                color: Studio.divider
            }
            CheckBox {
                objectName: "studioWireframe"
                visible: modelBar.width >= 470
                enabled: panel.hasModel
                text: qsTr("Wireframe")
                checked: wireToggle.checked
                onToggled: wireToggle.checked = checked
                spacing: 8
                leftPadding: 4
                indicator: Rectangle {
                    x: 4
                    y: (parent.height - height) / 2
                    height: 16
                    width: 16
                    radius: 3
                    color: Studio.viewport
                    border.color: parent.visualFocus ? Studio.focus : Studio.border
                    StudioIcon {
                        anchors.fill: parent
                        anchors.margins: 1
                        name: "check"
                        visible: parent.parent.checked
                        ink: Studio.accent
                    }
                }
            }
            Connections {
                target: controller
                function onProjectChanged() {
                    panel.userDisplayMode = false;
                    materialToggle.checked = false;
                    panel.showModel();
                }
            }
            Item {
                Layout.fillWidth: true
            }
            StudioButton {
                objectName: "fitButton"
                text: qsTr("Fit")
                glyph: "fit"
                enabled: panel.hasModel
                onClicked: viewer.fit()
            }
            StudioButton {
                text: viewer.orthographic ? qsTr("Orthographic") : qsTr("Perspective")
                endGlyph: "down"
                enabled: panel.hasModel
                onClicked: cameraMenu.popup(0, height)
                ButtonGroup {
                    id: cameraChoices
                }
                Menu {
                    id: cameraMenu
                    StudioMenuItem {
                        text: qsTr("Perspective")
                        checkable: true
                        ButtonGroup.group: cameraChoices
                        checked: !viewer.orthographic
                        onTriggered: viewer.orthographic = false
                    }
                    StudioMenuItem {
                        objectName: "orthographicToggle"
                        text: qsTr("Orthographic")
                        checkable: true
                        ButtonGroup.group: cameraChoices
                        checked: viewer.orthographic
                        onToggled: viewer.orthographic = checked
                    }
                }
            }
        }
        RowLayout {
            visible: panel.mode === 1
            Layout.fillWidth: true
            Layout.margins: 8
            Item {
                Layout.fillWidth: true
            }
            StudioButton {
                objectName: "studioPhotoFit"
                text: qsTr("Fit")
                glyph: "fit"
                enabled: !!panel.photo.image_id
                onClicked: panel.actualPhotoSize = false
            }
            StudioCombo {
                id: photoZoom
                objectName: "studioPhotoZoom"
                Layout.preferredWidth: 92
                model: panel.canZoomPhoto ? ["fit", "100%"] : ["fit"]
                optionLabel: (index, label) => index === 0 ? qsTr("Fit") : label
                currentIndex: panel.actualPhotoSize ? 1 : 0
                displayText: panel.actualPhotoSize ? "100%" : panel.fittedPercent > 0 ? panel.fittedPercent + "%" : qsTr("Fit")
                Accessible.name: qsTr("Photo zoom")
                enabled: !!panel.photo.image_id
                onActivated: index => panel.actualPhotoSize = index === 1
            }
        }
        RowLayout {
            visible: panel.mode === 0 && lodView.hasSet
            Layout.fillWidth: true
            Layout.leftMargin: 8
            Layout.rightMargin: 8
            Layout.bottomMargin: 6
            StudioButton {
                text: qsTr("LOD %1").arg(lodView.currentLevel) + "  ▾"
                enabled: lodView.ready
                onClicked: lodMenu.popup(0, height)
                Menu {
                    id: lodMenu
                    StudioMenuItem {
                        text: qsTr("Automatic")
                        checkable: true
                        checked: lodView.autoMode
                        onTriggered: lodView.autoMode = checked
                    }
                    Instantiator {
                        model: lodView.levels
                        delegate: StudioMenuItem {
                            required property var modelData
                            text: qsTr("LOD %1").arg(modelData.index)
                            checkable: true
                            checked: !lodView.autoMode && lodView.currentLevel === modelData.index
                            onTriggered: {
                                lodView.autoMode = false;
                                lodView.selectLevel(modelData.index);
                            }
                        }
                        onObjectAdded: (index, item) => lodMenu.insertItem(index + 1, item)
                        onObjectRemoved: (index, item) => lodMenu.removeItem(item)
                    }
                }
            }
            Item {
                Layout.fillWidth: true
            }
        }
        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: panel.mode
            Item {
                View3D {
                    id: viewport
                    objectName: "runtimeViewport"
                    anchors.fill: parent
                    Component.onCompleted: lodView.attachViewport(viewport)
                    onWidthChanged: viewer.setAspect(width / Math.max(1, height))
                    onHeightChanged: viewer.setAspect(width / Math.max(1, height))
                    environment: SceneEnvironment {
                        objectName: "runtimeEnvironment"
                        backgroundMode: SceneEnvironment.Color
                        clearColor: Studio.viewport
                        antialiasingMode: SceneEnvironment.MSAA
                        antialiasingQuality: SceneEnvironment.High
                        debugSettings: DebugSettings {
                            objectName: "runtimeDebugSettings"
                            wireframeEnabled: wireToggle.checked
                        }
                    }
                    camera: viewer.orthographic ? orthoCamera : camera
                    PerspectiveCamera {
                        id: camera
                        objectName: "runtimeCamera"
                        position: viewer.cameraPosition
                        rotation: viewer.cameraRotation
                        fieldOfView: 45
                        clipNear: viewer.radius * 0.001
                        clipFar: viewer.radius * 5000
                    }
                    OrthographicCamera {
                        id: orthoCamera
                        objectName: "runtimeOrthoCamera"
                        position: viewer.cameraPosition
                        rotation: viewer.cameraRotation
                        clipNear: viewer.radius * 0.001
                        clipFar: viewer.radius * 5000
                        horizontalMagnification: Math.max(1, viewport.height) / Math.max(1e-12, viewer.orthographicHeight)
                        verticalMagnification: horizontalMagnification
                    }
                    DirectionalLight {
                        objectName: "runtimeLight"
                        rotation: viewer.cameraRotation
                        brightness: 1.1
                        ambientColor: "#505050"
                    }
                    Model {
                        visible: panel.hasModel && gridToggle.checked
                        position: viewer.gridCenter
                        rotation: viewer.gridRotation
                        castsShadows: false
                        receivesShadows: false
                        geometry: GridGeometry {
                            horizontalLines: 45
                            verticalLines: 45
                            horizontalStep: viewer.radius / 5
                            verticalStep: horizontalStep
                        }
                        materials: PrincipledMaterial {
                            lighting: PrincipledMaterial.NoLighting
                            baseColor: "#242a31"
                            opacity: 0.65
                            cullMode: Material.NoCulling
                        }
                    }
                    Repeater3D {
                        objectName: "runtimeParts"
                        model: lodView.hasSet ? lodView.residentParts : viewer.parts
                        delegate: Node {
                            required property var modelData
                            Model {
                                objectName: "runtimeSurface"
                                visible: modelData.lodIndex === undefined || (lodView.ready && lodView.currentLevel === modelData.lodIndex)
                                property int lodIndex: modelData.lodIndex === undefined ? -1 : modelData.lodIndex
                                geometry: modelData.geometry
                                materials: PrincipledMaterial {
                                    objectName: "runtimeMaterial"
                                    baseColor: textureToggle.checked ? modelData.diffuseColor : "#c3c8cb"
                                    baseColorMap: textureToggle.checked ? atlas : null
                                    lighting: textureToggle.checked && !materialToggle.checked ? PrincipledMaterial.NoLighting : PrincipledMaterial.FragmentLighting
                                    normalMap: materialToggle.checked && normalToggle.checked && modelData.normalData ? normalAtlas : null
                                    occlusionMap: materialToggle.checked && aoToggle.checked && modelData.aoData ? aoAtlas : null
                                    occlusionChannel: Material.R
                                    cullMode: Material.NoCulling
                                    roughness: materialToggle.checked && !modelData.packedOrm ? modelData.roughness : 1
                                    metalness: materialToggle.checked ? (modelData.packedOrm ? 1 : modelData.metallic) : 0
                                    roughnessMap: materialToggle.checked && modelData.packedOrm ? aoAtlas : null
                                    roughnessChannel: Material.G
                                    metalnessMap: materialToggle.checked && modelData.packedOrm ? aoAtlas : null
                                    metalnessChannel: Material.B
                                    specularAmount: materialToggle.checked ? 0.5 : 0
                                }
                                Texture {
                                    id: atlas
                                    objectName: "capturedTexture"
                                    textureData: modelData.textureData
                                    autoOrientation: false
                                    generateMipmaps: true
                                    minFilter: Texture.Linear
                                    mipFilter: Texture.Linear
                                    magFilter: Texture.Linear
                                }
                                Texture {
                                    id: normalAtlas
                                    objectName: "normalTexture"
                                    textureData: modelData.normalData
                                    autoOrientation: false
                                    generateMipmaps: true
                                    minFilter: Texture.Linear
                                    mipFilter: Texture.Linear
                                    magFilter: Texture.Linear
                                }
                                Texture {
                                    id: aoAtlas
                                    objectName: "aoTexture"
                                    textureData: modelData.aoData
                                    autoOrientation: false
                                    generateMipmaps: true
                                    minFilter: Texture.Linear
                                    mipFilter: Texture.Linear
                                    magFilter: Texture.Linear
                                }
                            }
                            ResourceLoader {
                                objectName: "lodResourceLoader"
                                geometries: modelData.lodIndex === undefined ? [] : (modelData.nativeWire ? [modelData.geometry, modelData.nativeWire] : [modelData.geometry])
                                textures: modelData.lodIndex === undefined ? [] : [atlas, normalAtlas, aoAtlas]
                            }
                        }
                    }
                    Model {
                        objectName: "nativeWireOverlay"
                        visible: nativeWireToggle.checked && panel.displayViewer.nativeWireGeometry !== null
                        geometry: panel.displayViewer.nativeWireGeometry
                        materials: PrincipledMaterial {
                            lighting: PrincipledMaterial.NoLighting
                            baseColor: "#ffd071"
                            cullMode: Material.NoCulling
                        }
                    }
                }
                MouseArea {
                    objectName: "viewportInput"
                    anchors.fill: parent
                    acceptedButtons: Qt.LeftButton | Qt.MiddleButton | Qt.RightButton
                    property real previousX: 0
                    property real previousY: 0
                    onPressed: mouse => {
                        previousX = mouse.x;
                        previousY = mouse.y;
                    }
                    onPositionChanged: mouse => {
                        if (!pressed)
                            return;
                        if ((pressedButtons & (Qt.RightButton | Qt.MiddleButton)) || (mouse.modifiers & Qt.ShiftModifier))
                            viewer.pan(mouse.x - previousX, mouse.y - previousY, height);
                        else
                            viewer.orbit(mouse.x - previousX, mouse.y - previousY);
                        previousX = mouse.x;
                        previousY = mouse.y;
                    }
                    onWheel: wheel => {
                        viewer.zoom(wheel.angleDelta.y);
                        wheel.accepted = true;
                    }
                    onDoubleClicked: viewer.fit()
                }
                StudioAxes {
                    visible: panel.hasModel && gridToggle.checked
                    anchors.left: parent.left
                    anchors.bottom: parent.bottom
                    anchors.margins: 12
                    cameraRight: viewport.camera?.right || Qt.vector3d(1, 0, 0)
                    cameraUp: viewport.camera?.up || Qt.vector3d(0, 1, 0)
                }

                ColumnLayout {
                    anchors.centerIn: parent
                    width: Math.max(0, Math.min(parent.width - 24, 360))
                    spacing: 8
                    visible: !panel.hasModel || viewer.loading || lodView.loading
                    BusyIndicator {
                        Layout.alignment: Qt.AlignHCenter
                        running: viewer.loading || lodView.loading || controller.artifactPending
                        visible: running
                    }
                    Label {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.Wrap
                        text: controller.artifactPending ? qsTr("Fetching result metadata…") : lodView.loading ? qsTr("Checking LOD files and preparing the viewer…") : viewer.loading ? qsTr("Checking and loading the selected result…") : qsTr("No model selected")
                        font.pointSize: Studio.sectionPt
                        font.weight: Font.DemiBold
                    }
                    Label {
                        visible: !viewer.loading && !lodView.loading && !controller.artifactPending
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.Wrap
                        color: Studio.secondary
                        text: panel.emptyModelHint
                    }
                }
            }
            Item {
                Flickable {
                    id: photoSurface
                    anchors.fill: parent
                    anchors.margins: 8
                    clip: true
                    interactive: panel.actualPhotoSize
                    boundsBehavior: Flickable.StopAtBounds
                    contentWidth: Math.max(width, preview.width)
                    contentHeight: Math.max(height, preview.height)
                    ScrollBar.vertical: ScrollBar {}
                    ScrollBar.horizontal: ScrollBar {}
                    Image {
                        id: preview
                        x: (photoSurface.contentWidth - width) / 2
                        y: (photoSurface.contentHeight - height) / 2
                        width: panel.actualPhotoSize ? panel.photo.width / Screen.devicePixelRatio : photoSurface.width
                        height: panel.actualPhotoSize ? panel.photo.height / Screen.devicePixelRatio : photoSurface.height
                        asynchronous: true
                        autoTransform: true
                        fillMode: Image.PreserveAspectFit
                        sourceSize.width: panel.actualPhotoSize ? 0 : 2048
                        sourceSize.height: panel.actualPhotoSize ? 0 : 2048
                        source: panel.mode === 1 ? controller.photoUrl(panel.photo.display_path || "") : ""
                    }
                }
                BusyIndicator {
                    anchors.centerIn: parent
                    running: preview.status === Image.Loading
                    visible: running
                }
                Label {
                    anchors.centerIn: parent
                    visible: preview.status === Image.Error
                    color: Studio.error
                    text: qsTr("Photo could not be displayed.")
                }
            }
            ColumnLayout {
                spacing: 6
                RowLayout {
                    Layout.fillWidth: true
                    Layout.margins: 8
                    StudioCombo {
                        id: atlasSlot
                        objectName: "studioAtlasSlot"
                        visible: count > 1
                        Layout.maximumWidth: 200
                        model: panel.mode === 2 ? panel.displayViewer.parts : []
                        textRole: "name"
                        Accessible.name: qsTr("Material slot")
                    }
                    CheckBox {
                        id: atlasColor
                        objectName: "studioAtlasColor"
                        text: qsTr("Color texture")
                        checked: true
                        onToggled: if (!checked) atlasWire.checked = true
                    }
                    CheckBox {
                        id: atlasWire
                        objectName: "studioAtlasWire"
                        text: qsTr("UV edges")
                        checked: true
                        onToggled: if (!checked) atlasColor.checked = true
                    }
                    Item { Layout.fillWidth: true }
                    Label {
                        visible: !!atlasView.part.textureData
                        text: atlasView.atlasSize.width + " × " + atlasView.atlasSize.height
                        color: Studio.secondary
                    }
                }
                Item {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.margins: 8
                    AtlasInspector {
                        id: atlasView
                        objectName: "studioAtlasInspector"
                        anchors.fill: parent
                        part: panel.mode === 2 ? (panel.displayViewer.parts[Math.max(0, atlasSlot.currentIndex)] || {}) : ({})
                        color: atlasColor.checked
                        wire: atlasWire.checked
                    }
                    BusyIndicator {
                        anchors.centerIn: parent
                        running: panel.mode === 2 && panel.hasModel && !atlasView.ready
                        visible: running
                    }
                }
            }
        }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 1
            color: Studio.divider
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 12
            Layout.rightMargin: 12
            Layout.preferredHeight: 36
            Label {
                Layout.fillWidth: true
                elide: Text.ElideRight
                textFormat: Text.PlainText
                font.pointSize: Studio.secondaryPt
                text: panel.mode === 1 ? [panel.photoAssignment?.role, panel.photo.name].filter(Boolean).join(" · ") : panel.resultInfo.title ? (panel.previous ? qsTr("Viewing previous result") : qsTr("Current result")) + " · " + panel.resultInfo.title : lodView.hasSet ? (lodView.statistics || qsTr("Portable LOD set")) : ""
                ToolTip.visible: footerHover.hovered && !!text
                ToolTip.text: panel.mode === 1 ? (panel.photo.display_path || text) : [text, lodView.statistics || viewer.statistics].filter(Boolean).join("\n")
                HoverHandler {
                    id: footerHover
                }
            }
            Label {
                visible: panel.mode === 1 && !!panel.photoAssignment?.role
                text: panel.photoAssignment?.issue ? qsTr("Check assignment") : qsTr("Assigned")
                color: panel.photoAssignment?.issue ? Studio.warning : Studio.secondary
                font.pointSize: Studio.secondaryPt
            }
        }
    }
}
