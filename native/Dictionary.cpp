#include "Dictionary.h"
#include "Download.h"
#include "Http.h"
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QElapsedTimer>
#include <QFile>
#include <QFileInfo>
#include <QLockFile>
#include <QSaveFile>
#include <QUrl>
#include <QJsonArray>
#include <QJsonDocument>
#include <QRegularExpression>
#include <QtEndian>
#include <stdexcept>
#include <algorithm>

namespace st {
namespace {
[[noreturn]] void fail(const QString& message){throw std::runtime_error(message.toUtf8().constData());}
bool validDictionary(const QString& path)
{
    QFile file(path);if(!file.open(QIODevice::ReadOnly))return false;
    auto header=file.read(12);
    // Accept the two previously shipped layouts for upgrades; entries are
    // bounded again during lookup, since the data directory is user writable.
    return (file.size()==57823903||file.size()==71990182)&&header.size()==12&&
        header.left(8)=="ECDICT01"&&qFromLittleEndian<quint32>(header.constData()+8)==770611;
}
QString installedDictionary(const QString& directory)
{
    auto path=dictionaryPath(directory);if(validDictionary(path))return path;
    auto legacy=QCoreApplication::applicationDirPath()+"/data/ecdict.bin";
    return validDictionary(legacy)?legacy:QString();
}
}
DictionarySource dictionarySource()
{
    return {"https://github.com/iuuuuuuuu/winshun-screenshot-translate/releases/download/v0.4.5/ecdict-39cfb967-v2.bin",
        "f125d9edf0c096a5df8956d91c89c4ae36ed48405fac6b2fd38004f4a99ca5d9",57823903,770611};
}
QString dictionaryPath(const QString& directory){return directory+"/dictionaries/ecdict.bin";}
bool dictionaryAvailable(const QString& directory){return !installedDictionary(directory).isEmpty();}
void downloadDictionary(const QString& directory,const QString& proxy,Cancel cancel,
    std::function<void(qint64,qint64)> progress,const DictionarySource& source)
{
    downloadVerified(dictionaryPath(directory),{source.url,source.sha256,source.size},proxy,cancel,progress,
        [&](const QByteArray& header){return header.size()>=12&&header.left(8)=="ECDICT01"&&
            qFromLittleEndian<quint32>(header.constData()+8)==source.entries;});
}
bool dictionaryText(const QString& text)
{
    return text.size()<=100&&text.simplified().count(' ')<=7&&
        QRegularExpression("^[A-Za-z][A-Za-z '\\x{2019}.-]*$").match(text.trimmed()).hasMatch();
}
QJsonObject dictionaryDetails(const QString& text,const QString& directory)
{
    QFile file(installedDictionary(directory));
    if(!file.open(QIODevice::ReadOnly))throw std::runtime_error("ECDICT 词库未下载，请到设置 → ECDICT 一键下载");
    auto header=file.read(12);
    if(header.size()!=12||header.left(8)!="ECDICT01")throw std::runtime_error("ECDICT 词库格式不正确");
    auto u32=[](const char* bytes){return qFromLittleEndian<quint32>(bytes);};
    const quint32 count=u32(header.constData()+8);
    if(count>2000000||12+qint64(count)*12>file.size())throw std::runtime_error("ECDICT 索引不完整");
    const QByteArray needle=text.trimmed().toLower().replace(QChar(0x2019),'\'').simplified().toUtf8();
    qint64 left=0,right=count;
    while(left<right){
        qint64 mid=(left+right)/2;file.seek(12+mid*12);auto entry=file.read(12);
        if(entry.size()!=12)throw std::runtime_error("ECDICT 索引读取失败");
        auto offset=u32(entry.constData()),length=u32(entry.constData()+4),size=u32(entry.constData()+8);
        if(length>4096||size>1024*1024||offset<12+count*12||quint64(offset)+length+size>quint64(file.size()))
            throw std::runtime_error("ECDICT 词条损坏");
        file.seek(offset);auto key=file.read(length);int order=key.compare(needle);
        if(order<0){left=mid+1;continue;}if(order>0){right=mid;continue;}
        auto values=QJsonDocument::fromJson(file.read(size)).array();
        if(values.size()!=4)throw std::runtime_error("ECDICT 词条格式不正确");
        auto meaning=values[1].toString();if(meaning.isEmpty())meaning=values[2].toString();
        if(meaning.isEmpty())return {};
        QStringList forms;
        const QMap<QString,QString> labels{{"p","过去式"},{"d","过去分词"},{"i","现在分词"},{"3","第三人称单数"},{"r","比较级"},{"t","最高级"},{"s","复数"},{"0","原形"}};
        for(auto item:values[3].toString().split('/',Qt::SkipEmptyParts)){
            auto at=item.indexOf(':');auto label=labels.value(item.left(at));
            if(at>0&&!label.isEmpty())forms<<label+" "+item.mid(at+1);
        }
        return {{"phonetic",values[0].toString()},{"meaning",meaning},{"forms",forms.join(" · ")},{"provider","ECDICT"}};
    }
    return {};
}
QString dictionaryEntry(const QString& text,const QString& directory)
{
    auto entry=dictionaryDetails(text,directory);if(entry.isEmpty())return {};
    auto phone=entry.value("phonetic").toString();
    return (phone.isEmpty()?QString():"/"+phone+"/\n")+entry.value("meaning").toString();
}
QJsonArray dictionaryWords(const QString& text,int limit)
{
    QJsonArray words;QMap<QString,int> indices;
    // Unicode letter/number guards avoid extracting English-looking fragments
    // from accented words, identifiers, or mixed-script words.
    static const QRegularExpression expression("(?<![\\p{L}\\p{N}_])[A-Za-z]+(?:['\\x{2019}-][A-Za-z]+)*(?![\\p{L}\\p{N}_])");
    auto matches=expression.globalMatch(text);
    while(matches.hasNext()){
        auto match=matches.next();auto word=match.captured();auto key=word.toLower().replace(QChar(0x2019),'\'');
        if(indices.contains(key)){auto index=indices.value(key);auto row=words[index].toObject();row["count"]=row["count"].toInt()+1;words[index]=row;continue;}
        if(words.size()>=limit)continue;
        indices[key]=int(words.size());words.append(QJsonObject{{"word",word},{"key",key},{"count",1},{"start",match.capturedStart()},{"length",match.capturedLength()}});
    }
    return words;
}
bool chineseDictionaryText(const QString& text,int limit)
{
    auto term=text.trimmed();
    static const QRegularExpression expression("^[\\p{Han}]+$");
    return !term.isEmpty()&&term.size()<=limit&&expression.match(term).hasMatch();
}
QJsonArray dictionaryReverse(const QString& text,const QString& directory,Cancel cancel,int limit)
{
    if(!chineseDictionaryText(text))return {};
    QFile file(installedDictionary(directory));if(!file.open(QIODevice::ReadOnly))return {};
    auto mapped=file.map(0,file.size());if(!mapped)throw std::runtime_error("无法读取 ECDICT 词库");
    auto u32=[](const uchar* p){return qFromLittleEndian<quint32>(p);};
    const auto count=u32(mapped+8);const qint64 indexEnd=12+qint64(count)*12;
    if(count>2000000||indexEnd>file.size())throw std::runtime_error("ECDICT 索引不完整");
    const auto needle=text.trimmed().toUtf8();struct Match{QString word,sense;int score;};QList<Match> matches;
    static const QRegularExpression split("[\\n,，;；、]");
    static const QRegularExpression prefix("^(?:(?:[a-z]+\\.)|(?:\\[[^\\]]*\\])|(?:<[^>]*>))\\s*");
    for(quint32 i=0;i<count;++i){
        if(i%1024==0&&cancel->load())throw std::runtime_error("cancelled");
        const auto index=mapped+12+qint64(i)*12;auto offset=u32(index),length=u32(index+4),size=u32(index+8);
        if(length>4096||size>1024*1024||offset<indexEnd||quint64(offset)+length+size>quint64(file.size()))throw std::runtime_error("ECDICT 词条损坏");
        QByteArrayView bytes(reinterpret_cast<const char*>(mapped+offset+length),size);
        if(bytes.indexOf(needle)<0)continue;
        auto values=QJsonDocument::fromJson(QByteArray(bytes.data(),bytes.size())).array();if(values.size()!=4)continue;
        auto word=QString::fromUtf8(reinterpret_cast<const char*>(mapped+offset),length);
        if(word.size()>60||!dictionaryText(word)||values[3].toString().startsWith("0:"))continue;
        auto meaning=values[1].toString();int best=10000,position=0;QString matched;
        for(auto sense:meaning.split(split,Qt::SkipEmptyParts)){
            sense=sense.trimmed();while(prefix.match(sense).hasMatch())sense.remove(prefix.match(sense).capturedStart(),prefix.match(sense).capturedLength());
            if(!sense.contains(text.trimmed())){++position;continue;}
            int score=(sense==text.trimmed()?std::min(90,position*3):200+std::min(100,int(sense.size())))+word.count(' ')*5+std::min(30,int(word.size()));
            if(score<best){best=score;matched=sense;}++position;
        }
        if(best<10000)matches.append({word,matched,best});
    }
    std::sort(matches.begin(),matches.end(),[](const Match& a,const Match& b){return a.score==b.score?a.word<b.word:a.score<b.score;});
    QJsonArray rows;
    for(int i=0;i<std::min(limit,int(matches.size()));++i){
        if(cancel->load())throw std::runtime_error("cancelled");
        const auto& match=matches[i];auto row=dictionaryDetails(match.word,directory);
        row["word"]=match.word;row["key"]=match.word;row["count"]=1;row["candidate"]=true;
        row["relation"]=match.score<200?"汉英候选":"相关词组";row["matchedMeaning"]=match.sense;rows.append(row);
    }
    return rows;
}
}
