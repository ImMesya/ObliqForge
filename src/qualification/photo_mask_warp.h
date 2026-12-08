#pragma once

#include "run.h"
#include <QImage>

// Parameters and pixel centers follow the pinned COLMAP camera models.
// The source pixels match the original encoded RGB computational frame.
// An EXIF-upright editor mask must be inversely transformed before this call.
struct PhotoMaskCamera {
    quint32 id = 0;
    QString model;
    QSize size;
    QVector<double> parameters;
};

struct PhotoMaskWarpResult {
    QImage mask;
    QImage validity;
    QJsonObject report;
};

PhotoMaskWarpResult warpPhotoMask(const QImage &computationalBinaryMask,
                                  const PhotoMaskCamera &source,
                                  const PhotoMaskCamera &undistorted);

// Source names are the complete COLMAP image name plus ".png". All images,
// including explicitly unmasked images, require a validated binary input.
// Output names match DensifyPointCloud --mask-path: <image stem>.mask.png.
// The output directory must be empty. No source file is modified.
QJsonObject warpPhotoMaskWorkspace(const QDir &sourceSparse,
                                   const QDir &undistortedWorkspace,
                                   const QDir &computationalMasks,
                                   const QDir &outputMasks);

// Read-only audit of saved OpenMVS DR depth maps. Checks all present maps,
// including geometric-pass maps, against hash-bound warped masks. Throws a
// typed error for malformed data or any nonzero ignored depth/normal/confidence.
// The returned images array belongs in a detailed report, not default status.
QJsonObject verifyPhotoMaskedDepthMaps(const QDir &depthWorkspace,
                                      const QDir &warpedMasks);

// Verify that the actual serialized dense scene resolves to the currently
// hash-verified shared input, including after checkpoint relocation. Never
// rewrite stale absolute paths or fall back to another mask directory.
QJsonObject verifyPhotoMaskSceneBindings(const QString &scenePath,
                                        const QDir &undistortedWorkspace);
