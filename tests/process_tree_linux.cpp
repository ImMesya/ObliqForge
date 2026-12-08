#include "../src/runtime/durable_io.h"

#include <csignal>
#include <unistd.h>

namespace {
bool waitUntil(const std::function<bool()> &condition)
{
    QElapsedTimer timer;
    timer.start();
    while (timer.elapsed() < 8000) {
        if (condition()) return true;
        QThread::msleep(20);
    }
    return condition();
}

bool exited(qint64 pid)
{
    QFile stat(QString("/proc/%1/stat").arg(pid));
    if (!stat.open(QIODevice::ReadOnly)) return true;
    const auto state = stat.readAll();
    return state.mid(state.lastIndexOf(')') + 2, 1) == "Z";
}

qint64 childPid(const QString &directory)
{
    QFile marker(directory + "/pid");
    if (!marker.open(QIODevice::ReadOnly)) return 0;
    return marker.readAll().trimmed().toLongLong();
}
}

int main(int argc, char **argv)
{
    QCoreApplication app(argc, argv);
    try {
        const auto env = QProcessEnvironment::systemEnvironment();
        if (app.arguments().size() == 3 && app.arguments()[1] == "--owner") {
            const auto directory = app.arguments()[2];
            ProcessTree tree;
            tree.execute("/bin/sh", {"-c", "sleep 60 & echo $! > pid; wait"}, directory, env,
                         directory + "/owner.log", 60000);
            return 1;
        }
        QTemporaryDir files;
        check(files.isValid(), "Cannot create process fixture");
        ProcessTree tree;
        const auto ordinary = tree.execute("/bin/sh", {"-c", "printf ready; exit 7"}, files.path(), env,
                                           files.filePath("exit.log"), 3000);
        check(ordinary.normalExit && ordinary.exitCode == 7 && tree.empty(), "Failed to preserve exit status");
        const auto limited = tree.execute("/bin/sh", {"-c", "sleep 60 & echo $! > pid; wait"}, files.path(), env,
                                          files.filePath("timeout.log"), 300);
        const auto timedPid = childPid(files.path());
        check(!limited.normalExit && limited.timedOut && timedPid > 1 && waitUntil([timedPid] { return exited(timedPid); }),
              "Timeout left an owned process running");

        check(QFile::remove(files.filePath("pid")), "Cannot clear process fixture marker");
        QProcess owner;
        owner.start(QCoreApplication::applicationFilePath(), {"--owner", files.path()});
        check(owner.waitForStarted(3000), "Cannot launch isolated owner test");
        const bool childStarted = waitUntil([&] { return childPid(files.path()) > 1; });
        const auto orphanPid = childPid(files.path());
        owner.kill();
        check(owner.waitForFinished(3000) && childStarted && waitUntil([orphanPid] { return exited(orphanPid); }),
              "Terminating the isolated owner left its child running");

        const auto saved = durableWriteJson(files.filePath("known.json"), {{"test", true}});
        check(saved["flush_checked"].toBool() && readJson(files.filePath("known.json"))["test"].toBool(),
              "Durable JSON receipt is incorrect");
        check(QDir(files.path()).mkdir("staging"), "Cannot prepare publication fixture");
        const auto receipt = renameDirectorySameVolume(files.filePath("staging"), files.filePath("published"));
        check(receipt["policy"] == "linux-same-volume-no-replace-v1" && QFileInfo(files.filePath("published")).isDir(),
              "Same-volume publication failed");
        return 0;
    } catch (const std::exception &error) {
        qCritical().noquote() << error.what();
        return 1;
    }
}
