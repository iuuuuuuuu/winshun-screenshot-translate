#pragma once
#include "Services.h"
namespace st {
struct DownloadSource { QString url,sha256; qint64 size=0; };
// GitHub release assets only; loopback is accepted solely by the native test build.
void downloadVerified(const QString& path,const DownloadSource& source,const QString& proxy,Cancel cancel,
    std::function<void(qint64,qint64)> progress={},std::function<bool(const QByteArray&)> headerCheck={});
}
