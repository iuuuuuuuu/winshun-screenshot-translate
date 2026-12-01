"""Verify and stage exactly the declared optional OCR assets and their licenses."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

ROOT=Path(__file__).resolve().parents[1]

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--assets',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    manifest=json.loads((ROOT/'native/ocr-models.json').read_text(encoding='utf-8'))
    checks=[]
    for asset in manifest['assets']:
        source=args.assets/asset['name'];data=source.read_bytes()
        assert len(data)==asset['size'] and hashlib.sha256(data).hexdigest()==asset['sha256'],asset['name']
        shutil.copy2(source,args.output/asset['name']);checks.append(f"{asset['sha256']}  {asset['name']}\n")
    shutil.copy2(ROOT/'native/ocr-models.json',args.output/'ocr-models.json')
    with zipfile.ZipFile(args.output/'ocr-licenses.zip','w',zipfile.ZIP_DEFLATED) as archive:
        for name in ('ONNXRuntime-LICENSE','ONNXRuntime-ThirdPartyNotices.txt','PaddleOCR-Apache-2.0.txt','RapidOCR-Apache-2.0.txt'):
            archive.write(ROOT/'native/licenses'/name,name)
        archive.write(ROOT/'native/OCR.md','README.md')
    for name in ('ocr-models.json','ocr-licenses.zip'):
        checks.append(f"{hashlib.sha256((args.output/name).read_bytes()).hexdigest()}  {name}\n")
    (args.output/'SHA256SUMS.txt').write_text(''.join(checks),encoding='utf-8')
    print(json.dumps({'assets':len(manifest['assets']),'totalBytes':sum(a['size'] for a in manifest['assets']),'directory':str(args.output.resolve())}))

if __name__=='__main__':main()
