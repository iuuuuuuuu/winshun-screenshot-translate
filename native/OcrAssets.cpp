#include "Ocr.h"
#include "Download.h"
#include <QCryptographicHash>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QTransform>
#include <stdexcept>

namespace st {
QJsonObject ocrCatalog()
{
    static const auto catalog=[] {QFile file(":/ocr/ocr-models.json");
        if(!file.open(QIODevice::ReadOnly))throw std::runtime_error("OCR 模型清单不可用");
        return QJsonDocument::fromJson(file.readAll()).object();}();
    return catalog;
}
QString ocrLanguage(const QString& value)
{
    for(auto row:ocrCatalog().value("languages").toArray())if(row.toObject().value("id").toString()==value)return value;
    return "en";
}
QString ocrAssetPath(const QString& directory,const QString& name)
{
    if(directory.isEmpty()||name.isEmpty()||QFileInfo(name).fileName()!=name||name.contains('\\'))return {};
    return directory+"/ocr/"+ocrCatalog().value("release").toString()+"/"+name;
}
namespace {
QStringList needed(const QString& language)
{
    QStringList names;for(auto name:ocrCatalog().value("base").toArray())names<<name.toString();
    for(auto item:ocrCatalog().value("languages").toArray()){
        auto row=item.toObject();if(language!="all"&&row.value("id").toString()!=language)continue;
        names<<row.value("model").toString()<<row.value("dictionary").toString();
        if(language!="all")return names;
    }
    if(language=="all"){names.removeDuplicates();return names;}
    return {};
}
QJsonObject asset(const QString& name)
{
    for(auto item:ocrCatalog().value("assets").toArray())if(item.toObject().value("name").toString()==name)return item.toObject();
    return {};
}
bool present(const QString& directory,const QString& name,bool verify=false)
{
    auto row=asset(name);QFile file(ocrAssetPath(directory,name));
    if(row.isEmpty()||file.size()!=row.value("size").toInteger())return false;
    if(!verify)return true;
    if(!file.open(QIODevice::ReadOnly))return false;
    QCryptographicHash hash(QCryptographicHash::Sha256);return hash.addData(&file)&&hash.result().toHex()==row.value("sha256").toString().toLatin1();
}
}
bool ocrAvailable(const OcrOptions& options)
{
    if(options.windows||options.directory.isEmpty())return false;
    auto names=needed(options.language);if(names.isEmpty())return false;
    for(auto name:names)if(!present(options.directory,name))return false;return true;
}
QJsonObject ocrDownloadInfo(const QString& directory,const QString& language)
{
    qint64 size=0,remaining=0;const auto names=needed(language);
    for(auto name:names){
        const auto bytes=asset(name).value("size").toInteger();size+=bytes;if(!present(directory,name))remaining+=bytes;
    }
    return {{"size",size},{"remaining",remaining},{"ready",!names.isEmpty()&&remaining==0}};
}
QJsonArray ocrLanguages(const QString& directory)
{
    QJsonArray rows;
    for(auto item:ocrCatalog().value("languages").toArray()){
        auto row=item.toObject();const auto info=ocrDownloadInfo(directory,row.value("id").toString());
        for(auto it=info.begin();it!=info.end();++it)row[it.key()]=it.value();rows.append(row);
    }
    return rows;
}
void downloadOcr(const QString& directory,const QString& language,const QString& proxy,Cancel cancel,
    std::function<void(qint64,qint64)> progress)
{
    auto names=needed(language);if(names.isEmpty())throw std::runtime_error("未知的 OCR 语言");
    qint64 total=0,done=0;QStringList pending;
    for(auto name:names){if(cancel->load())throw std::runtime_error("已取消下载");
        if(!present(directory,name,true)){pending<<name;total+=asset(name).value("size").toInteger();}}
    if(progress)progress(0,total);
    for(auto name:pending){
        if(cancel->load())throw std::runtime_error("已取消下载");
        auto row=asset(name);auto size=row.value("size").toInteger();
        DownloadSource source{"https://github.com/iuuuuuuuu/winshun-screenshot-translate/releases/download/"+
            ocrCatalog().value("release").toString()+"/"+name,row.value("sha256").toString(),size};
        downloadVerified(ocrAssetPath(directory,name),source,proxy,cancel,[&](qint64 received,qint64){if(progress)progress(done+received,total);});
        done+=size;
    }
    if(cancel->load())throw std::runtime_error("已取消下载");
    if(progress)progress(total,total);
}
QList<Block> recognizeWithOcr(const QImage& image,Cancel cancel,const OcrOptions& options,bool grouped)
{
    if(cancel->load())return {};
    if(ocrAvailable(options)){
        try{
            auto words=recognizePaddle(image,cancel,options);if(cancel->load())return {};
            // The existing geometry grouping owns paragraph and column boundaries.
            if(!words.isEmpty())return grouped?groupOcrWords(image,words):words;
        }catch(const std::exception&){if(cancel->load())return {};}
    }
    return recognize(image,cancel,grouped);
}
Block recognizeAtWithOcr(const QImage& image,Cancel cancel,QPointF point,const OcrOptions& options)
{
    if(ocrAvailable(options)){
        try{auto words=recognizePaddle(image,cancel,options);if(cancel->load())return {};
            if(!words.isEmpty())return paddlePhraseAt(image,words,point);
        }catch(const std::exception&){if(cancel->load())return {};}
    }
    return recognizeAt(image,cancel,point);
}
namespace {
QRectF reversedBox(const QImage& image,const QRectF& box)
{
    return {image.width()-box.right(),image.height()-box.bottom(),box.width(),box.height()};
}
}
QList<Block> groupOcrWords(const QImage& image,const QList<Block>& words)
{
    QList<Block> normal,reversed;
    for(auto word:words){if(word.rotation==180){word.box=reversedBox(image,word.box);word.rotation=0;reversed<<word;}else normal<<word;}
    auto groups=groupWords(normal,&image);
    if(!reversed.isEmpty()){
        const auto rotated=image.transformed(QTransform().rotate(180));auto reverseGroups=groupWords(reversed,&rotated);
        for(auto& group:reverseGroups){group.box=reversedBox(image,group.box);group.rotation=180;}groups.append(reverseGroups);
    }
    return groups;
}
Block paddlePhraseAt(const QImage& image,const QList<Block>& words,QPointF point)
{
    const auto seed=wordAt(words,point);if(seed.text.isEmpty())return {};
    QList<Block> matching;for(auto word:words)if(word.rotation==seed.rotation){
        if(word.rotation==180){word.box=reversedBox(image,word.box);word.rotation=0;}matching<<word;}
    if(seed.rotation!=180)return wrappedPhraseAt(matching,point,&image);
    const auto rotated=image.transformed(QTransform().rotate(180));auto result=wrappedPhraseAt(matching,{image.width()-point.x(),image.height()-point.y()},&rotated);
    result.box=reversedBox(image,result.box);result.rotation=180;return result;
}
}
