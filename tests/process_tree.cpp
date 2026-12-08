#define NOMINMAX
#include "../src/runtime/native_process.h"
#include <windows.h>
#include <thread>

static void marker(const QString &path) {
    writeJson(path,{{"pid",QCoreApplication::applicationPid()},{"utc",nowUtc()}});
}
static void waitFile(const QString &path) {
    QElapsedTimer timer;timer.start();
    while(!QFileInfo::exists(path)) {
        check(timer.elapsed()<10000,"Test child did not start");
        QThread::msleep(20);
    }
}
int main(int argc,char **argv) {
    QCoreApplication app(argc,argv);
    const auto args=app.arguments();
    try {
        if(args.size()==3&&args[1]=="--leaf") {
            marker(args[2]+"/leaf.json");
            for(;;) QThread::msleep(100);
        }
        if(args.size()==3&&args[1]=="--branch") {
            marker(args[2]+"/branch.json");
            QProcess child;
            child.start(app.applicationFilePath(),{"--leaf",args[2]});
            check(child.waitForStarted(),"Cannot start grandchild");
            child.waitForFinished(-1);
            return child.exitCode();
        }
        if(args.size()==3&&args[1]=="--owner") {
            ProcessTree tree;
            const auto result=tree.execute(app.applicationFilePath(),{"--branch",args[2]},
                args[2],QProcessEnvironment::systemEnvironment(),args[2]+"/owner-child.log",60000);
            return result.exitCode;
        }
        check(args.size()==2,"Usage: process-tree-test NEW_PARENT_DIRECTORY");
        const auto root=QFileInfo(args[1]).absoluteFilePath();
        check(!QFileInfo::exists(root)&&QDir().mkpath(root),"Test directory must be new");
        const auto foreignDir=root+"/unrelated";QDir().mkpath(foreignDir);
        QProcess unrelated;
        unrelated.start(app.applicationFilePath(),{"--leaf",foreignDir});
        check(unrelated.waitForStarted(),"Cannot start unrelated process");
        waitFile(foreignDir+"/leaf.json");
        QJsonArray cases;
        for(const QString mode:{"cancel","timeout","worker-crash"}) {
            const auto work=root+"/"+mode;QDir().mkpath(work);
            if(mode=="worker-crash") {
                QProcess owner;
                owner.start(app.applicationFilePath(),{"--owner",work});
                check(owner.waitForStarted(),"Cannot start tree owner");
                waitFile(work+"/leaf.json");
                auto branch=OpenProcess(SYNCHRONIZE,FALSE,DWORD(readJson(work+"/branch.json")["pid"].toInteger()));
                auto leaf=OpenProcess(SYNCHRONIZE,FALSE,DWORD(readJson(work+"/leaf.json")["pid"].toInteger()));
                check(branch&&leaf,"Cannot retain descendant handles");
                owner.kill();check(owner.waitForFinished(10000),"Owner still running");
                const auto stopped=WaitForSingleObject(branch,10000)==WAIT_OBJECT_0&&WaitForSingleObject(leaf,10000)==WAIT_OBJECT_0;
                CloseHandle(branch);CloseHandle(leaf);
                check(stopped,"Crash left a descendant alive");
                cases.append(QJsonObject{{"case",mode},{"passed",true},{"descendant_handles_signaled",true}});
            } else {
                ProcessTree tree;
                std::thread cancellation;
                if(mode=="cancel") cancellation=std::thread([&]{
                    waitFile(work+"/leaf.json");
                    tree.requestCancel();
                });
                const auto result=tree.execute(app.applicationFilePath(),{"--branch",work},work,
                    QProcessEnvironment::systemEnvironment(),work+"/child.log",mode=="timeout"?1500:15000);
                if(cancellation.joinable()) cancellation.join();
                check(tree.empty(),"Cancelled/timed out tree is not empty");
                check(mode=="cancel"?result.cancelled:result.timedOut,"Unexpected termination mode");
                cases.append(QJsonObject{{"case",mode},{"passed",true},{"tree_empty",true},{"identity",result.identity}});
            }
            check(unrelated.state()==QProcess::Running,"Unrelated process was terminated");
        }
        unrelated.kill();check(unrelated.waitForFinished(5000),"Cannot stop owned unrelated fixture");
        writeJson(root+"/report.json",{{"state","passed"},{"cases",cases},{"unrelated_process_preserved",true}});
        qInfo().noquote()<<root+"/report.json";
        return 0;
    } catch(const std::exception &e) {qCritical()<<e.what();return 1;}
}

