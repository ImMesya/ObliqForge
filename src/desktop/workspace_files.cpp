#include "workspace_files.h"
#include "../qualification/run.h"

namespace {
QString configuredFolder(const QStringList &roots,const QString &leaf) {
    for(const auto &root:roots)
        if(QFileInfo(root).fileName().compare(leaf,Qt::CaseInsensitive)==0) return root;
    return roots.size()==1 ? roots.first() : QString();
}
QStringList existingRoots(const QJsonArray &entries) {
    QStringList roots;
    for(const auto &entry:entries) {
        const QFileInfo folder(entry.toString());
        if(folder.isDir()) roots.append(folder.canonicalFilePath());
    }
    roots.removeDuplicates();
    return roots;
}
bool photograph(const QFileInfo &file) {
    return QStringList{"jpg","jpeg","png"}.contains(file.suffix().toLower());
}
bool inReadRoot(const QString &path,const QStringList &roots) {
#ifdef Q_OS_WIN
    constexpr auto pathCase = Qt::CaseInsensitive;
#else
    constexpr auto pathCase = Qt::CaseSensitive;
#endif
    for(const auto &root:roots)
        if(path.compare(root,pathCase)==0 || path.startsWith(root+"/",pathCase))return true;
    return false;
}
}

WorkspaceFolders workspaceFolders(const QString &configFile,const QString &runtime) {
    const auto config=readJson(configFile);
    check(QFileInfo(config["runtime_dir"].toString())==QFileInfo(runtime),"Workspace settings belong to another runtime");
    WorkspaceFolders folders;
    const auto runtimeName=QFileInfo(runtime).fileName();
    const auto suffix=runtimeName.startsWith("runtime-") ? runtimeName.mid(8) : runtimeName;
    folders.readable=existingRoots(config["read_roots"].toArray());
    folders.projects=configuredFolder(existingRoots(config["write_roots"].toArray()),"projects-"+suffix);
    folders.inbox=configuredFolder(folders.readable,"fixtures-"+suffix);
    folders.reserve=config["minimum_free_bytes"].toInteger();
    return folders;
}
QString newProjectPath(const QString &root,const QString &name) {
    check(!root.isEmpty(),"No project storage folder is configured for this workspace");
    static const QRegularExpression invalid(R"([<>:"/\\|?*\x00-\x1f])");
    static const QRegularExpression reserved(R"(^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$))",QRegularExpression::CaseInsensitiveOption);
    check(!name.isEmpty() && name.size()<=100 && !name.endsWith('.') && !name.contains(invalid) && !reserved.match(name).hasMatch(),
          "Enter a project name without path separators or reserved Windows characters");
    const auto path=QDir(root).filePath(name);
    check(!QFileInfo::exists(path),"That project name is already in use. Open the existing project or choose another name.");
    return path;
}
QStringList preparePhotoSelection(const QStringList &paths,const WorkspaceFolders &folders) {
    check(!paths.isEmpty(),"Choose a photo folder or select JPG or PNG files");
    bool approved=true;
    qint64 requestSize=0;
    for(const auto &path:paths) {
        const auto full=QFileInfo(path).canonicalFilePath();
        check(!full.isEmpty(),"Cannot find the selection: "+path);
        approved=approved && inReadRoot(full,folders.readable);
        requestSize+=path.toUtf8().size()+8;
    }
    if(approved && requestSize<48000) return paths;
    check(!folders.inbox.isEmpty(),"Photo intake is unavailable. Choose a configured photo folder in Advanced tools.");
    QTemporaryDir batch(QDir(folders.inbox).filePath("desktop-import-XXXXXX"));
    check(batch.isValid(),"Cannot create a local photo intake folder");
    const auto images=batch.filePath("images");
    QStringList sources;
    int count=0;
    QStorageInfo storage(batch.path());
    auto copy=[&](const QFileInfo &source,const QString &relative) {
        check(source.isFile() && !source.isSymLink() && photograph(source),"Select regular JPG or PNG files");
        check(++count<=10000 && source.size()<=512LL*1024*1024,"Import supports up to 10,000 photos of at most 512 MiB each");
        storage.refresh();
        check(storage.isReady() && storage.bytesAvailable()-source.size()>=folders.reserve,"Insufficient free disk space for photo intake");
        const auto target=QDir(images).filePath(relative);
        check(QDir().mkpath(QFileInfo(target).absolutePath()) && QFile::copy(source.absoluteFilePath(),target),
              "Could not copy "+source.fileName()+" into the workspace");
    };
    for(const auto &path:paths) {
        const QFileInfo input(path);
        if(input.isDir()) {
            const auto parent=input.canonicalFilePath();
            const auto relative=QDir(parent).relativeFilePath(batch.path());
            check(QDir::isAbsolutePath(relative) || relative.startsWith("../"),
                  "Choose the folder containing the photos, below the workspace storage directory");
        }
        check(!input.isSymLink() && !input.isJunction(),"Choose the original photo file or folder");
        const QString prefix=paths.size()==1 ? QString() : QString::number(sources.size())+"/";
        sources<<input.absoluteFilePath();
        if(input.isDir()) {
            const QDir dir(input.absoluteFilePath());
            QDirIterator it(dir.absolutePath(),QDir::Files|QDir::NoSymLinks,QDirIterator::Subdirectories);
            while(it.hasNext()) {
                const auto file=it.nextFileInfo();
                if(photograph(file)) copy(file,prefix+dir.relativeFilePath(file.absoluteFilePath()));
            }
        } else copy(input,prefix+input.fileName());
    }
    check(count>0,"This folder has no JPG or PNG photos. Choose a folder containing your camera images.");
    writeJson(batch.filePath("selection.json"),{{"sources",QJsonArray::fromStringList(sources)},{"files",count}});
    batch.setAutoRemove(false); // The worker needs this source for queued jobs and retries.
    return {images};
}

QString prepareMeshSelection(const QString &path,const WorkspaceFolders &folders) {
    const QFileInfo source(path);
    check(source.isFile() && !source.isSymLink() && QStringList{"fbx","glb"}.contains(source.suffix().toLower()),
          "Choose a static FBX or GLB file");
    check(source.size()>0 && source.size()<=512LL*1024*1024,"Model file must be between 1 byte and 512 MiB");
    const auto canonical=source.canonicalFilePath();
    if(inReadRoot(canonical,folders.readable))return canonical;
    check(!folders.inbox.isEmpty(),"The worker has no configured intake directory for model files");
    QTemporaryDir batch(QDir(folders.inbox).filePath("desktop-mesh-XXXXXX"));
    check(batch.isValid(),"Cannot create a local model intake folder");
    const QStorageInfo disk(batch.path());
    check(disk.isReady() && disk.bytesAvailable()-source.size()>=folders.reserve,"Insufficient free disk space for model intake");
    const auto target=batch.filePath(source.fileName());
    check(QFile::copy(canonical,target),"Could not copy the selected model to the workspace");
    batch.setAutoRemove(false);
    return target;
}
