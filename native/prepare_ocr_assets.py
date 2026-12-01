"""Prepare pinned, redistributable OCR assets (developer tool; never runs in the plugin)."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import sys
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LANGUAGES = [
    ('en', '英文', 'English', 'en'),
    ('ch', '中文 / 日文 / 英文', 'Chinese / Japanese / English', 'ch'),
    ('korean', '韩文', 'Korean', 'korean'),
    ('latin', '拉丁字母（法德西葡意等）', 'Latin (French, German, Spanish, etc.)', 'latin'),
    ('eslav', '俄文 / 乌克兰文 / 白俄罗斯文', 'Russian / Ukrainian / Belarusian', 'eslav'),
    ('cyrillic', '其他西里尔字母', 'Other Cyrillic languages', 'cyrillic'),
    ('arabic', '阿拉伯字母', 'Arabic script', 'arabic'),
    ('devanagari', '天城文（印地语等）', 'Devanagari (Hindi, etc.)', 'devanagari'),
    ('el', '希腊文', 'Greek', 'el'),
    ('th', '泰文', 'Thai', 'th'),
    ('ta', '泰米尔文', 'Tamil', 'ta'),
    ('te', '泰卢固文', 'Telugu', 'te'),
]


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def fetch(url, path, expected=None):
    if path.exists() and ((expected and digest(path) == expected) or
                          (not expected and zipfile.is_zipfile(path))):
        return path
    print('Downloading', path.name, flush=True)
    temp = path.with_suffix(path.suffix + '.partial')
    if path.exists() and not expected:
        path.replace(temp)
    for attempt in range(6):
        start = temp.stat().st_size if temp.exists() else 0
        request = urllib.request.Request(url, headers={'Range': f'bytes={start}-'} if start else {})
        with urllib.request.urlopen(request, timeout=90) as response:
            resume = response.status == 206 and response.headers.get('Content-Range', '').startswith(f'bytes {start}-')
            if start and not resume:
                start = 0
            length = int(response.headers.get('Content-Length', '0'))
            with temp.open('ab' if resume else 'wb') as dest:
                shutil.copyfileobj(response, dest)
            if not length or temp.stat().st_size == start + length:
                break
    else:
        raise RuntimeError('Incomplete download: ' + path.name)
    if expected and digest(temp) != expected:
        raise RuntimeError('SHA-256 mismatch: ' + path.name)
    temp.replace(path)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=Path, default=ROOT/'native/vendor/rapidocr-models.yaml')
    parser.add_argument('--out', type=Path, default=ROOT/'.test-output/ocr-assets')
    parser.add_argument('--base-only', action='store_true')
    args = parser.parse_args()
    import yaml
    catalog = yaml.safe_load(args.catalog.read_text(encoding='utf-8'))['onnxruntime']['PP-OCRv5']
    args.out.mkdir(parents=True, exist_ok=True)
    urls = {}
    jobs = []
    def model(kind, key):
        row = catalog[kind][key]
        url, sha = row['model_dir'], row['SHA256']
        name = url.rsplit('/', 1)[1]
        urls[name] = url
        jobs.append((url, args.out/name, sha))
        return name
    detector = model('det', 'ch_PP-OCRv5_det_mobile')
    classifier = model('cls', 'ch_PP-LCNet_x0_25_textline_ori_cls_mobile')
    languages = []
    for code, zh, en, prefix in LANGUAGES[:1] if args.base_only else LANGUAGES:
        name = model('rec', prefix + '_PP-OCRv5_rec_mobile')
        languages.append(dict(id=code, name=zh, nameEn=en, model=name, dictionary=name.replace('.onnx', '.txt')))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda args: fetch(*args), jobs))
    # Microsoft's signed NuGet distribution includes the native CPU DLL and its C/C++ headers.
    runtime_url = 'https://api.nuget.org/v3-flatcontainer/microsoft.ml.onnxruntime/1.24.4/microsoft.ml.onnxruntime.1.24.4.nupkg'
    archive = fetch(runtime_url, args.out/'microsoft.ml.onnxruntime.1.24.4.nupkg')
    with archive.open('rb') as stream:
        sha512 = base64.b64encode(hashlib.file_digest(stream, 'sha512').digest()).decode()
    if sha512 != '9d1BXfyvyzp0YfEKCPAzfqIsG6j4r4Exbaq/dJYHWt0YGuyw3jyr6+vbn12jr75QdICq80t24RiUCQiMzFwurA==':
        raise RuntimeError('Microsoft NuGet archive SHA-512 mismatch')
    headers = ROOT/'native/vendor/onnxruntime'
    headers.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as package:
        for name in package.namelist():
            if name.startswith('build/native/include/') and name.endswith(('.h', '.hpp')):
                (headers/Path(name).name).write_bytes(package.read(name))
            if name.startswith('runtimes/win-x64/native/') and name.endswith('.dll'):
                target = args.out/Path(name).name
                target.write_bytes(package.read(name)); urls[target.name] = runtime_url
            if Path(name).name in ('LICENSE', 'LICENSE.txt', 'ThirdPartyNotices.txt'):
                target = ROOT/'native/licenses'/('ONNXRuntime-' + Path(name).name)
                target.write_bytes(package.read(name))
    import onnx
    for lang in languages:
        model_data = onnx.load(args.out/lang['model'])
        metadata = {m.key: m.value for m in model_data.metadata_props}
        chars = metadata['character']
        (args.out/lang['dictionary']).write_text(chars, encoding='utf-8')
        urls[lang['dictionary']] = urls[lang['model']] + '#metadata:character'
    assets = []
    for name, source in sorted(urls.items()):
        path = args.out/name
        assets.append(dict(name=name, size=path.stat().st_size, sha256=digest(path), source=source))
    manifest = dict(version=1, release='ocr-models-v1', runtimeVersion='1.24.4',
                    base=[a['name'] for a in assets if a['name'].endswith('.dll')] + [detector, classifier],
                    languages=languages, assets=assets,
                    runtimeArchive=dict(url=runtime_url, sha256=digest(archive)))
    target = args.out/'ocr-models.json' if args.base_only else ROOT/'native/ocr-models.json'
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({'manifest': str(target), 'assets': len(assets), 'bytes': sum(a['size'] for a in assets)}, ensure_ascii=True))


if __name__ == '__main__':
    main()
