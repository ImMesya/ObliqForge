#pragma once
#include <QImage>
#include <QJsonObject>

namespace obliq::photo_masks {
inline constexpr qint64 MaximumMaskPixels = 64 * 1024 * 1024;
inline constexpr int MaximumEditPoints = 4096;

// EXIF-upright pixel edges define the frame. Pixel (x,y) is sampled at
// (x+.5,y+.5); 255 means keep and 0 means ignore. No antialiasing or morphology.
QJsonObject maskCoordinateMetadata();
bool validateBinaryMask(const QImage &mask, QString *error = nullptr);
// Atomic with respect to invalid input: validation finishes before writes.
// Brush points describe round capsules; polygon uses the even-odd fill rule.
bool applyMaskEdit(QImage &mask, const QJsonObject &edit, QString *error = nullptr);
}
