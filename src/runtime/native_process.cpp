#define NOMINMAX
#include "native_process.h"
#include <windows.h>
#include <sddl.h>
#include <aclapi.h>
#include <vector>
namespace {
struct Handle {
    HANDLE value = nullptr;
    ~Handle() { if (value && value != INVALID_HANDLE_VALUE) CloseHandle(value); }
};
QString errorText(const QString &operation) {
    return operation + " (Windows error " + QString::number(GetLastError()) + ")";
}
QString quote(const QString &argument) {
    QString result = "\"";
    int slashes = 0;
    for (QChar c : argument) {
        if (c == '\\') { ++slashes; continue; }
        if (c == '"') result += QString(slashes * 2 + 1, '\\') + c;
        else result += QString(slashes, '\\') + c;
        slashes = 0;
    }
    return result + QString(slashes * 2, '\\') + '"';
}
}
ProcessTree::ProcessTree() {
    handle = CreateJobObjectW(nullptr, nullptr);
    check(handle, errorText("CreateJobObject"));
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(handle, JobObjectExtendedLimitInformation, &limits, sizeof(limits))) {
        CloseHandle(handle); handle = nullptr;
        throw std::runtime_error(errorText("SetInformationJobObject").toStdString());
    }
}
ProcessTree::~ProcessTree() { if (handle) CloseHandle(handle); }
bool ProcessTree::cancelled() const { return cancelFlag.load(); }
void ProcessTree::requestCancel() {
    cancelFlag.store(true);
    if (handle) TerminateJobObject(handle, 1223);
}
bool ProcessTree::empty() const {
    JOBOBJECT_BASIC_ACCOUNTING_INFORMATION accounting{};
    check(QueryInformationJobObject(handle, JobObjectBasicAccountingInformation, &accounting,
        sizeof(accounting), nullptr), errorText("QueryInformationJobObject"));
    return accounting.ActiveProcesses == 0;
}
void ProcessTree::stopAndWait() {
    check(TerminateJobObject(handle, 1223), errorText("TerminateJobObject"));
    QElapsedTimer wait; wait.start();
    while (!empty()) {
        check(wait.elapsed() < 15000, "Process tree did not stop");
        QThread::msleep(20);
    }
}
QJsonArray ProcessTree::processes() const {
    std::vector<unsigned char> storage(sizeof(JOBOBJECT_BASIC_PROCESS_ID_LIST)+4096*sizeof(ULONG_PTR));
    auto list=reinterpret_cast<JOBOBJECT_BASIC_PROCESS_ID_LIST *>(storage.data());
    check(QueryInformationJobObject(handle,JobObjectBasicProcessIdList,list,DWORD(storage.size()),nullptr),
        errorText("Read owned process list"));
    QJsonArray result;
    for(DWORD i=0;i<list->NumberOfProcessIdsInList;++i) {
        Handle process{OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,DWORD(list->ProcessIdList[i]))};
        if(!process.value) continue;
        BOOL belongs=FALSE;
        if(!IsProcessInJob(process.value,handle,&belongs)||!belongs) continue;
        FILETIME created{},exit{},kernel{},user{};
        if(!GetProcessTimes(process.value,&created,&exit,&kernel,&user)) continue;
        wchar_t path[32768];DWORD length=32768;
        QString executable;
        if(QueryFullProcessImageNameW(process.value,0,path,&length)) executable=QString::fromWCharArray(path,int(length));
        result.append(QJsonObject{{"pid",qint64(list->ProcessIdList[i])},{"executable",executable},
            {"creation_filetime",QString::number((quint64(created.dwHighDateTime)<<32)|created.dwLowDateTime)},
            {"ownership","kernel_job_object"}});
    }
    return result;
}
ProcessResult ProcessTree::execute(const QString &exe, const QStringList &args, const QString &cwd,
    const QProcessEnvironment &environment, const QString &log, qint64 timeoutMs) {
    check(!cancelled(), "Job cancelled");
    SECURITY_ATTRIBUTES security{sizeof(SECURITY_ATTRIBUTES), nullptr, TRUE};
    Handle output{CreateFileW(reinterpret_cast<LPCWSTR>(log.utf16()), GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE, &security, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr)};
    check(output.value != INVALID_HANDLE_VALUE, errorText("Create process log"));
    Handle input{CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
        &security, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr)};
    check(input.value != INVALID_HANDLE_VALUE, errorText("Open process input"));
    SIZE_T attributeSize = 0;
    InitializeProcThreadAttributeList(nullptr, 2, 0, &attributeSize);
    std::vector<unsigned char> storage(attributeSize);
    auto attributes = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(storage.data());
    check(InitializeProcThreadAttributeList(attributes, 2, 0, &attributeSize), errorText("Initialize attributes"));
    struct AttributeGuard {
        LPPROC_THREAD_ATTRIBUTE_LIST p;
        ~AttributeGuard() { DeleteProcThreadAttributeList(p); }
    } attributeGuard{attributes};
    HANDLE job = handle;
    check(UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST, &job,
        sizeof(job), nullptr, nullptr), errorText("Set atomic Job Object assignment"));
    HANDLE inherited[] = {output.value, input.value};
    check(UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inherited,
        sizeof(inherited), nullptr, nullptr), errorText("Set inherited handle allowlist"));
    STARTUPINFOEXW startup{};
    startup.StartupInfo.cb = sizeof(startup);
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    startup.StartupInfo.wShowWindow = SW_HIDE;
    startup.StartupInfo.hStdInput = input.value;
    startup.StartupInfo.hStdOutput = output.value;
    startup.StartupInfo.hStdError = output.value;
    startup.lpAttributeList = attributes;
    QStringList command{quote(exe)};
    for (const auto &arg : args) command << quote(arg);
    auto commandLine = command.join(' ').toStdWString();
    auto envStrings = environment.toStringList();
    std::sort(envStrings.begin(), envStrings.end(), [](const QString &a, const QString &b) {
        return a.compare(b, Qt::CaseInsensitive) < 0;
    });
    QString envBlock = envStrings.join(QChar(0)) + QChar(0) + QChar(0);
    PROCESS_INFORMATION process{};
    check(CreateProcessW(reinterpret_cast<LPCWSTR>(exe.utf16()), commandLine.data(), nullptr,
        nullptr, TRUE, EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT |
        CREATE_NO_WINDOW | CREATE_SUSPENDED, const_cast<ushort *>(envBlock.utf16()),
        reinterpret_cast<LPCWSTR>(cwd.utf16()), &startup.StartupInfo, &process),
        errorText("CreateProcess"));
    Handle processHandle{process.hProcess}, threadHandle{process.hThread};
    FILETIME created{}, exited{}, kernel{}, user{};
    GetProcessTimes(process.hProcess, &created, &exited, &kernel, &user);
    ProcessResult result;
    result.identity = {{"pid",qint64(process.dwProcessId)},
        {"creation_filetime",QString::number((quint64(created.dwHighDateTime) << 32) | created.dwLowDateTime)},
        {"job_assignment","PROC_THREAD_ATTRIBUTE_JOB_LIST"},{"kill_on_worker_exit",true}};
    if (cancelled()) TerminateJobObject(handle, 1223);
    else check(ResumeThread(process.hThread) != DWORD(-1), errorText("ResumeThread"));
    QElapsedTimer timer; timer.start();
    while (WaitForSingleObject(process.hProcess, 25) == WAIT_TIMEOUT) {
        if (cancelled() || timer.elapsed() >= timeoutMs) {
            result.cancelled = cancelled();
            result.timedOut = !result.cancelled;
            stopAndWait();
            break;
        }
    }
    DWORD code = 0;
    check(GetExitCodeProcess(process.hProcess, &code) && code != STILL_ACTIVE, "Child exit not confirmed");
    result.cancelled = result.cancelled || cancelled();
    result.exitCode = static_cast<int>(code);
    result.normalExit = !result.cancelled && !result.timedOut && code < 0xC0000000;
    QElapsedTimer accountingWait; accountingWait.start();
    while (!empty() && accountingWait.elapsed() < 500) QThread::msleep(10);
    if (!empty()) {
        stopAndWait();
        result.normalExit = false;
        result.identity["unexpected_surviving_descendants"] = true;
    }
    FlushFileBuffers(output.value);
    return result;
}
QString currentUserSid() {
    Handle token;
    check(OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token.value), errorText("OpenProcessToken"));
    DWORD bytes = 0;
    GetTokenInformation(token.value, TokenUser, nullptr, 0, &bytes);
    std::vector<unsigned char> data(bytes);
    check(GetTokenInformation(token.value, TokenUser, data.data(), bytes, &bytes), errorText("Read user SID"));
    LPWSTR sid = nullptr;
    check(ConvertSidToStringSidW(reinterpret_cast<TOKEN_USER *>(data.data())->User.Sid, &sid), errorText("Convert SID"));
    QString result = QString::fromWCharArray(sid);
    LocalFree(sid);
    return result;
}
void protectUserFile(const QString &path, bool directory) {
    const auto sid = currentUserSid();
    const auto descriptor = "D:P(A;" + QString(directory ? "OICI" : "") + ";FA;;;" + sid +
        ")(A;" + QString(directory ? "OICI" : "") + ";FA;;;SY)";
    PSECURITY_DESCRIPTOR sd = nullptr;
    check(ConvertStringSecurityDescriptorToSecurityDescriptorW(
        reinterpret_cast<LPCWSTR>(descriptor.utf16()), SDDL_REVISION_1, &sd, nullptr), errorText("Build private ACL"));
    const bool ok = SetFileSecurityW(reinterpret_cast<LPCWSTR>(path.utf16()),
        DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION, sd);
    LocalFree(sd);
    check(ok, errorText("Set private ACL"));
}
void rejectReparsePath(const QString &path) {
    const auto absolute = QDir::cleanPath(QFileInfo(path).absoluteFilePath());
    check(!absolute.startsWith("//") && !absolute.startsWith("\\\\"), "Network paths are not supported");
    QString current = absolute;
    while (!current.isEmpty()) {
        const auto native = QStringLiteral("\\\\?\\") + QDir::toNativeSeparators(current);
        const auto attributes = GetFileAttributesW(reinterpret_cast<LPCWSTR>(native.utf16()));
        if (attributes != INVALID_FILE_ATTRIBUTES)
            check(!(attributes & FILE_ATTRIBUTE_REPARSE_POINT), "Reparse points are not allowed");
        else {
            const auto error=GetLastError();
            check(error==ERROR_FILE_NOT_FOUND||error==ERROR_PATH_NOT_FOUND,
                "Cannot inspect managed path attributes: "+current+" (Windows error "+QString::number(error)+")");
        }
        const auto parent = QFileInfo(current).dir().absolutePath();
        if (parent == current) break;
        current = parent;
    }
}
QString canonicalAllowed(const QString &path, const QStringList &roots, bool existing) {
    check(QDir::isAbsolutePath(path) && !path.contains(QChar(0)), "An absolute path is required");
    const auto normalized = QDir::fromNativeSeparators(path);
    check(!normalized.mid(2).contains(':') && !normalized.split('/').contains(".."),
        "Traversal and alternate streams are not allowed");
    rejectReparsePath(path);
    QFileInfo info(path);
    QString canonical = info.canonicalFilePath();
    if (canonical.isEmpty() && !existing) {
        const auto parent = info.dir().canonicalPath();
        check(!parent.isEmpty(), "Parent directory does not exist");
        canonical = QDir(parent).filePath(info.fileName());
    }
    check(!canonical.isEmpty(), "Path does not exist");
    for (const auto &root : roots) {
        rejectReparsePath(root);
        const auto allowed = QFileInfo(root).canonicalFilePath();
        if (allowed.isEmpty()) continue;
        if (canonical.compare(allowed,Qt::CaseInsensitive) == 0 ||
            canonical.startsWith(allowed + '/',Qt::CaseInsensitive)) return canonical;
    }
    throw std::runtime_error("Path is outside configured roots");
}

