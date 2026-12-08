#include "photo_orientation.h"
#include "mask_image.h"
#include <stdexcept>
namespace obliq::photo_masks {
QImage uprightMaskToRaw(const QImage &upright,int orientation,const QSize &rawSize) {
    QString error;
    if(orientation<0||orientation>7||!rawSize.isValid()||
        upright.size()!=((orientation&4)?QSize(rawSize.height(),rawSize.width()):rawSize)||
        !validateBinaryMask(upright,&error))throw std::runtime_error("MASK_ORIENTATION_BINDING_INVALID");
    QImage raw(rawSize,QImage::Format_Grayscale8);
    if(raw.isNull())throw std::runtime_error("MASK_ORIENTATION_ALLOCATION_FAILED");
    // Inverse of Qt 6.8.5 qt_imageTransform: mirror/flip, then clockwise90.
    // Rotate270 has the same coordinate map as both flips followed by90.
    for(int y=0;y<raw.height();++y)for(int x=0;x<raw.width();++x) {
        int u=(orientation&1)?raw.width()-1-x:x,v=(orientation&2)?raw.height()-1-y:y;
        if(orientation&4){const int old=u;u=raw.height()-1-v;v=old;}
        raw.scanLine(y)[x]=upright.constScanLine(v)[u];
    }
    return raw;
}
}
