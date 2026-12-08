#pragma once
#include <QJsonObject>
#include <QString>

// Inspect the complete pinned OpenMVS MVSI v7 stream, including exact EOF.
// Native/compressed MVS archives and other versions are deliberately unsupported.
QJsonObject inspectRoiScene(const QString &path);

// Require the canonical identity-rotation, zero-extent OBB produced by a fresh
// InterfaceCOLMAP import. An arbitrary degenerate OBB is not accepted as disabled.
void requireUnboundedScene(const QString &path);
