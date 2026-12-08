import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: summary
    required property var result
    property bool compact: false
    property bool showDetails: true
    signal detailsRequested
    signal compareRequested
    spacing: 4
    StudioFacts {
        Layout.fillWidth: true
        visible: !summary.compact
        facts: [
            {
                label: qsTr("Triangles"),
                value: summary.result.trianglesText
            },
            {
                label: qsTr("Texture"),
                value: summary.result.dimensions
            }
        ]
    }
    Label {
        Layout.fillWidth: true
        visible: summary.compact
        text: [summary.result.triangleSummary, summary.result.dimensions].filter(Boolean).join(" · ")
        elide: Text.ElideRight
    }
    RowLayout {
        Layout.fillWidth: true
        Label {
            Layout.fillWidth: true
            text: summary.result.quality ? Studio.quality(summary.result.quality) : qsTr("Quality not recorded")
            color: Studio.qualityColor(summary.result.quality)
            font.pointSize: Studio.secondaryPt
            wrapMode: Text.Wrap
        }
        StudioButton {
            visible: summary.showDetails
            text: qsTr("Details")
            flat: true
            linkStyle: true
            rightPadding: 0
            onClicked: summary.detailsRequested()
        }
    }
    Label {
        Layout.fillWidth: true
        visible: !!summary.result.silhouetteFits?.length
        text: visible ? qsTr("Lowest silhouette overlap: %1%").arg(Math.round(100*Math.min(...summary.result.silhouetteFits))) : ""
        color: Studio.secondary
        font.pointSize: Studio.secondaryPt
        wrapMode: Text.Wrap
    }
    StudioButton {
        visible: summary.showDetails && !!summary.result.comparisonRoles?.length
        text: qsTr("Compare with source photos")
        onClicked: summary.compareRequested()
    }
}
