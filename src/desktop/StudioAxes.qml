import QtQuick

Canvas {
    id: guide
    required property vector3d cameraRight
    required property vector3d cameraUp
    width: 58
    height: 58
    onCameraRightChanged: requestPaint()
    onCameraUpChanged: requestPaint()
    Accessible.name: qsTr("Model coordinate axes")

    onPaint: {
        const ctx = getContext("2d");
        ctx.reset();
        const center = 29;
        const labels = ["X", "Y", "Z"];
        const colors = ["#ef7775", "#8bc685", "#79abff"];
        const right = [cameraRight.x, cameraRight.y, cameraRight.z];
        const up = [cameraUp.x, cameraUp.y, cameraUp.z];
        ctx.font = "10px Arial";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        for (let axis = 0; axis < 3; ++axis) {
            if (Math.hypot(right[axis], up[axis]) < 0.15)
                continue;
            const x = center + 17 * right[axis];
            const y = center - 17 * up[axis];
            ctx.strokeStyle = colors[axis];
            ctx.beginPath();
            ctx.moveTo(center, center);
            ctx.lineTo(x, y);
            ctx.stroke();
            ctx.fillStyle = colors[axis];
            ctx.fillText(labels[axis], center + 23 * right[axis], center - 23 * up[axis]);
        }
    }
}
