#pragma once
#include <QFileInfo>
#include <QMap>
#include <QRegularExpression>
#include <QStringList>

struct ReferenceSelection {
    QMap<QString,int> indices;
    QString error;
    QMap<int,QString> issues;
    QMap<QString,QList<int>> superseded;
};

inline ReferenceSelection selectReferenceViews(const QStringList &names, bool describePartial = false) {
    static const QRegularExpression view("^(?:[0-9]+_)?(front|back|left|right|left_front|right_front|top|bottom|high_angle)(?:_v([1-9][0-9]{0,3}))?(_large)?$");
    static const QRegularExpression sheet("^(?:[0-9]+_)?sheet(?:_original)?$");
    ReferenceSelection selected;
    QMap<QString,QMap<int,int>> candidates;
    for(qsizetype i=0;i<names.size();++i) {
        auto stem=QFileInfo(names[i]).completeBaseName().trimmed().toLower();
        stem.replace('-', '_').replace(' ', '_');
        if(sheet.match(stem).hasMatch()) continue;
        const auto match=view.match(stem);
        if(!match.hasMatch()) {
            const auto error="Unrecognized reference view: "+names[i];
            if(!describePartial)return {{},error};
            if(selected.error.isEmpty())selected.error=error;
            selected.issues[i]=error;
            continue;
        }
        const auto role=match.captured(1);
        const int priority=match.captured(2).toInt()*2+!match.captured(3).isEmpty();
        auto &variants=candidates[role];
        if(variants.contains(priority)) {
            const auto error="Two images claim the same reference view: "+role;
            if(!describePartial)return {{},error};
            if(selected.error.isEmpty())selected.error=error;
            selected.issues[i]=error;
            selected.issues[variants[priority]]=error;
        }else variants[priority]=int(i);
    }
    for(auto it=candidates.cbegin();it!=candidates.cend();++it) {
        selected.indices[it.key()]=it.value().last();
        for(const auto index:it.value())
            if(index!=it.value().last())selected.superseded[it.key()].append(index);
    }
    if(selected.error.isEmpty()) {
        QStringList missing;
        for(const QString role:{"front","back","left_front","right_front"})
            if(!selected.indices.contains(role))missing.append(role);
        if(!missing.isEmpty())selected.error="Missing reference views: "+missing.join(", ")+".";
    }
    return selected;
}
