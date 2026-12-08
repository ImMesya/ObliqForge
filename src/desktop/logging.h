#pragma once
#include <QtCore>
#include <cstdio>

inline void useDesktopUtf8Diagnostics(){
    qInstallMessageHandler([](QtMsgType type,const QMessageLogContext &context,const QString &message){
        const auto bytes=qFormatLogMessage(type,context,message).toUtf8();
        std::fwrite(bytes.constData(),1,size_t(bytes.size()),stderr);
        std::fputc('\n',stderr);std::fflush(stderr);
    });
}
