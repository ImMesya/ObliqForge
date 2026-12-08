#include "durable_io.h"

#include <cerrno>
#include <csignal>
#include <cstring>
#include <fcntl.h>
#include <linux/fs.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <utility>

namespace {
struct FileDescriptor {
    int value;
    ~FileDescriptor() { if (value >= 0) ::close(value); }
    void closeChecked() {
        const int descriptor = std::exchange(value, -1);
        check(::close(descriptor) == 0, "Cannot close durable file");
    }
};

QString systemError(const QString &operation, int code = errno) {
    return operation + ": " + QString::fromLocal8Bit(std::strerror(code));
}

void stopGroup(pid_t group) {
    if (group > 1) ::kill(-group, SIGKILL);
}

void ownerExited(int) {
    // Only installed after the supervisor becomes the leader of its own group.
    ::kill(0, SIGKILL);
    _exit(125);
}

struct ExitRecord {
    pid_t pid;
    int status;
    bool survivingChildren;
};

[[noreturn]] void supervise(pid_t owner, const char *program, char *const *arguments,
                            char *const *env, const char *cwd, int input, int log, int report) {
    if (::setpgid(0, 0) < 0) _exit(125);
    struct sigaction action{};
    action.sa_handler = ownerExited;
    ::sigemptyset(&action.sa_mask);
    sigset_t ownerSignal;
    ::sigemptyset(&ownerSignal);
    ::sigaddset(&ownerSignal, SIGUSR1);
    if (::sigaction(SIGUSR1, &action, nullptr) < 0 || ::sigprocmask(SIG_UNBLOCK, &ownerSignal, nullptr) < 0
        || ::prctl(PR_SET_PDEATHSIG, SIGUSR1) < 0 || ::getppid() != owner
        || ::prctl(PR_SET_CHILD_SUBREAPER, 1) < 0)
        _exit(125);
    // QProcess and external launchers can change the inherited SIGCHLD disposition.
    ::signal(SIGCHLD, SIG_DFL);
    const pid_t child = ::fork();
    if (child < 0) _exit(125);
    if (child == 0) {
        if (::dup2(input, STDIN_FILENO) < 0 || ::dup2(log, STDOUT_FILENO) < 0
            || ::dup2(log, STDERR_FILENO) < 0 || ::chdir(cwd) < 0) _exit(126);
        ::execve(program, arguments, env);
        _exit(127);
    }

    ExitRecord result{child, 0, false};
    pid_t waited;
    do { waited = ::waitpid(child, &result.status, 0); } while (waited < 0 && errno == EINTR);
    if (waited != child) ownerExited(0);
    // Give already-finishing descendants the same bounded grace period as Windows.
    for (int attempt = 0; attempt < 50; ++attempt) {
        int ignored;
        do { waited = ::waitpid(-1, &ignored, WNOHANG); } while (waited > 0);
        if (waited < 0 && errno == ECHILD) break;
        timespec pause{0, 10'000'000};
        ::nanosleep(&pause, nullptr);
    }
    result.survivingChildren = !(waited < 0 && errno == ECHILD);
    const auto written = ::write(report, &result, sizeof(result));
    if (result.survivingChildren || written != sizeof(result)) ownerExited(0);
    _exit(0);
}

QList<QByteArray> encode(const QStringList &values) {
    QList<QByteArray> result;
    for (const auto &value : values) result.append(QFile::encodeName(value));
    return result;
}

QList<char *> argumentsOf(QList<QByteArray> &values) {
    QList<char *> result;
    for (auto &value : values) result.append(value.data());
    result.append(nullptr);
    return result;
}

void flushDirectory(const QByteArray &path) {
    FileDescriptor directory{::open(path.constData(), O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW)};
    check(directory.value >= 0, systemError("Open durable directory"));
    check(::fsync(directory.value) == 0, systemError("Sync durable directory"));
    directory.closeChecked();
}
}

ProcessTree::ProcessTree() = default;
ProcessTree::~ProcessTree() { requestCancel(); }
bool ProcessTree::cancelled() const { return cancelFlag.load(); }

void ProcessTree::requestCancel() {
    cancelFlag.store(true);
    QMutexLocker lock(&processMutex);
    stopGroup(processGroup);
}

bool ProcessTree::empty() const {
    QMutexLocker lock(&processMutex);
    return processGroup == 0;
}

void ProcessTree::stopAndWait() {
    {
        QMutexLocker lock(&processMutex);
        stopGroup(processGroup);
    }
    QElapsedTimer timer;
    timer.start();
    while (!empty()) {
        check(timer.elapsed() < 15000, "Process group did not stop");
        QThread::msleep(20);
    }
}

