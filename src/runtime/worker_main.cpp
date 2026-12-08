#include "worker.h"
int main(int argc,char **argv) {
    QCoreApplication app(argc,argv);
    app.setApplicationName("obliqforge-worker");
    QThreadPool::globalInstance()->setMaxThreadCount(8);
    try {
        const auto arguments=app.arguments();
        check(arguments.size()==3&&arguments[1]=="--config","Usage: obliqforge-worker --config LOCAL_CONFIG.json");
        Worker worker(arguments[2]);
        worker.listen();
        return app.exec();
    } catch(const std::exception &e) {qCritical().noquote()<<e.what();return 1;}
}

