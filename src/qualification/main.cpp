#include "pipeline.h"

int main(int argc, char **argv) try {
    QCoreApplication app(argc,argv);
    const auto args = app.arguments();
    check(args.size() == 6,"Usage: obliqforge-reconstruct prepare|dense PROFILE INPUT NEW_WORK_DIR buddha|custom|cpu|cuda");
    const auto task = args[1];
    check(task == "prepare" || task == "dense","Unknown task");
    const auto input = QFileInfo(args[3]).canonicalFilePath();
    check(!input.isEmpty() && QFileInfo(input).isDir(),"Input directory must exist");
    const QFileInfo target(args[4]);
    const auto parent = target.dir().canonicalPath();
    check(!parent.isEmpty() && !target.exists(),"Expected a new work directory under an existing parent");
    const auto rel = QDir(input).relativeFilePath(parent);
    check(rel == ".." || rel.startsWith("../") || QDir::isAbsolutePath(rel),"Output must be outside input");
    const auto dir = QDir(parent).filePath(target.fileName());
    check(QDir(parent).mkdir(target.fileName()),"Cannot create new directory");
    Run run(dir,args[2],task);
    try {
        if (task == "prepare") {
            check(args[5] == "buddha" || args[5] == "custom","Unknown fixture");
            prepare(run,QDir(input),args[5] == "buddha");
        } else {
            reconstruct(run,QDir(input),args[5]);
        }
        run.finish("completed");
        qInfo().noquote() << run.dir.filePath("report.json");
        return 0;
    } catch (const std::exception &e) {
        run.finish("failed",QString::fromUtf8(e.what()));
        throw;
    }
} catch (const std::exception &e) {
    qCritical().noquote() << e.what();
    return 1;
}
