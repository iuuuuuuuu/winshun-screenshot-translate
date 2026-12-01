#include "Download.h"
#include "Http.h"
#include <QCryptographicHash>
#ifndef ST_SELECTION_COPY_TESTS
#include "Probe.h"
#endif
#include <QDir>
#include <QElapsedTimer>
#include <QFileInfo>
#include <QLockFile>
#include <QSaveFile>
#include <QUrl>
#include <stdexcept>

namespace st {
void downloadVerified(const QString& path,const DownloadSource& source,const QString& configuredProxy,Cancel cancel,
    std::function<void(qint64,qint64)> progress,std::function<bool(const QByteArray&)> headerCheck)
{
    auto fail=[](const QString& message){throw std::runtime_error(message.toUtf8().constData());};
    if(cancel->load())fail("已取消下载");
    if(source.size<=0||source.size>256LL*1024*1024||source.sha256.size()!=64)fail("下载清单无效");
    auto proxy=configuredProxy;
    if(proxy.isEmpty())for(auto key:{"OPENAPI_TRANSLATE_PROXY","HTTPS_PROXY","HTTP_PROXY","ALL_PROXY"})
        if(!(proxy=qEnvironmentVariable(key)).isEmpty())break;
    if(!proxy.isEmpty()){
        if(!proxy.contains("://"))proxy="http://"+proxy;
        if(!validUrl(proxy))fail("代理地址无效；请填写 HTTP / HTTPS 地址");
    }
    if(!QDir().mkpath(QFileInfo(path).absolutePath()))fail("无法创建下载目录");
    QLockFile lock(path+".lock");lock.setStaleLockTime(0);
    if(!lock.tryLock())fail("文件正在其他窗口下载，请稍后重试");
    QSaveFile file(path);file.setDirectWriteFallback(false);
    if(!file.open(QIODevice::WriteOnly))fail("无法写入下载目录");
    QString url=source.url;QElapsedTimer timer;timer.start();
    for(int hop=0;hop<6;++hop){
        QUrl address(url);auto host=address.host().toLower();
        // The private-desktop application probe exercises the same downloader.
        // Normal plugin launches never enable local fixture URLs.
#ifdef ST_SELECTION_COPY_TESTS
        const bool testing=true;
#else
        const bool testing=Probe::requested()&&Probe::privateDesktop();
#endif
        const bool fixture=testing&&QUrl(source.url).host()=="127.0.0.1"&&address.scheme()=="http"&&host=="127.0.0.1";
        if(!validUrl(url)||!address.userInfo().isEmpty()||(!fixture&&(address.scheme()!="https"||
            (address.port(-1)!=-1&&address.port()!=443)||
            (host!="github.com"&&host!="release-assets.githubusercontent.com"&&host!="objects.githubusercontent.com"))))
            fail("下载地址无效；仅支持 GitHub 发布附件");
        // A redirect response body must not become part of the downloaded file.
        file.resize(0);file.seek(0);QCryptographicHash hash(QCryptographicHash::Sha256);
        qint64 received=0;QByteArray header;
        auto response=nativeRequest(url,{},false,{},proxy,cancel,int(600000-timer.elapsed()),source.size,
            [&](const char* bytes,qint64 size){
                if(received+size>source.size||file.write(bytes,size)!=size)return false;
                hash.addData(QByteArrayView(bytes,size));received+=size;
                if(header.size()<64)header.append(bytes,std::min<qint64>(size,64-header.size()));
                if(progress)progress(received,source.size);return true;
            });
        if(cancel->load())fail("已取消下载");
        if(response.error)fail(QString("下载失败（网络或写入错误 %1），请检查网络或共用代理后重试").arg(response.error));
        if(response.status>=300&&response.status<400){
            if(response.location.isEmpty())fail("下载跳转无效");
            url=address.resolved(QUrl(response.location)).toString(QUrl::FullyEncoded);continue;
        }
        if(response.status!=200)fail(QString("下载失败（HTTP %1），请稍后重试").arg(response.status));
        if(received!=source.size||hash.result().toHex()!=source.sha256.toLatin1()||(headerCheck&&!headerCheck(header)))
            fail("文件校验失败，未启用下载文件；请重试");
        if(cancel->load())fail("已取消下载");
        if(!file.commit())fail("无法保存下载文件，请重试");
        return;
    }
    fail("下载跳转次数过多，请稍后重试");
}
}
