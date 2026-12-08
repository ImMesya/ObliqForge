#pragma once
#include <QImage>
namespace obliq::photo_masks {
QImage uprightMaskToRaw(const QImage &upright,int qtOrientation,const QSize &rawSize);
}
