"""生成复用 WinShun Qt 的原生安装包；Python 仅用于开发和发布。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, default=Path(tempfile.gettempdir())/'winshun-st-native-0410')
    parser.add_argument('--vs-root', type=Path, default=Path('D:/VisualStudio/Product'))
    parser.add_argument('--out', type=Path)
    parser.add_argument('--allow-dirty', action='store_true', help='仅本地验证允许未提交源码')
    args = parser.parse_args()
    subprocess.run([sys.executable, '-B', str(root/'native/build_ecdict.py')], check=True)
    manifest = json.loads((root/'plugin.json').read_text(encoding='utf-8'))
    version, plugin_id = manifest['version'], manifest['id']
    assert manifest['runtime']['program'] == 'ScreenshotTranslate.exe'
    assert manifest['runtime'].get('qt') == 'host'
    assert manifest['runtime']['qtVersion'] == '6.12.0'
    assert manifest['minWinShun'] == '0.23.0'
    assert 'elevated' in manifest['permissions']
    status = subprocess.check_output(['git', 'status', '--porcelain'], cwd=root, text=True).strip()
    dirty = bool(status)
    if dirty and not args.allow_dirty:
        parser.error('发布前请提交源码；本地验证可加 --allow-dirty\n' + status)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
    out = (args.out or root/f'dist/release-{version}').resolve()
    out.mkdir(parents=True, exist_ok=True)
    # Inherit the output directory's ACL so restricted-medium QA can also read
    # the staged package when the developer shell is elevated.
    stage = out/('stage-' + uuid.uuid4().hex)
    stage.mkdir()
    for name in ('ScreenshotTranslate.exe', 'ScreenshotTranslateApp.dll'):
        shutil.copy2(args.build/name, stage/name)
    for name in ('plugin.json', 'README.md', 'CHANGELOG.md', 'LICENSE', 'THIRD_PARTY_NOTICES.md'):
        shutil.copy2(root/name, stage/name)
    shutil.copytree(root/'native/licenses', stage/'licenses')
    (stage/'data').mkdir()
    shutil.copy2(root/'data/ecdict.json', stage/'data/ecdict.json')
    dictionary = out/'ecdict-39cfb967-v2.bin'
    shutil.copy2(root/'data/ecdict.bin', dictionary)
    dictionary_info = json.loads((root/'data/ecdict.json').read_text(encoding='utf-8'))
    assert hashlib.sha256(dictionary.read_bytes()).hexdigest() == dictionary_info['sha256']
    dictionary.with_suffix('.bin.sha256').write_text(dictionary_info['sha256']+'  '+dictionary.name+'\n', encoding='utf-8')
    (stage/'native').mkdir()
    shutil.copy2(root/'native/README.md', stage/'native/README.md')
    shutil.copy2(root/'native/OCR.md', stage/'native/OCR.md')
    shutil.copy2(root/'native/ocr-models.json', stage/'data/ocr-models.json')
    (stage/'.screenshots').mkdir()
    for name in ('word-0.4.5.png', 'settings-0.4.5.png', 'toolbar-0.4.5.png', 'ecdict-0.4.5.png',
                 'word-adaptive-0.4.6.png', 'text-adaptive-0.4.6.png',
                 'panel-word-0.4.9.png', 'panel-sentence-words-0.4.9.png', 'panel-chinese-candidates-0.4.10.png', 'panel-synonyms-0.4.10.png'):
        shutil.copy2(root/'.screenshots'/name, stage/'.screenshots'/name)
    (stage/'fonts').mkdir()
    shutil.copy2(root/'native/assets/AlibabaPuHuiTi-3-55-Regular.ttf', stage/'fonts/AlibabaPuHuiTi-3-55-Regular.ttf')
    shutil.copy2(root/'native/assets/Alibaba-LICENSE.txt', stage/'licenses/Alibaba-LICENSE.txt')
    crt_dirs = sorted((args.vs_root/'VC/Redist/MSVC').glob('*/x64/Microsoft.VC*.CRT'))
    if not crt_dirs:
        raise RuntimeError('未找到 Visual C++ x64 可分发运行库')
    for name in ('msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll'):
        shutil.copy2(crt_dirs[-1]/name, stage/name)
    (stage/'BUILD-INFO.json').write_text(json.dumps({
        'version': version, 'sourceCommit': commit, 'sourceDirty': dirty,
        'sourceUrl': f'https://github.com/iuuuuuuuu/winshun-screenshot-translate/tree/{commit}',
        'qtVersion': '6.12.0', 'qtBundled': False, 'qtProvider': 'host', 'minWinShun': '0.23.0', 'pythonRequired': False,
        'dictionaryBundled': False, 'dictionaryAsset': dictionary.name, 'dictionarySha256': dictionary_info['sha256'],
        'ocrBundled': False, 'ocrDefaultLanguage': 'en', 'ocrRelease': 'ocr-models-v1',
        'buildWorkflow': '原生构建与打包', 'runtime': 'Windows x64 / MSVC / WinShun host Qt 6.12.x',
    }, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    files = {p.relative_to(stage).as_posix(): p for p in stage.rglob('*') if p.is_file()}
    forbidden = [name for name in files if name.lower().startswith(('runtime/', 'qml/', 'platforms/', 'imageformats/'))
                 or Path(name).name.lower().startswith('qt6') or Path(name).name.lower() == 'qt.conf']
    assert not forbidden, '共享 Qt 包不能包含运行库或覆盖宿主路径：' + ', '.join(forbidden)
    oversized = [name for name, path in files.items() if path.stat().st_size > 64*1024*1024]
    assert not oversized, '超过插件库单文件大小限制：' + ', '.join(oversized)
    total = sum(p.stat().st_size for p in files.values())
    assert total <= 256*1024*1024, '超过插件库解压大小限制'
    package = out/f'{plugin_id}-{version}.wsplugin'
    with zipfile.ZipFile(package, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, file in sorted(files.items()):
            info = zipfile.ZipInfo(name, (2026, 11, 7, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, file.read_bytes(), compresslevel=9)
    sha = hashlib.sha256(package.read_bytes()).hexdigest()
    assert package.stat().st_size <= 64*1024*1024, '超过插件库压缩包大小限制'
    package.with_suffix(package.suffix+'.sha256').write_text(sha+'  '+package.name+'\n', encoding='utf-8')
    report = {'package': str(package), 'stage': str(stage), 'sha256': sha, 'size': package.stat().st_size,
              'unpackedSize': total, 'version': version, 'sourceCommit': commit, 'sourceDirty': dirty,
              'runtime': 'native-x64', 'pythonRequired': False, 'qtBundled': False, 'qtProvider': 'host', 'minWinShun': '0.23.0',
              'dictionaryBundled': False, 'dictionaryAsset': str(dictionary), 'dictionarySha256': dictionary_info['sha256'],
              'files': list(files), 'fileHashes': {n: hashlib.sha256(p.read_bytes()).hexdigest() for n,p in files.items()}}
    (out/'package.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('files','fileHashes')}, ensure_ascii=True))


if __name__ == '__main__':
    main()
