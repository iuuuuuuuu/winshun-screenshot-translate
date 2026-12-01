# Optional local OCR

The plugin defaults to the English PP-OCRv5 mobile recognizer. Users download the
English pack or select another language under Settings → Text recognition (OCR).
The compact **Download all** button beside the current-language selector installs all 12 packs.
Click the current language to expand a two-column picker; choosing a language collapses it.
It shows the remaining download size, skips existing files only after checksum
verification, and downloads shared files once. Progress and cancellation appear only while downloading. Canceling keeps completed files; clicking again fills missing or
damaged files. Once installed, **Repair all** checks every file.
Downloading all packs does not change the recognition language or engine, and does
not enable automatic language selection. English remains the default.
Selection takes effect on Save. No models, ONNX Runtime DLLs or Python are bundled.
Missing models, checksum failures and recognition errors fall back to Windows OCR;
Windows must have a suitable OCR language installed for that fallback to work.

The English download is 27,937,839 bytes, including the CPU runtime, shared detection
and orientation models, English recognition and character dictionary. All 12 language
packs share their common files and total 129,666,877 bytes. Sizes use decimal MB.

## Provenance and licenses

- PP-OCRv5 models: PaddlePaddle/PaddleOCR, Apache-2.0. ONNX conversions distributed by
  RapidAI/RapidOCR, Apache-2.0, ModelScope revision `v3.10.0`.
- RapidOCR model catalog: commit `14d12ff9cc7f7c8354871e49811bd9fbde4860b0`.
  `ocr-models.json` records the original URL, exact length and SHA-256 of each asset.
- Character dictionaries are extracted unchanged from each ONNX model's `character`
  metadata. UTF-8 files retain the same license as their model.
- ONNX Runtime CPU 1.24.4, Windows x64: Microsoft, MIT. Native DLLs and C/C++ headers
  are extracted unchanged from the official `Microsoft.ML.OnnxRuntime` NuGet package.
  The archive URL and SHA-256 are recorded in `ocr-models.json`; the preparation script
  also pins Microsoft's SHA-512. Its third-party notice is retained.
- Native Qt preprocessing, connected-component/PCA text boxes, CTC word geometry,
  tiling and app integration are implemented in this repository. The processing steps
  follow PaddleOCR/RapidOCR; this is not the Python RapidOCR runtime.
  Arabic visual-order decoding follows PaddleOCR's `pred_reverse`; Arabic text keeps
  a detected line rectangle so left-to-right word grouping cannot reverse it again.

Full license texts: `licenses/PaddleOCR-Apache-2.0.txt`,
`licenses/RapidOCR-Apache-2.0.txt`, `licenses/ONNXRuntime-LICENSE` and
`licenses/ONNXRuntime-ThirdPartyNotices.txt`. Installed plugin paths omit `native/`.
The model release includes these notices and license texts in `ocr-licenses.zip`.

## Distribution and verification

Immutable release: `ocr-models-v1` in `iuuuuuuuu/winshun-screenshot-translate`.
The plugin uses only GitHub release URLs and approved GitHub asset redirects over
HTTPS. Downloads use the common proxy, atomic file replacement, SHA-256 and length
checks, progress and cancellation. Shared files are reused only after verification.
DLLs, models and dictionaries are rehashed before loading and kept open without write
or delete sharing while loaded. The DLL path is absolute and checked after loading.

The preparation script is a developer tool requiring `onnx` and `PyYAML`:

```powershell
python native/prepare_ocr_assets.py --catalog native/vendor/rapidocr-models.yaml --out .test-output/ocr-assets
```

Native regression (Pillow is needed only by this developer test):

```powershell
python native/test_ocr.py --build <build> --data <scratch-data> --runtime <WinShun> --download --paddle-only
python native/test_ocr.py --build <build> --data <scratch-data> --runtime <WinShun> --download-all --paddle-only
python native/test_ocr.py --build <build> --data <all-language-data> --runtime <WinShun> --self-test
python native/test_native.py --build <build> --runtime <WinShun> --ocr-settings
```

Tests cover English in two sizes and both themes, long overlapping tiles, tilted and
upside-down text, wrapped paragraphs, word positions, mouse phrases, actual model
loads, cancellation, runtime reload, checksum rejection and Windows fallback.
The all-language download check verifies every asset's size and SHA-256, then repeats
the request and checks that no bytes are downloaded or verified files rewritten.
It also damages a character dictionary without changing its length and verifies
that another batch request repairs only that file.
Core/UI checks cover deduplicated remaining size, batch cancellation, disabled
overlapping download buttons, and unchanged recognition-language selection.
Synthetic tests and repository fixtures are not an accuracy guarantee for every
language or screenshot. Small icons and ambiguous glyphs can still be misread.
