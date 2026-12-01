"""Compare real native OCR engines on a private desktop and verify word geometry."""
import argparse
import hashlib
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from test_native import launch, ROOT


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build',type=Path,required=True)
    parser.add_argument('--data',type=Path,required=True)
    parser.add_argument('--runtime',type=Path)
    parser.add_argument('--paddle-only',action='store_true',help='Do not require a Windows OCR language pack')
    parser.add_argument('--download',action='store_true',help='Install English through the real GitHub downloader')
    parser.add_argument('--download-all',action='store_true',help='Install all 12 packs and verify retry skips valid files')
    parser.add_argument('--self-test',action='store_true',help='Also test all installed languages, faults, cancellation and reload')
    parser.add_argument('--output',type=Path,default=ROOT/'.test-output/ocr-native-0443')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    build=args.build.resolve();data=args.data.resolve();out=args.output.resolve()
    if args.download or args.download_all:
        data.mkdir(parents=True,exist_ok=True)
        options=['--ocr-download',str(data),'--ocr-download-language','all' if args.download_all else 'en']
        launch(build/'native_tests.exe',options,data,out/'download')
        if args.download_all:
            catalog=json.loads((ROOT/'native/ocr-models.json').read_text(encoding='utf-8'))
            names=set(catalog['base'])
            for language in catalog['languages']:names.update((language['model'],language['dictionary']))
            assets={row['name']:row for row in catalog['assets']}
            paths={name:data/'ocr'/catalog['release']/name for name in names}
            for name,path in paths.items():
                assert path.stat().st_size==assets[name]['size'] and hashlib.sha256(path.read_bytes()).hexdigest()==assets[name]['sha256'],name
            modified={name:path.stat().st_mtime_ns for name,path in paths.items()}
            launch(build/'native_tests.exe',options,data,out/'download-again')
            retry=json.loads((out/'download-again/stdout.jsonl').read_text(encoding='utf-8'))
            assert retry['downloadedBytes']==0 and modified=={name:path.stat().st_mtime_ns for name,path in paths.items()},retry
            # A same-length damaged file must not be mistaken for a verified download.
            repair_name=next(row['dictionary'] for row in catalog['languages'] if row['id']=='en')
            repair_path=paths[repair_name];original=repair_path.read_bytes()
            try:
                repair_path.write_bytes(bytes([original[0]^1])+original[1:])
                launch(build/'native_tests.exe',options,data,out/'download-repair')
                repaired=json.loads((out/'download-repair/stdout.jsonl').read_text(encoding='utf-8'))
                assert repaired['downloadedBytes']==len(original) and repair_path.read_bytes()==original,repaired
                assert all(path.stat().st_mtime_ns==modified[name] for name,path in paths.items() if name!=repair_name)
            finally:
                if repair_path.read_bytes()!=original:repair_path.write_bytes(original)
            print(json.dumps({'allLanguageFilesVerified':len(names),'verifiedFilesSkippedOnRetry':True,'damagedFileRepaired':True}),flush=True)
    if args.self_test:
        launch(build/'native_tests.exe',['--paddle-selftest',str(data)],data,out/'self-test')
        result=json.loads((out/'self-test/stdout.jsonl').read_text(encoding='utf-8'))
        assert result.get('hashRejection') and result.get('runtimeReload') and result.get('languages'),result
        print(json.dumps(result,ensure_ascii=True),flush=True)
    expected='Parallel requests keep both results.\nThe rate is 0.2 and the count is 02.\nRead this sentence and preserve its layout.'
    fixtures=[]
    for size in (14,20):
        for dark in (False,True):
            image=Image.new('RGB',(600,140),'#1f1f1f' if dark else 'white')
            ImageDraw.Draw(image).multiline_text((16,12),expected,font=ImageFont.truetype('C:/Windows/Fonts/segoeui.ttf',size),
                                               fill='white' if dark else '#111111',spacing=10)
            path=out/f'english-{size}-{int(dark)}.png';image.save(path);fixtures.append((path,expected))
    image=Image.new('RGB',(600,2500),'#1f1f1f');draw=ImageDraw.Draw(image);font=ImageFont.truetype('C:/Windows/Fonts/segoeui.ttf',20)
    lines=[]
    for index,y in enumerate(range(18,2460,60)):
        text=f'Line {index:02d}: Keep the complete sentence.';lines.append(text);draw.text((16,y),text,font=font,fill='white')
    path=out/'long.png';image.save(path);fixtures.append((path,'\n'.join(lines)))
    path=out/'rotated.png';Image.open(out/'english-20-0.png').rotate(6,expand=True,fillcolor='white').save(path);fixtures.append((path,expected))
    path=out/'upside-down.png';Image.open(out/'english-20-0.png').rotate(180).save(path);fixtures.append((path,expected))
    fixtures.append((ROOT/'native/fixtures/ocr-wrapped-english.png','Please translate this whole sentence across three lines.'))
    historical=ROOT/'.test-output/ocr-page-0428-fixtures/capture.png'
    if historical.exists():fixtures.append((historical,None))
    report=[]
    for path,want in fixtures:
        for engine in ('paddle',) if args.paddle_only else ('paddle','windows'):
            dest=out/(path.stem+'-'+engine)
            options=['--ocr-image',str(path)]
            if engine=='paddle':options+=['--paddle-data',str(data)]
            launch(build/'native_tests.exe',options,data,dest)
            result=json.loads((dest/'stdout.jsonl').read_text(encoding='utf-8'))
            text=' '.join(row['text'] for row in result['blocks']);words=result['words']
            width,height=Image.open(path).size
            geometry=all(0<=w['box'][0]<width and 0<=w['box'][1]<height and w['box'][2]>0 and w['box'][3]>0
                         and w['box'][0]+w['box'][2]<=width+.01 and w['box'][1]+w['box'][3]<=height+.01 for w in words)
            item=dict(image=path.name,engine=engine,coldMs=result['rawMs'],warmMs=result['groupedMs'],text=text,
                      geometry=geometry,exact=(' '.join(text.split())==' '.join(want.split())) if want else None)
            report.append(item);print(json.dumps(item,ensure_ascii=True),flush=True)
            (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            if engine=='paddle':
                assert geometry, item
                if want:assert item['exact'],item
    print(json.dumps({'cases':len(report),'report':str(out/'report.json')}))


if __name__=='__main__':main()
