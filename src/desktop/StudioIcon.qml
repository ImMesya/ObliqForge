import QtQuick
import QtQuick.Shapes

Item {
    id: glyph
    required property string name
    property color ink: Studio.text
    implicitWidth: Studio.icon
    implicitHeight: Studio.icon
    readonly property var paths: ({
            folder: "M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z M3 10h18",
            "image-add": "M12 19H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v6 M3 15l5-5 4 4 3-3 2 2 M19 14v8 M15 18h8",
            check: "M5 12l4 4L19 6",
            down: "M6 9l6 6 6-6",
            right: "M9 6l6 6-6 6",
            left: "M15 6l-6 6 6 6",
            close: "M6 6l12 12 M18 6L6 18",
            settings: "M10 3h4l.5 3 2 .9 2.5-1.5 2 3.5-2.1 1.9v2.4l2.1 1.9-2 3.5-2.5-1.5-2 .9-.5 3h-4l-.5-3-2-.9L5 18.6l-2-3.5 2.1-1.9v-2.4L3 8.9l2-3.5 2.5 1.5 2-.9Z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
            layers: "M12 3l9 5-9 5-9-5Z M3 12l9 5 9-5 M3 16l9 5 9-5",
            fit: "M3 9V3h6 M15 3h6v6 M21 15v6h-6 M9 21H3v-6",
            export: "M12 15V3 M7 8l5-5 5 5 M4 12v7a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-7",
            cube: "M12 3l9 5v8l-9 5-9-5V8Z M3 8l9 5 9-5 M12 13v8",
            retry: "M20 10a8 8 0 0 0-14-4L3 9 M3 4v5h5 M4 14a8 8 0 0 0 14 4l3-3 M21 20v-5h-5",
            brush: "M14 7l5-5 3 3-8 8 M13 6l5 5-6 5-5-5Z M7 11l-4 4-1 5 5-1 5-3",
            triangle: "M12 3l10 18H2Z",
            quads: "M3 3h18v18H3Z M3 12h18 M12 3v18",
            uv: "M3 3h18v18H3Z M3 15l7-3 11-8 M8 3l2 9 7 9 M16 8l5 5",
            search: "M16 10a6 6 0 1 1-12 0 6 6 0 1 1 12 0 M14 14l6 6",
            more: "M5 11h2v2H5Z M11 11h2v2h-2Z M17 11h2v2h-2Z"
        })
    Shape {
        width: 24
        height: 24
        scale: Math.min(glyph.width, glyph.height) / 24
        transformOrigin: Item.TopLeft
        ShapePath {
            strokeWidth: 1.65
            strokeColor: glyph.ink
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            joinStyle: ShapePath.RoundJoin
            PathSvg {
                path: glyph.paths[glyph.name] || ""
            }
        }
    }
}
