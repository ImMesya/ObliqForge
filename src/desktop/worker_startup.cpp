#define NOMINMAX
#include "worker_startup.h"
#include <QtCore>
#ifdef Q_OS_WIN
#include <windows.h>
#else
#include <poll.h>
#include <sys/syscall.h>
#include <unistd.h>
#endif

namespace {
bool workerOwnsRuntime(const QString &runtime) {
    QLockFile lock(runtime+"/worker.lock");
    qint64 pid=0;
    if (!lock.getLockInfo(&pid,nullptr,nullptr) || pid<=0 || pid>UINT_MAX) return false;
#ifdef Q_OS_WIN
    HANDLE process=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,DWORD(pid));
    if (!process) return false;
    wchar_t path[32768];
    DWORD size=DWORD(std::size(path));
    const bool running=WaitForSingleObject(process,0)==WAIT_TIMEOUT &&
        QueryFullProcessImageNameW(process,0,path,&size) &&
        QFileInfo(QString::fromWCharArray(path,size)).fileName().compare("obliqforge-worker.exe",Qt::CaseInsensitive)==0;
    CloseHandle(process);
    return running;
#else
    return QFileInfo(QFileInfo(QString("/proc/%1/exe").arg(pid)).symLinkTarget()).fileName() == "obliqforge-worker";
#endif
}
}

WorkerStartup::WorkerStartup(const QString &runtime)
    :runtime_(runtime),launchLock_(runtime+"/desktop-worker-start.lock") {
    launchLock_.setStaleLockTime(0);
}
WorkerStartup::~WorkerStartup() {
#ifdef Q_OS_WIN
    if(child_) CloseHandle(child_);
#else
    if(child_ >= 0) ::close(child_);
#endif
}
void WorkerStartup::connected() {
#ifdef Q_OS_WIN
    if(child_) { CloseHandle(child_); child_=nullptr; }
#else
    if(child_ >= 0) { ::close(child_); child_=-1; }
#endif
    if(launchLock_.isLocked()) launchLock_.unlock();
    launched_=false;
    status_.clear(); error_.clear(); log_.clear();
}
void WorkerStartup::retry() {
    if(!error_.isEmpty()) connected();
}
void WorkerStartup::fail(const QString &message) {
    status_.clear();
    error_=message;
    if(!log_.isEmpty()) {
        QFile file(log_);
        if(file.open(QIODevice::ReadOnly)) {
            file.seek(qMax<qint64>(0,file.size()-2048));
            const QString detail=QString::fromUtf8(file.readAll()).trimmed();
            if(!detail.isEmpty()) error_+="\n"+detail;
        }
        error_+="\nWorker log: "+QDir::toNativeSeparators(log_);
    }
    qWarning().noquote()<<error_;
    if(launchLock_.isLocked()) launchLock_.unlock();
}
void WorkerStartup::update() {
    if(!error_.isEmpty()) return;
    if(launched_) {
#ifdef Q_OS_WIN
        if(child_ && WaitForSingleObject(child_,0)==WAIT_TIMEOUT) return;
#else
        pollfd childStatus{child_, POLLIN, 0};
        if (child_ >= 0 && ::poll(&childStatus, 1, 0) == 0) return;
#endif
        // Two clients or an external launcher can race. The surviving owner
        // publishes discovery only after project recovery.
        if(workerOwnsRuntime(runtime_)) {
            connected(); status_="Waiting for the existing worker"; return;
        }
#ifdef Q_OS_WIN
        DWORD code=0;
        const bool hasCode=child_ && GetExitCodeProcess(child_,&code);
        fail(hasCode ? QString("Worker exited with code %1.").arg(code) : QString("Worker did not start."));
#else
        fail("Worker did not start.");
#endif
        return;
    }
    const QString config=runtime_+"/config.json";
    if(!QFileInfo(config).isFile()) { fail("Worker configuration is missing: "+QDir::toNativeSeparators(config)); return; }
    if(workerOwnsRuntime(runtime_)) { status_="Waiting for the existing worker"; return; }
    if(!launchLock_.tryLock(0)) {
        if(launchLock_.error()==QLockFile::LockFailedError) status_="Waiting for another window to start the worker";
        else fail("Cannot create the startup lock in "+QDir::toNativeSeparators(runtime_));
        return;
    }
    if(workerOwnsRuntime(runtime_)) { launchLock_.unlock(); status_="Waiting for the existing worker"; return; }
    const auto bin=QCoreApplication::applicationDirPath();
    const auto logs=runtime_+"/launch-"+QUuid::createUuid().toString(QUuid::WithoutBraces);
    if(!QDir().mkpath(logs)) { fail("Cannot create worker log directory: "+logs); return; }
    log_=logs+"/stderr.log";
    QProcess process;
#ifdef Q_OS_WIN
    process.setProgram(bin+"/obliqforge-worker.exe");
#else
    process.setProgram(bin+"/obliqforge-worker");
#endif
    if (!QFileInfo(process.program()).isFile()) {
        fail("The local worker is missing. Extract the complete ObliqForge archive and keep the worker beside Studio. Expected: "+QDir::toNativeSeparators(process.program()));
        return;
    }
    process.setArguments({"--config",config});
    process.setWorkingDirectory(bin);
    process.setStandardOutputFile(logs+"/stdout.log");
    process.setStandardErrorFile(log_);
    auto environment=QProcessEnvironment::systemEnvironment();
    environment.insert("QT_FORCE_STDERR_LOGGING","1");
    process.setProcessEnvironment(environment);
#ifdef Q_OS_WIN
    process.setCreateProcessArgumentsModifier([](QProcess::CreateProcessArguments *args){args->flags|=CREATE_NO_WINDOW;});
#endif
    qint64 pid=0;
    if(!process.startDetached(&pid)) { fail("Cannot start "+process.program()+": "+process.errorString()); return; }
    launched_=true;
#ifdef Q_OS_WIN
    child_=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,DWORD(pid));
#else
    child_=int(::syscall(SYS_pidfd_open, pid, 0));
#endif
    status_="Starting worker and opening projects…";
}
