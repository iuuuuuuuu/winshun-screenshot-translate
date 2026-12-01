#include "Ocr.h"
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QPainter>
#include <QTemporaryDir>
#include <QElapsedTimer>
#include <thread>
#include <stdexcept>
#include <cstdio>

int testPaddleOcr(const QString& directory)
{
    using namespace st;
    auto check=[](bool ok,const char* message){if(!ok)throw std::runtime_error(message);};
    auto fresh=[] {return std::make_shared<std::atomic_bool>(false);};
    auto text=[](const QList<Block>& blocks){QStringList rows;for(auto& b:blocks)rows<<b.text;return rows.join(' ').simplified();};
    auto picture=[](const QString& sample,const QString& family="Segoe UI"){
        QImage image(900,100,QImage::Format_RGB32);image.fill(Qt::white);QPainter painter(&image);
        QFont font(family);font.setPixelSize(24);painter.setFont(font);painter.setPen(Qt::black);painter.drawText(20,50,sample);painter.end();return image;};
    const auto english=picture("Parallel requests keep both results.");OcrOptions options{directory,"en"};
    auto words=recognizePaddle(english,fresh(),options);
    const auto initial=text(groupOcrWords(english,words));
    // Qt and Pillow rasterize word gaps differently. Exact spacing is covered by test_ocr.py;
    // this fixture exercises lifecycle and fault behavior with the same recognized text.
    if(QString(initial).remove(' ')!="Parallelrequestskeepbothresults.")throw std::runtime_error(("native English recognition: "+initial).toStdString());
    check(paddlePhraseAt(english,words,words.front().box.center()).text.simplified()==initial,"native mouse phrase");
    QFile locked(ocrAssetPath(directory,"onnxruntime.dll"));
    check(!locked.open(QIODevice::WriteOnly|QIODevice::Append),"loaded runtime must remain protected against writes");
    QImage longImage(900,3000,QImage::Format_RGB32);longImage.fill(Qt::white);
    {QPainter painter(&longImage);for(int y=0;y<3000;y+=100)painter.drawImage(0,y,english);}
    auto cancel=fresh();QElapsedTimer timer;timer.start();
    std::thread stop([cancel]{std::this_thread::sleep_for(std::chrono::milliseconds(60));cancel->store(true);});
    auto canceledWords=recognizeWithOcr(longImage,cancel,options);stop.join();
    check(canceledWords.isEmpty()&&timer.elapsed()<2500,"cancel during native inference returns promptly without fallback");
    const auto cancelMs=timer.elapsed();
    check(text(groupOcrWords(english,recognizePaddle(english,fresh(),options)))==initial,"recognition recovers after termination");
    const QMap<QString,QString> samples{
        {"en","Parallel requests keep both results."},{"ch","你好，世界。截图文字识别。"},
        {"korean","안녕하세요 세계"},{"latin","Bonjour le monde. Guten Tag."},
        {"eslav","Привет мир"},{"cyrillic","Сайн байна уу"},{"arabic","مرحبا بالعالم"},
        {"devanagari","नमस्ते दुनिया"},{"el","Καλημέρα κόσμε"},{"th","สวัสดีชาวโลก"},
        {"ta","வணக்கம் உலகம்"},{"te","హలో ప్రపంచం"}};
    const QMap<QString,QString> fonts{{"ch","Microsoft YaHei"},{"korean","Malgun Gothic"},
        {"devanagari","Nirmala UI"},{"ta","Nirmala UI"},{"te","Nirmala UI"},{"th","Leelawadee UI"}};
    QJsonArray languages;
    for(auto item:ocrCatalog().value("languages").toArray()){
        const auto id=item.toObject().value("id").toString();options.language=id;
        if(!ocrAvailable(options))continue;
        const auto image=picture(samples.value(id),fonts.value(id,"Segoe UI"));
        image.save(directory+"/sample-"+id+".png");
        const auto result=recognizePaddle(image,fresh(),options);
        std::fprintf(stderr,"language %s: %s\n",id.toUtf8().constData(),text(groupOcrWords(image,result)).toUtf8().constData());
        if(result.isEmpty())throw std::runtime_error(("downloaded language model produced no text: "+id).toStdString());
        if(id=="arabic"||id=="devanagari")check(text(groupOcrWords(image,result))==samples.value(id),"Arabic logical order and Devanagari orientation fallback");
        languages.append(QJsonObject{{"language",id},{"expected",samples.value(id)},{"text",text(groupOcrWords(image,result))}});
    }
    releaseOcr();options.language="en";
    check(text(groupOcrWords(english,recognizePaddle(english,fresh(),options)))==initial,"runtime reload after language changes and idle release");
    releaseOcr();
    QTemporaryDir sandbox;check(sandbox.isValid(),"OCR fault fixture directory");
    for(auto item:ocrCatalog().value("assets").toArray()){
        const auto name=item.toObject().value("name").toString();const auto target=ocrAssetPath(sandbox.path(),name);
        QDir().mkpath(QFileInfo(target).absolutePath());check(QFile::copy(ocrAssetPath(directory,name),target),"copy OCR fault fixture");
    }
    OcrOptions fault{sandbox.path(),"en"};
    const auto windows=text(recognize(english,fresh()));
    check(!windows.isEmpty(),"Windows fallback fixture available");
    for(const QString name:{"en_PP-OCRv5_rec_mobile.onnx","en_PP-OCRv5_rec_mobile.txt","onnxruntime.dll","onnxruntime_providers_shared.dll"}){
        releaseOcr();const auto path=ocrAssetPath(sandbox.path(),name);QFile file(path);
        check(file.open(QIODevice::ReadWrite),"open corrupt fixture");const auto original=file.read(1);file.seek(0);file.write(QByteArray(1,char(original[0]^0xff)));file.close();
        bool rejected=false;try{recognizePaddle(english,fresh(),fault);}catch(const std::exception&){rejected=true;}
        check(rejected,"same-size corrupt OCR asset must be rejected before use");
        check(text(recognizeWithOcr(english,fresh(),fault))==windows,"corrupt assets fall back to Windows");
        releaseOcr();check(file.open(QIODevice::ReadWrite),"restore fixture");file.write(original);file.close();
    }
    fault.language="missing";check(text(recognizeWithOcr(english,fresh(),fault))==windows,"unknown language falls back to Windows");
    fault.directory=sandbox.path()+"/missing";fault.language="en";
    check(text(recognizeWithOcr(english,fresh(),fault))==windows,"missing assets fall back to Windows");
    check(text(groupOcrWords(english,recognizePaddle(english,fresh(),{sandbox.path(),"en"})))==initial,"runtime directory switch after faults");
    releaseOcr();
    std::puts(QJsonDocument(QJsonObject{{"passed",true},{"cancelMs",cancelMs},{"languages",languages},
        {"mousePhrase",true},{"hashRejection",true},{"fallback",true},{"runtimeReload",true}}).toJson(QJsonDocument::Compact).constData());return 0;
}
