import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

Dialog {
    id: panel
    objectName: "photoMaskPanel"
    parent: Overlay.overlay
    width: Math.max(900, Math.min(1220, (parent ? parent.width : 1280)-32))
    height: Math.max(630, (parent ? parent.height : 860)-32)
    x: parent ? (parent.width-width)/2 : 0
    y: parent ? (parent.height-height)/2 : 0
    modal: true
    title: qsTr("Photo masks · EXIF-upright pixels")
    closePolicy: Popup.NoAutoClose
    property bool unsaved: maskCanvas.dirty || maskCanvas.polygonCount>0 || photoWorkspace.hasDrafts
    property bool transferring: maskCanvas.busy || photoWorkspace.busy
    property int photoIndex: -1
    property int pendingPhoto: -1
    property string pendingSetId: ""
    property string pendingSetSha: ""
    property bool switchAfterSave: false
    property var activePhoto: photoIndex>=0 && photoIndex<photoWorkspace.photos.length ? photoWorkspace.photos[photoIndex] : ({})
    function maskState(state) {
        return ({masked: qsTr("Masked"), unmasked: qsTr("Unmasked"), unresolved: qsTr("Unresolved")})[state || "unresolved"] || state;
    }
    function localUrl(path) { return path ? "file:///"+path.replace(/\\/g,"/") : "" }
    function selectPhoto(index) {
        if (maskCanvas.busy || !photoWorkspace.entriesReady) return
        if (maskCanvas.dirty || maskCanvas.polygonCount>0) { pendingPhoto=index; switchPhotoDialog.open(); return }
        photoIndex=index
        loadPhoto()
    }
    function loadPhoto() {
        if (!activePhoto.image_id) { maskCanvas.clear(true); return }
        const entry=photoWorkspace.entry(activePhoto.image_id)
        const masked=entry.state === "masked"
        maskCanvas.loadPhoto(activePhoto, masked ? entry.mask_path : "", masked ? entry.mask_sha256 : "", !masked)
    }
    function discardForProjectChange() { maskCanvas.clear(true); photoWorkspace.discardDrafts(); photoIndex=-1 }
    function setVersion(id,sha) {
        if (unsaved) { pendingSetId=id; pendingSetSha=sha; switchVersionDialog.open(); return }
        maskCanvas.clear(true); photoIndex=-1; photoWorkspace.selectSet(id,sha)
    }
    onOpened: { if (!photoWorkspace.photosReady) photoWorkspace.refreshPhotos(); photoWorkspace.refreshSets() }
    Connections {
        target: controller
        function onProjectChanged() { maskCanvas.clear(true); panel.photoIndex=-1; panel.close() }
    }
    Connections {
        target: photoWorkspace
        function onSelectedSetChanged() { if (!photoWorkspace.selectedSet.artifact_id) versionChoice.currentIndex=-1 }
    }
    FolderDialog { id: importDirectory; title: qsTr("Preview local PNG mask directory"); onAccepted: importPath.text=selectedFolder.toString() }
    FolderDialog { id: exportDirectory; title: qsTr("Choose parent folder for a new mask export"); onAccepted: exportPath.text=selectedFolder.toString()+"/Mask-export-"+Date.now() }

    Dialog {
        id: switchPhotoDialog; title: qsTr("Unsaved photo edits"); modal:true; anchors.centerIn:parent; closePolicy:Popup.NoAutoClose
        width: 500
        contentItem: Label { text:qsTr("Save this frame as a temporary draft before changing photographs?"); wrapMode:Text.Wrap }
        footer: RowLayout {
            Button { objectName:"maskSwitchSave"; text:qsTr("Save draft"); enabled:!maskCanvas.busy&&maskCanvas.polygonCount===0; onClicked:{ panel.switchAfterSave=true; if (!maskCanvas.saveDraft(controller.maskTransferRoot)) panel.switchAfterSave=false } }
            Button { objectName:"maskSwitchDiscard"; text:qsTr("Discard edits"); onClicked:{ maskCanvas.clear(true); switchPhotoDialog.close(); panel.selectPhoto(panel.pendingPhoto) } }
            Button { text:qsTr("Stay"); onClicked:{ panel.pendingPhoto=-1; switchPhotoDialog.close() } }
        }
    }
    Dialog {
        id:switchVersionDialog; title:qsTr("Unpublished mask draft"); modal:true; anchors.centerIn:parent; closePolicy:Popup.NoAutoClose
        width: 500
        contentItem: Label { text:qsTr("Discard the current draft mappings and select another published version? Temporary files and published versions remain unchanged."); wrapMode:Text.Wrap }
        footer: RowLayout {
            Button { text:qsTr("Discard draft"); onClicked:{ panel.discardForProjectChange(); switchVersionDialog.close(); photoWorkspace.selectSet(panel.pendingSetId,panel.pendingSetSha) } }
            Button { text:qsTr("Stay"); onClicked:switchVersionDialog.close() }
        }
    }
    Dialog {
        id:allUnmaskedDialog; title:qsTr("New explicitly unmasked draft"); modal:true; anchors.centerIn:parent
        width: 500
        contentItem: Label { wrapMode:Text.Wrap; text:qsTr("Start a new set in which every photograph is explicitly unmasked? This replaces current draft mappings. Original photos and published sets remain unchanged.") }
        footer: DialogButtonBox {
            Button { text: qsTr("OK"); DialogButtonBox.buttonRole: DialogButtonBox.AcceptRole }
            Button { text: qsTr("Cancel"); DialogButtonBox.buttonRole: DialogButtonBox.RejectRole }
        }
        onAccepted:{ maskCanvas.clear(true); panel.photoIndex=-1; photoWorkspace.startUnmaskedDraft() }
    }

    contentItem: ColumnLayout {
        spacing:8
        RowLayout {
            Label { text:qsTr("Photos: %1 · Unresolved: %2 · %3").arg(Studio.count(photoWorkspace.photos.length)).arg(Studio.count(photoWorkspace.unresolvedCount)).arg(photoWorkspace.hasDrafts ? qsTr("Unpublished draft") : qsTr("Published metadata")); Layout.fillWidth:true; wrapMode:Text.Wrap }
            Button { objectName:"maskRefreshPhotos"; text:qsTr("Refresh photos"); enabled:!panel.transferring; onClicked:photoWorkspace.refreshPhotos() }
            Button { objectName:"maskNewUnmasked"; text:qsTr("New unmasked set…"); enabled:photoWorkspace.photosReady&&!panel.transferring; onClicked:allUnmaskedDialog.open() }
            Button { objectName:"maskClose"; text:qsTr("Close editor"); onClicked:panel.close() }
        }
        Label { text:maskCanvas.error || photoWorkspace.error || photoWorkspace.status; visible:text.length>0; Layout.fillWidth:true; wrapMode:Text.Wrap; color:(maskCanvas.error||photoWorkspace.error)?"#8a3025":Studio.secondary; font.pixelSize:12 }
        TabBar {
            id:tabs; objectName:"maskEditorTabs"; Layout.fillWidth:true
            TabButton { text:qsTr("Paint photograph") }
            TabButton { text:qsTr("Import and versions") }
        }
        StackLayout {
            currentIndex:tabs.currentIndex; Layout.fillWidth:true; Layout.fillHeight:true
            RowLayout {
                spacing:8
                ScrollView {
                    Layout.preferredWidth:230; Layout.fillHeight:true; clip:true
                    ListView {
                        id:photoList; objectName:"maskPhotoList"; model:photoWorkspace.photos; spacing:3; clip:true; cacheBuffer:150
                        delegate:ItemDelegate {
                            required property var modelData
                            required property int index
                            width:ListView.view.width; height:98; highlighted:index===panel.photoIndex
                            onClicked:panel.selectPhoto(index)
                            contentItem:RowLayout {
                                Image { Layout.preferredWidth:68; Layout.preferredHeight:68; source:panel.localUrl(modelData.thumbnail_path||modelData.display_path||""); sourceSize.width:96; sourceSize.height:96; fillMode:Image.PreserveAspectFit; asynchronous:true; cache:false; autoTransform:!modelData.thumbnail_path }
                                ColumnLayout {
                                    Layout.fillWidth:true; spacing:2
                                    Label { text:modelData.name || modelData.image_id.slice(0,12); elide:Text.ElideMiddle; Layout.fillWidth:true; font.pixelSize:12 }
                                    Label { text:modelData.width+" × "+modelData.height; font.pixelSize:11 }
                                    Label { text:modelData.image_id.slice(0,16); font.family:"Consolas"; font.pixelSize:10; Layout.fillWidth:true; elide:Text.ElideRight }
                                    Label {
                                        text:{ const stamp=photoWorkspace.hasDrafts; const selected=photoWorkspace.selectedSet; return panel.maskState(photoWorkspace.entry(modelData.image_id).state) }
                                        color:Studio.secondary; font.pixelSize:11
                                    }
                                }
                            }
                        }
                    }
                }
                ColumnLayout {
                    Layout.fillWidth:true; Layout.fillHeight:true
                    RowLayout {
                        StudioCombo { id:tool; objectName:"maskTool"; model:["brush","polygon","pan"]; optionLabel: index => [qsTr("Brush"), qsTr("Polygon"), qsTr("Pan")][index] || ""; onActivated:maskCanvas.tool=currentText }
                        StudioCombo { id:mode; objectName:"maskMode"; model:["exclude","restore"]; optionLabel: index => index === 0 ? qsTr("Exclude") : qsTr("Restore"); onActivated:maskCanvas.mode=currentText }
                        Label { text:qsTr("Radius (image px)"); font.pixelSize:11 }
                        SpinBox { objectName:"maskRadius"; from:1; to:8192; value:20; editable:true; onValueModified:maskCanvas.radiusPx=value }
                        Button { objectName:"maskFit"; text:qsTr("Fit"); onClicked:maskCanvas.fit() }
                        CheckBox { objectName:"maskOverlay"; text:qsTr("Overlay"); checked:true; onToggled:maskCanvas.overlayVisible=checked }
                    }
                    MaskCanvas {
                        id:maskCanvas; objectName:"photoMaskCanvas"; Layout.fillWidth:true; Layout.fillHeight:true; Layout.minimumHeight:220
                        onDraftSaved: descriptor => {
                            photoWorkspace.rememberDraft(descriptor)
                            if (panel.switchAfterSave) { panel.switchAfterSave=false; switchPhotoDialog.close(); panel.selectPhoto(panel.pendingPhoto) }
                        }
                        BusyIndicator { anchors.centerIn:parent; running:maskCanvas.busy; visible:running }
                        Label { anchors.centerIn:parent; visible:!maskCanvas.imageId&&!maskCanvas.busy; text:qsTr("Select a photograph"); color:"white" }
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        font.pixelSize: 11
                        text: [panel.activePhoto.image_id,
                               qsTr("Oriented by EXIF · 255 keep / 0 ignore · Zoom: %1").arg(maskCanvas.zoomFactor.toFixed(2)),
                               maskCanvas.dirty ? qsTr("Unsaved photo edits") : qsTr("Changes saved")].filter(Boolean).join("\n")
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 6
                        Button { objectName:"maskUndo"; text:qsTr("Undo"); enabled:maskCanvas.canUndo; onClicked:maskCanvas.undo() }
                        Button { objectName:"maskRedo"; text:qsTr("Redo"); enabled:maskCanvas.canRedo; onClicked:maskCanvas.redo() }
                        Button { objectName:"maskFillPolygon"; text:qsTr("Fill polygon"); enabled:maskCanvas.polygonCount>=3&&!maskCanvas.busy; onClicked:maskCanvas.fillPolygon() }
                        Button { objectName:"maskCancelPolygon"; text:qsTr("Cancel polygon"); enabled:maskCanvas.polygonCount>0; onClicked:maskCanvas.cancelPolygon() }
                        Button { objectName:"maskReset"; text:qsTr("Reset to keep"); enabled:!!maskCanvas.imageId&&!maskCanvas.busy; onClicked:maskCanvas.resetMask() }
                        Button { objectName:"maskInvert"; text:qsTr("Invert"); enabled:!!maskCanvas.imageId&&!maskCanvas.busy; onClicked:maskCanvas.invertMask() }
                    }
                    RowLayout {
                        Button { objectName:"maskSaveDraft"; text:qsTr("Save frame draft"); highlighted:true; enabled:!!maskCanvas.imageId&&!maskCanvas.busy&&maskCanvas.polygonCount===0; onClicked:maskCanvas.saveDraft(controller.maskTransferRoot) }
                        Button { objectName:"maskMarkUnmasked"; text:qsTr("Explicitly use frame without mask"); enabled:!!maskCanvas.imageId&&!maskCanvas.busy; onClicked:{ const id=panel.activePhoto.image_id; maskCanvas.clear(true); photoWorkspace.markUnmasked(id); panel.loadPhoto() } }
                        Label { text:qsTr("Wheel: zoom · middle/right drag: pan"); font.pixelSize:11; Layout.fillWidth:true; wrapMode:Text.Wrap }
                    }
                }
            }
            ColumnLayout {
                RowLayout {
                    TextField { id:importPath; objectName:"maskImportPath"; placeholderText:qsTr("Local directory containing PNG masks"); Layout.fillWidth:true; selectByMouse:true }
                    Button { text:qsTr("Browse…"); onClicked:importDirectory.open() }
                    Button { objectName:"maskPreviewImport"; text:qsTr("Preview mapping"); enabled:importPath.text.length>0&&!panel.transferring; onClicked:photoWorkspace.previewImport(importPath.text) }
                }
                Label { text:qsTr("Strict binary import only. Stable image IDs or full photo filenames including extension are matched by the worker. Missing, ambiguous, gray/color/alpha and wrong-size masks are never silently converted."); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:12 }
                ScrollView {
                    Layout.fillWidth:true; Layout.fillHeight:true; clip:true
                    ListView {
                        objectName:"maskImportMapping"; model:photoWorkspace.importPreview; clip:true; spacing:3
                        delegate:ItemDelegate {
                            required property var modelData
                            width:ListView.view.width; height:76
                            contentItem:ColumnLayout {
                                Label { text:modelData.image_id+" · "+modelData.mapping_status; font.pixelSize:11; Layout.fillWidth:true; elide:Text.ElideMiddle }
                                Label { text:modelData.mask_path || modelData.error || qsTr("No mask mapping; select this photo and explicitly mark unmasked if intended."); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11; color:modelData.mapping_status==="matched"?"#385747":"#8a3025" }
                            }
                        }
                    }
                }
                Button { objectName:"maskApplyImport"; text:qsTr("Add matched preview masks to draft"); enabled:photoWorkspace.importReady&&!panel.transferring&&!maskCanvas.dirty; onClicked:{ photoWorkspace.applyImportPreview(); maskCanvas.clear(true); panel.photoIndex=-1 } }
                RowLayout {
                    ComboBox { id:versionChoice; objectName:"maskVersion"; Layout.fillWidth:true; model:photoWorkspace.maskSets; textRole:"name"; currentIndex:-1; displayText:currentIndex>=0?currentText:qsTr("Select an immutable published version"); onActivated:panel.setVersion(model[currentIndex].artifact_id,model[currentIndex].manifest_sha256) }
                    Button { objectName:"maskRefreshVersions"; text:qsTr("Refresh versions"); enabled:!panel.transferring; onClicked:photoWorkspace.refreshSets() }
                }
                Label { text:photoWorkspace.selectedSet.artifact_id ? qsTr("Selected %1 · revision %2\nSHA256 %3").arg(photoWorkspace.selectedSet.artifact_id).arg(photoWorkspace.selectedSet.revision || "?").arg(photoWorkspace.selectedSet.manifest_sha256) : qsTr("No published version selected"); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11 }
                RowLayout {
                    TextField { id:exportPath; objectName:"maskExportPath"; Layout.fillWidth:true; placeholderText:qsTr("New export directory"); selectByMouse:true }
                    Button { text:qsTr("Browse…"); onClicked:exportDirectory.open() }
                    Button { objectName:"maskExport"; text:qsTr("Export version"); enabled:!!photoWorkspace.selectedSet.artifact_id&&exportPath.text.length>0&&!panel.transferring; onClicked:photoWorkspace.exportSet(exportPath.text) }
                }
            }
        }
        RowLayout {
            TextField { id:setName; objectName:"maskSetName"; Layout.fillWidth:true; placeholderText:qsTr("Name for a new immutable mask version"); text:"Photo masks"; selectByMouse:true }
            Button { objectName:"maskPublish"; text:qsTr("Publish new version"); highlighted:true; enabled:controller.connected&&photoWorkspace.photosReady&&photoWorkspace.unresolvedCount===0&&!panel.transferring&&!maskCanvas.dirty&&maskCanvas.polygonCount===0; onClicked:photoWorkspace.publish(setName.text) }
            Button { objectName:"maskDiscardDraft"; text:qsTr("Discard draft mappings"); enabled:!panel.transferring&&photoWorkspace.hasDrafts; onClicked:{ maskCanvas.clear(true); panel.photoIndex=-1; photoWorkspace.discardDrafts() } }
        }
        Label { text:qsTr("Draft edits do not launch reconstruction. Publishing copies verified masks through the worker. A queued reconstruction pins its selected version; later edits cannot change it."); Layout.fillWidth:true; wrapMode:Text.Wrap; font.pixelSize:11; color:Studio.secondary }
    }
}
