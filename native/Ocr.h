#pragma once
#include "Desktop.h"
#include <QJsonObject>

namespace st {
struct OcrOptions { QString directory, language="en"; bool windows=false; };
QJsonObject ocrCatalog();
QString ocrLanguage(const QString& value);
QString ocrAssetPath(const QString& directory,const QString& name);
QJsonArray ocrLanguages(const QString& directory);
QJsonObject ocrDownloadInfo(const QString& directory,const QString& language);
bool ocrAvailable(const OcrOptions& options);
void downloadOcr(const QString& directory,const QString& language,const QString& proxy,Cancel cancel,
    std::function<void(qint64,qint64)> progress={});
QList<Block> recognizePaddle(const QImage& image,Cancel cancel,const OcrOptions& options);
QList<Block> groupOcrWords(const QImage& image,const QList<Block>& words);
Block paddlePhraseAt(const QImage& image,const QList<Block>& words,QPointF point);
QList<Block> recognizeWithOcr(const QImage& image,Cancel cancel,const OcrOptions& options,bool grouped=true);
Block recognizeAtWithOcr(const QImage& image,Cancel cancel,QPointF point,const OcrOptions& options);
// Drop cached model sessions when the application becomes idle.
void releaseOcr();
}