QJsonArray ProcessTree::processes() const {
    QMutexLocker lock(&processMutex);
    QJsonArray result;
    if (!processGroup) return result;
    const auto entries = QDir("/proc").entryList(QDir::Dirs | QDir::NoDotAndDotDot);
    for (const auto &entry : entries) {
        bool numeric = false;
        const int pid = entry.toInt(&numeric);
        if (numeric && pid > 1 && ::getpgid(pid) == processGroup)
            result.append(QJsonObject{{"pid", pid}, {"executable", QFileInfo("/proc/" + entry + "/exe").symLinkTarget()},
                {"ownership", "linux_supervised_process_group"}});
    }
    return result;
}

ProcessResult ProcessTree::execute(const QString &exe, const QStringList &args, const QString &cwd,
    const QProcessEnvironment &environment, const QString &log, qint64 timeoutMs) {
    check(!cancelled(), "Job cancelled");
    const auto program = QFile::encodeName(exe);
    const auto workingDirectory = QFile::encodeName(cwd);
    auto argBytes = encode(QStringList{exe} + args);
    auto envBytes = encode(environment.toStringList());
    const auto arguments = argumentsOf(argBytes);
    const auto env = argumentsOf(envBytes);
    const auto *argv = arguments.constData();
    const auto *envp = env.constData();
    const auto *filename = program.constData();
    const auto *directory = workingDirectory.constData();
    FileDescriptor output{::open(QFile::encodeName(log).constData(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600)};
    check(output.value >= 0, systemError("Create process log"));
    FileDescriptor input{::open("/dev/null", O_RDONLY | O_CLOEXEC)};
    check(input.value >= 0, systemError("Open process input"));
    int pipe[2];
    check(::pipe2(pipe, O_CLOEXEC | O_NONBLOCK) == 0, systemError("Create supervision pipe"));
    FileDescriptor readEnd{pipe[0]}, writeEnd{pipe[1]};
    const pid_t owner = ::getpid();
    pid_t supervisor;
    {
        QMutexLocker lock(&processMutex);
        check(!processGroup, "Process group already in use");
        supervisor = ::fork();
        if (supervisor == 0) {
            ::close(readEnd.value);
            supervise(owner, filename, argv, envp, directory, input.value, output.value, writeEnd.value);
        }
        check(supervisor > 1, systemError("Start process supervisor"));
        // Both sides establish the group. The child never starts a tool unless its call succeeds.
        ::setpgid(supervisor, supervisor);
        processGroup = supervisor;
    }
    ::close(std::exchange(writeEnd.value, -1));
    ProcessResult result;
    result.identity = {{"supervisor_pid", supervisor}, {"job_assignment", "linux_supervised_process_group"},
        {"kill_on_worker_exit", true}};
    QElapsedTimer timer;
    timer.start();
    for (;;) {
        {
            QMutexLocker lock(&processMutex);
            siginfo_t state{};
            const int status = ::waitid(P_PID, supervisor, &state, WEXITED | WNOHANG | WNOWAIT);
            if (status == 0 && state.si_pid == supervisor) {
                // The group's ID stays pinned until we reap the group leader.
                stopGroup(supervisor);
                int ignored;
                while (::waitpid(supervisor, &ignored, 0) < 0 && errno == EINTR) {}
                processGroup = 0;
                break;
            }
            if (status < 0 && errno != EINTR) {
                processGroup = 0;
                throw std::runtime_error(systemError("Observe process supervisor").toStdString());
            }
            const bool timedOut = timer.elapsed() >= timeoutMs;
            if (cancelled() || timedOut) {
                result.cancelled = cancelled();
                result.timedOut = timedOut && !result.cancelled;
                stopGroup(supervisor);
            }
        }
        QThread::msleep(20);
    }
    ExitRecord exit{};
    ssize_t received;
    do { received = ::read(readEnd.value, &exit, sizeof(exit)); } while (received < 0 && errno == EINTR);
    result.cancelled = result.cancelled || cancelled();
    if (received == sizeof(exit)) {
        result.identity["pid"] = qint64(exit.pid);
        result.normalExit = !result.cancelled && !result.timedOut && WIFEXITED(exit.status) && !exit.survivingChildren;
        result.exitCode = WIFEXITED(exit.status) ? WEXITSTATUS(exit.status) : -1;
        if (exit.survivingChildren) result.identity["unexpected_surviving_descendants"] = true;
    } else {
        result.exitCode = -1;
    }
    check(::fsync(output.value) == 0, systemError("Sync process log"));
    return result;
}

void rejectReparsePath(const QString &path) {
    auto current = QDir::cleanPath(QFileInfo(path).absoluteFilePath());
    for (;;) {
        struct stat info{};
        const auto native = QFile::encodeName(current);
        if (::lstat(native.constData(), &info) == 0)
            check(!S_ISLNK(info.st_mode), "Symbolic links are not allowed: " + current);
        else
            check(errno == ENOENT, systemError("Inspect managed path: " + current));
        const auto parent = QFileInfo(current).dir().absolutePath();
        if (parent == current) break;
        current = parent;
    }
}

void protectUserFile(const QString &path, bool directory) {
    rejectReparsePath(path);
    const auto native = QFile::encodeName(path);
    FileDescriptor descriptor{::open(native.constData(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)};
    check(descriptor.value >= 0, systemError("Open private path"));
    struct stat info{};
    check(::fstat(descriptor.value, &info) == 0 && info.st_uid == ::geteuid()
        && (directory ? S_ISDIR(info.st_mode) : S_ISREG(info.st_mode) && info.st_nlink == 1),
        "Private path must belong to the current user");
    check(::fchmod(descriptor.value, directory ? 0700 : 0600) == 0, systemError("Restrict private permissions"));
}

QString canonicalAllowed(const QString &path, const QStringList &roots, bool existing) {
    check(QDir::isAbsolutePath(path) && !path.contains(QChar(0)), "An absolute path is required");
    check(!path.split('/').contains(".."), "Traversal is not allowed");
    rejectReparsePath(path);
    QFileInfo info(path);
    auto canonical = info.canonicalFilePath();
    if (canonical.isEmpty() && !existing) {
        const auto parent = info.dir().canonicalPath();
        check(!parent.isEmpty(), "Parent directory does not exist");
        canonical = QDir(parent).filePath(info.fileName());
    }
    check(!canonical.isEmpty(), "Path does not exist");
    for (const auto &root : roots) {
        rejectReparsePath(root);
        const auto allowed = QFileInfo(root).canonicalFilePath();
        if (!allowed.isEmpty() && (canonical == allowed || canonical.startsWith(allowed == "/" ? allowed : allowed + '/')))
            return canonical;
    }
    throw std::runtime_error("Path is outside configured roots");
}

QJsonObject flushFileDurable(const QString &path) {
    rejectReparsePath(path);
    QElapsedTimer timer;
    timer.start();
    FileDescriptor file{::open(QFile::encodeName(path).constData(), O_RDWR | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)};
    check(file.value >= 0, systemError("Open durable file: " + path));
    struct stat info{};
    check(::fstat(file.value, &info) == 0 && S_ISREG(info.st_mode), "Durable boundary requires a regular file");
    check(::fsync(file.value) == 0, systemError("Sync durable file: " + path));
    file.closeChecked();
    return {{"policy", "linux-checked-file-fsync-v1"}, {"flush_ms", timer.elapsed()}, {"bytes", qint64(info.st_size)},
        {"access", "O_RDWR"}, {"flush_checked", true}, {"close_checked", true}, {"physical_power_loss", "unverified"}};
}

QJsonObject durableWriteJson(const QString &path, const QJsonObject &object) {
    rejectReparsePath(path);
    QSaveFile file(path);
    file.setDirectWriteFallback(false);
    const auto bytes = QJsonDocument(object).toJson();
    QElapsedTimer timer;
    timer.start();
    check(file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size() && file.commit(),
        "Cannot commit durable JSON: " + path + ": " + file.errorString());
    const auto writeMs = timer.elapsed();
    auto receipt = flushFileDurable(path);
    flushDirectory(QFile::encodeName(QFileInfo(path).absolutePath()));
    receipt["write_commit_ms"] = writeMs;
    receipt["atomic_file_replacement"] = true;
    receipt["direct_write_fallback"] = false;
    return receipt;
}

QJsonObject renameDirectorySameVolume(const QString &source, const QString &destination) {
    rejectReparsePath(source);
    rejectReparsePath(destination);
    check(QFileInfo(source).isDir() && !QFileInfo::exists(destination), "Publication rename requires existing source and new destination");
    const auto from = QFile::encodeName(source), to = QFile::encodeName(destination);
    const auto sourceParent = QFile::encodeName(QFileInfo(source).absolutePath());
    const auto destinationParent = QFile::encodeName(QFileInfo(destination).absolutePath());
    struct stat volume{};
    check(::stat(destinationParent.constData(), &volume) == 0, systemError("Read publication volume"));
    QElapsedTimer timer;
    timer.start();
    check(::syscall(SYS_renameat2, AT_FDCWD, from.constData(), AT_FDCWD, to.constData(), RENAME_NOREPLACE) == 0,
        systemError("Publish same-volume directory"));
    flushDirectory(destinationParent);
    if (sourceParent != destinationParent) flushDirectory(sourceParent);
    return {{"policy", "linux-same-volume-no-replace-v1"}, {"rename_ms", timer.elapsed()},
        {"volume", QString::number(quint64(volume.st_dev))}, {"copy_fallback", false}, {"replace_existing", false},
        {"scope", "Same-volume namespace move; directory and SQLite are not one atomic storage object; physical power loss unverified"}};
}
