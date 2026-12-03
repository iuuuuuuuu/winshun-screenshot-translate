// PP-OCR preprocessing / CTC decoding follows PaddleOCR and RapidOCR (Apache-2.0).
// This implementation uses Qt image operations and the dynamically loaded ORT CPU API.
#include "Ocr.h"
#define ORT_API_MANUAL_INIT
#include "vendor/onnxruntime/onnxruntime_cxx_api.h"
#include <QCryptographicHash>
#include <QFile>
#include <QFileInfo>
#include <QPolygonF>
#include <QPainter>
#include <QTransform>
#include <QElapsedTimer>
#include <algorithm>
#include <array>
#include <cmath>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <vector>

namespace st {
namespace {
void canceled(Cancel cancel){if(cancel->load())throw std::runtime_error("已取消识别");}
struct VerifiedFile {
    HANDLE handle=INVALID_HANDLE_VALUE;
    VerifiedFile(const QString& directory,const QString& name){
        const auto path=ocrAssetPath(directory,name);QJsonObject expected;
        for(auto item:ocrCatalog().value("assets").toArray())if(item.toObject().value("name").toString()==name)expected=item.toObject();
        // Deny replacement and writes from checksum through model/session use.
        handle=CreateFileW(reinterpret_cast<LPCWSTR>(path.utf16()),GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,nullptr);
        if(handle==INVALID_HANDLE_VALUE)throw std::runtime_error("无法打开 OCR 文件，请重新下载");
        QCryptographicHash hash(QCryptographicHash::Sha256);std::array<char,65536> bytes;DWORD count=0;
        LARGE_INTEGER size{};bool valid=GetFileSizeEx(handle,&size)&&size.QuadPart==expected.value("size").toInteger(-1);
        while(valid){if(!ReadFile(handle,bytes.data(),DWORD(bytes.size()),&count,nullptr)){valid=false;break;}
            if(!count)break;hash.addData(QByteArrayView(bytes.data(),count));}
        valid=valid&&hash.result().toHex()==expected.value("sha256").toString().toLatin1();
        if(!valid){CloseHandle(handle);handle=INVALID_HANDLE_VALUE;throw std::runtime_error("OCR 文件校验失败，请重新下载");}
    }
    ~VerifiedFile(){if(handle!=INVALID_HANDLE_VALUE)CloseHandle(handle);}
    VerifiedFile(const VerifiedFile&)=delete;
};
struct Runtime {
    std::vector<std::unique_ptr<VerifiedFile>> pins;
    HMODULE module=nullptr;
    std::unique_ptr<Ort::Env> env;
    Runtime(const QString& directory){
        for(auto name:ocrCatalog().value("base").toArray())if(name.toString().endsWith(".dll"))pins.push_back(std::make_unique<VerifiedFile>(directory,name.toString()));
        const auto path=QFileInfo(ocrAssetPath(directory,"onnxruntime.dll")).absoluteFilePath();
        module=LoadLibraryExW(reinterpret_cast<LPCWSTR>(path.utf16()),nullptr,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_SYSTEM32);
        if(!module)throw std::runtime_error("OCR 运行库加载失败，请重新下载");
        wchar_t loaded[32768]{};GetModuleFileNameW(module,loaded,32768);
        if(QFileInfo(QString::fromWCharArray(loaded)).canonicalFilePath().compare(QFileInfo(path).canonicalFilePath(),Qt::CaseInsensitive)!=0){
            FreeLibrary(module);module=nullptr;throw std::runtime_error("OCR 运行库路径不匹配");}
        auto entry=reinterpret_cast<decltype(&OrtGetApiBase)>(GetProcAddress(module,"OrtGetApiBase"));
        const auto api=entry?entry()->GetApi(ORT_API_VERSION):nullptr;
        if(!api){FreeLibrary(module);module=nullptr;throw std::runtime_error("OCR 运行库版本不兼容");}
        Ort::InitApi(api);env=std::make_unique<Ort::Env>(ORT_LOGGING_LEVEL_ERROR,"WinShun OCR");
    }
    ~Runtime(){env.reset();if(module)FreeLibrary(module);}
};
struct Network {
    std::unique_ptr<VerifiedFile> pin;
    Ort::Session session{nullptr};
    std::string input,output;
    Network(Runtime& runtime,const QString& directory,const QString& name){
        pin=std::make_unique<VerifiedFile>(directory,name);Ort::SessionOptions options;
        options.SetIntraOpNumThreads(2);options.SetInterOpNumThreads(1);options.DisableCpuMemArena();
        options.SetGraphOptimizationLevel(GraphOptimizationLevel::ORT_ENABLE_ALL);
        auto path=ocrAssetPath(directory,name).toStdWString();session=Ort::Session(*runtime.env,path.c_str(),options);
        Ort::AllocatorWithDefaultOptions allocator;
        input=session.GetInputNameAllocated(0,allocator).get();output=session.GetOutputNameAllocated(0,allocator).get();
    }
    Ort::Value run(std::vector<float>& pixels,int height,int width,Cancel cancel){
        canceled(cancel);std::array<int64_t,4> shape{1,3,height,width};
        auto memory=Ort::MemoryInfo::CreateCpu(OrtArenaAllocator,OrtMemTypeDefault);
        auto tensor=Ort::Value::CreateTensor<float>(memory,pixels.data(),pixels.size(),shape.data(),shape.size());
        Ort::RunOptions options;std::mutex mutex;std::condition_variable cv;bool finished=false;
        // Terminate the running ORT operation, not just the next line of OCR.
        std::thread watcher([&]{std::unique_lock lock(mutex);while(!finished){
            if(cancel->load()){try{options.SetTerminate();}catch(...){}return;}
            cv.wait_for(lock,std::chrono::milliseconds(10));}});
        struct Join{std::thread& thread;std::mutex& mutex;std::condition_variable& cv;bool& finished;
            ~Join(){{std::lock_guard lock(mutex);finished=true;}cv.notify_one();thread.join();}} join{watcher,mutex,cv,finished};
        const char* inputs[]{input.c_str()};const char* outputs[]{output.c_str()};
        auto result=session.Run(options,inputs,&tensor,1,outputs,1);canceled(cancel);return std::move(result.front());
    }
};
std::vector<float> tensorImage(const QImage& source,int height,int width,int contentWidth=0)
{
    if(!contentWidth)contentWidth=width;
    const auto image=source.scaled(contentWidth,height,Qt::IgnoreAspectRatio,Qt::SmoothTransformation).convertToFormat(QImage::Format_RGB32);
    std::vector<float> pixels(size_t(3)*width*height,0);
    for(int y=0;y<height;++y){const auto row=reinterpret_cast<const QRgb*>(image.constScanLine(y));
        for(int x=0;x<contentWidth;++x){const auto p=row[x];const auto i=size_t(y)*width+x;
            pixels[i]=qBlue(p)/127.5f-1.f;pixels[size_t(width)*height+i]=qGreen(p)/127.5f-1.f;pixels[size_t(width)*height*2+i]=qRed(p)/127.5f-1.f;}}
    return pixels;
}
struct Quad {QPointF origin,u,v;double width,height;};
QRectF bounds(const Quad& q,double left=0,double right=1)
{
    QPolygonF polygon;polygon<<q.origin+q.u*(q.width*left)<<q.origin+q.u*(q.width*right)
        <<q.origin+q.u*(q.width*right)+q.v*q.height<<q.origin+q.u*(q.width*left)+q.v*q.height;
    return polygon.boundingRect();
}
QList<Quad> detect(Network& detector,const QImage& source,Cancel cancel)
{
    // Tiles keep the smallest glyphs at source resolution even in long screenshots.
    const double scale=std::min(2.,1280./std::max(source.width(),source.height()));
    const int width=std::max(32,qRound(source.width()*scale/32)*32),height=std::max(32,qRound(source.height()*scale/32)*32);
    auto pixels=tensorImage(source,height,width);auto output=detector.run(pixels,height,width,cancel);
    const auto shape=output.GetTensorTypeAndShapeInfo().GetShape();
    if(shape.size()!=4||shape[2]<1||shape[3]<1||shape[2]*shape[3]>4*1024*1024)throw std::runtime_error("OCR 检测结果无效");
    const int h=int(shape[2]),w=int(shape[3]);const auto* scores=output.GetTensorData<float>();
    std::vector<unsigned char> bitmap(size_t(w)*h);std::vector<int> queue;QList<Quad> boxes;
    for(int y=0;y<h;++y)for(int x=0;x<w;++x){
        // Match the 2x2 dilation in the reference DB postprocessor.
        bool on=false;for(int yy=std::max(0,y-1);yy<=y&&!on;++yy)for(int xx=std::max(0,x-1);xx<=x;++xx)on|=scores[yy*w+xx]>.3f;
        bitmap[size_t(y)*w+x]=on;
    }
    for(int start=0;start<w*h;++start){
        if(!bitmap[start])continue;canceled(cancel);queue.clear();queue.push_back(start);bitmap[start]=0;
        double sx=0,sy=0,sxx=0,syy=0,sxy=0,score=0;int confident=0;
        for(size_t head=0;head<queue.size();++head){const int p=queue[head],x=p%w,y=p/w;
            sx+=x;sy+=y;sxx+=x*x;syy+=y*y;sxy+=x*y;if(scores[p]>.3){score+=scores[p];++confident;}
            for(int yy=std::max(0,y-1);yy<=std::min(h-1,y+1);++yy)for(int xx=std::max(0,x-1);xx<=std::min(w-1,x+1);++xx){
                int next=yy*w+xx;if(bitmap[next]){bitmap[next]=0;queue.push_back(next);}}
        }
        if(queue.size()<6||!confident||score/confident<.5)continue;
        const double n=double(queue.size()),cx=sx/n,cy=sy/n;
        double angle=.5*std::atan2(2*(sxy/n-cx*cy),sxx/n-cx*cx-(syy/n-cy*cy));
        QPointF u(std::cos(angle),std::sin(angle)),v(-u.y(),u.x());
        double minU=1e9,maxU=-1e9,minV=1e9,maxV=-1e9;
        for(int p:queue){const double x=p%w,y=p/w,a=x*u.x()+y*u.y(),b=x*v.x()+y*v.y();
            minU=std::min(minU,a);maxU=std::max(maxU,a);minV=std::min(minV,b);maxV=std::max(maxV,b);}
        double bw=maxU-minU+1,bh=maxV-minV+1;if(bw<3||bh<3)continue;
        // DB unclip: expand the shrunken text band by area * 1.6 / perimeter.
        const double pad=bw*bh*1.6/(2*(bw+bh));minU-=pad;minV-=pad;bw+=2*pad;bh+=2*pad;
        const double xs=double(source.width())/w,ys=double(source.height())/h;
        auto project=[&](QPointF p){return QPointF(p.x()*xs,p.y()*ys);};
        auto du=project(u),dv=project(v);double ul=std::hypot(du.x(),du.y()),vl=std::hypot(dv.x(),dv.y());
        Quad q{project(u*minU+v*minV),du/ul,dv/vl,bw*ul,bh*vl};
        // Keep normal horizontal text in left-to-right pixel order.
        if(q.u.x()<0){q.origin+=q.u*q.width+q.v*q.height;q.u=-q.u;q.v=-q.v;}
        boxes<<q;
        if(boxes.size()>4096)throw std::runtime_error("截图文字区域过多，请分段截图");
    }
    std::sort(boxes.begin(),boxes.end(),[](const Quad& a,const Quad& b){auto x=bounds(a),y=bounds(b);return x.top()==y.top()?x.left()<y.left():x.top()<y.top();});
    return boxes;
}
QImage cropQuad(const QImage& source,const Quad& q)
{
    QImage crop(std::max(2,qRound(q.width)),std::max(2,qRound(q.height)),QImage::Format_RGB32);crop.fill(Qt::white);
    QTransform transform(q.u.x(),q.u.y(),q.v.x(),q.v.y(),q.origin.x(),q.origin.y());
    QPainter painter(&crop);painter.setRenderHint(QPainter::SmoothPixmapTransform);painter.setTransform(transform.inverted());painter.drawImage(0,0,source);return crop;
}
QRect textInkBounds(const QImage& crop,QRect region)
{
    region=region.intersected(crop.rect());if(region.isEmpty())return {};
    // DB detection deliberately pads its text band. That margin is useful to
    // the recognizer, but it is not glyph height (especially for a lone "s").
    // Measure visible ink in the deskewed source before mapping word geometry.
    std::array<int,256> histogram{};
    for(int y=region.top();y<=region.bottom();++y)for(int x=region.left();x<=region.right();++x)
        ++histogram[qGray(crop.pixel(x,y))];
    const int background=int(std::max_element(histogram.begin(),histogram.end())-histogram.begin());
    QRect ink;
    for(int y=region.top();y<=region.bottom();++y)for(int x=region.left();x<=region.right();++x)
        if(std::abs(qGray(crop.pixel(x,y))-background)>40)ink=ink.united(QRect(x,y,1,1));
    return ink;
}
Block inkWord(const QImage& crop,const QImage& image,const Quad& quad,const QString& text,
    double left,double right,int line,bool spaceBefore,bool rotated)
{
    const auto ink=textInkBounds(crop,QRect(int(std::floor(left*crop.width())),0,
        int(std::ceil(right*crop.width()))-int(std::floor(left*crop.width())),crop.height()));
    if(ink.isEmpty()){
        const auto box=bounds(quad,rotated?1-right:left,rotated?1-left:right).intersected(QRectF(image.rect()));
        return {text,box,std::min(quad.height,box.height()),line,0,spaceBefore,rotated?180:0};
    }
    double a=double(ink.left())/crop.width(),b=double(ink.right()+1)/crop.width();
    double top=double(ink.top())/crop.height(),bottom=double(ink.bottom()+1)/crop.height();
    if(rotated){const auto oldA=a,oldTop=top;a=1-b;b=1-oldA;top=1-bottom;bottom=1-oldTop;}
    auto tight=quad;tight.origin+=quad.v*(top*quad.height);tight.height=(bottom-top)*quad.height;
    return {text,bounds(tight,a,b).intersected(QRectF(image.rect())),tight.height,line,0,spaceBefore,rotated?180:0};
}
struct Engine {
    // Runtime is retained until all sessions are destroyed; this also pins DLLs.
    std::shared_ptr<Runtime> runtime;
    std::unique_ptr<Network> detector,classifier,recognizer;
    std::unique_ptr<VerifiedFile> dictionaryPin;
    QStringList alphabet;
    bool arabic=false;
    Engine(const OcrOptions& options,std::shared_ptr<Runtime> rt):runtime(std::move(rt)){
        QJsonObject language;for(auto item:ocrCatalog().value("languages").toArray())if(item.toObject().value("id").toString()==options.language)language=item.toObject();
        if(language.isEmpty())throw std::runtime_error("未知的 OCR 语言");
        arabic=options.language=="arabic";
        detector=std::make_unique<Network>(*runtime,options.directory,"ch_PP-OCRv5_det_mobile.onnx");
        classifier=std::make_unique<Network>(*runtime,options.directory,"ch_PP-LCNet_x0_25_textline_ori_cls_mobile.onnx");
        recognizer=std::make_unique<Network>(*runtime,options.directory,language.value("model").toString());
        const auto name=language.value("dictionary").toString();dictionaryPin=std::make_unique<VerifiedFile>(options.directory,name);
        QFile file(ocrAssetPath(options.directory,name));if(!file.open(QIODevice::ReadOnly))throw std::runtime_error("OCR 字符表不可用");
        auto text=QString::fromUtf8(file.readAll()).replace("\r\n","\n");if(text.endsWith('\n'))text.chop(1);
        alphabet=text.split('\n');alphabet.prepend(QString());alphabet.append(" ");
    }
    QList<Block> read(const QImage& image,const Quad& quad,Cancel cancel,int line,bool orient=true){
        auto crop=cropQuad(image,quad);bool rotated=false;
        // The v5 orientation model uses [3,80,160], unlike the old 48x192 classifier.
        const int clsWidth=std::min(160,std::max(1,int(std::ceil(80.*crop.width()/crop.height()))));
        auto clsPixels=tensorImage(crop,80,160,clsWidth);auto cls=classifier->run(clsPixels,80,160,cancel);
        const auto count=cls.GetTensorTypeAndShapeInfo().GetElementCount();
        if(orient&&count==2){const auto p=cls.GetTensorData<float>();if(p[1]>.9&&p[1]>p[0]){crop=crop.transformed(QTransform().rotate(180));rotated=true;}}
#ifdef ST_SELECTION_COPY_TESTS
        const auto debug=qEnvironmentVariable("ST_OCR_DEBUG");
        if(!debug.isEmpty()){crop.save(debug+"/crop-"+QString::number(alphabet.size())+".png");
            std::fprintf(stderr,"ocr crop classes=%lld rotated=%d shape=%d,%d\n",static_cast<long long>(alphabet.size()),rotated,crop.width(),crop.height());}
#endif
        const int contentWidth=std::max(1,int(std::ceil(48.*crop.width()/crop.height()))),width=std::max(320,contentWidth);
        if(width>16384)throw std::runtime_error("单行文字过长，请分段截图");
        auto pixels=tensorImage(crop,48,width,contentWidth);auto result=recognizer->run(pixels,48,width,cancel);
        const auto shape=result.GetTensorTypeAndShapeInfo().GetShape();
        if(shape.size()!=3||shape[0]!=1||shape[2]!=alphabet.size())throw std::runtime_error("OCR 字符表与模型不匹配");
        const int steps=int(shape[1]),classes=int(shape[2]);const auto data=result.GetTensorData<float>();
        struct Character{QString text;int step;float score;};QList<Character> chars;int previous=-1;
        for(int t=0;t<steps;++t){const auto row=data+size_t(t)*classes;int best=int(std::max_element(row,row+classes)-row);
            if(best&&best!=previous)chars.append({alphabet[best],t,row[best]});previous=best;}
        if(chars.isEmpty())return rotated?read(image,quad,cancel,line,false):QList<Block>{};double score=0;for(const auto& c:chars)score+=c.score;
#ifdef ST_SELECTION_COPY_TESTS
        if(!debug.isEmpty()){QString decoded;for(const auto& c:chars)decoded+=c.text;std::fprintf(stderr,"ocr decoded %.3f %s\n",score/chars.size(),decoded.toUtf8().constData());}
#endif
        // Some scripts (notably Devanagari's headline) can fool the shared
        // orientation classifier. Retry the original pixels if the rotated
        // recognizer is uncertain, rather than discarding an otherwise clear line.
        if(score/chars.size()<.5)return rotated?read(image,quad,cancel,line,false):QList<Block>{};
        // The Arabic model emits visual-order characters. PaddleOCR reverses
        // non-ASCII tokens while keeping Latin/numeric runs intact. Preserve
        // the detected line as one geometry block so grouping cannot undo it.
        if(arabic){
            QStringList parts;QString latin;
            for(const auto& c:chars)for(auto ch:c.text){
                const auto u=ch.unicode();const bool ascii=(u>='a'&&u<='z')||(u>='A'&&u<='Z')||(u>='0'&&u<='9')||QString(" :*./%+-").contains(ch);
                if(ascii)latin+=ch;
                else{if(!latin.isEmpty()){parts<<latin;latin.clear();}parts<<QString(ch);}
            }
            if(!latin.isEmpty())parts<<latin;std::reverse(parts.begin(),parts.end());
            return {inkWord(crop,image,quad,parts.join(""),0,1,line,false,rotated)};
        }
        QList<Block> words;QString text;int first=-1,last=-1;bool separated=false,spaceBefore=false;
        const double extent=double(contentWidth)/width*steps;
        auto flush=[&]{if(text.isEmpty())return;
            double a=std::clamp((chars[first].step-.8)/extent,0.,1.),b=std::clamp((chars[last].step+1.2)/extent,a,1.);
            auto word=inkWord(crop,image,quad,text,a,b,line,spaceBefore,rotated);
            if(!word.box.isEmpty())words.append(word);text.clear();first=last=-1;};
        for(int i=0;i<chars.size();++i){const auto& c=chars[i];
            if(c.text.trimmed().isEmpty()){flush();separated=true;continue;}
            const bool cjk=c.text.front().script()==QChar::Script_Han||c.text.front().script()==QChar::Script_Hiragana||c.text.front().script()==QChar::Script_Katakana;
            if(cjk)flush();if(first<0){first=i;spaceBefore=separated;separated=false;}last=i;text+=c.text;if(cjk)flush();
        }flush();return words;
    }
};
std::timed_mutex engineMutex;
std::shared_ptr<Runtime> runtime;
std::unique_ptr<Engine> engine;
QString engineKey,runtimeDirectory;
}
void releaseOcr(){std::unique_lock lock(engineMutex,std::try_to_lock);if(lock.owns_lock()){engine.reset();engineKey.clear();runtime.reset();runtimeDirectory.clear();}}
QList<Block> recognizePaddle(const QImage& source,Cancel cancel,const OcrOptions& options)
{
    if(source.isNull())return {};canceled(cancel);std::unique_lock lock(engineMutex,std::defer_lock);
    while(!lock.try_lock_for(std::chrono::milliseconds(25)))canceled(cancel);
    canceled(cancel);const auto key=options.directory+"\n"+options.language;
    if(!engine||engineKey!=key){engine.reset();if(runtimeDirectory!=options.directory){runtime.reset();runtimeDirectory.clear();}
        if(!runtime){runtime=std::make_shared<Runtime>(options.directory);runtimeDirectory=options.directory;}
        engine=std::make_unique<Engine>(options,runtime);engineKey=key;}
    QList<Block> words;int line=1;
    constexpr int tile=1200,overlap=160;
    for(int y=0;y<source.height();y+=tile-overlap)for(int x=0;x<source.width();x+=tile-overlap){
        canceled(cancel);const QRect rect(x,y,std::min(tile,source.width()-x),std::min(tile,source.height()-y));
        auto image=source.copy(rect);auto boxes=detect(*engine->detector,image,cancel);
        for(const auto& quad:boxes){canceled(cancel);auto local=engine->read(image,quad,cancel,line++);
            for(auto word:local){word.box.translate(x,y);bool duplicate=false;
                for(auto& before:words){const auto intersection=word.box.intersected(before.box);
                    if(intersection.width()*intersection.height()>.55*std::min(word.box.width()*word.box.height(),before.box.width()*before.box.height())){
                        if(word.text.size()>before.text.size())before=word;duplicate=true;break;}}
                if(!duplicate)words<<word;}
        }
    }
    // Shared row grouping handles tiles, neighbouring detection boxes and columns.
    for(auto& word:words)word.ocrLine=0;
    return filterUiIcons(source,words);
}
}
