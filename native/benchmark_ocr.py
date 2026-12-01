"""Developer comparison: pinned PP-OCRv5 models on preserved screenshots."""
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'.test-output/ocr-python'))
from rapidocr import RapidOCR
from PIL import Image, ImageDraw, ImageFont

out = ROOT/'.test-output/ocr-comparison-0443'
out.mkdir(parents=True, exist_ok=True)
assets = ROOT/'.test-output/ocr-assets'
samples = [ROOT/'native/fixtures/ocr-wrapped-english.png', ROOT/'native/fixtures/ocr-spaces.png',
           ROOT/'.test-output/ocr-page-0428-fixtures/capture.png']
expected = 'Parallel requests keep both results.\nThe rate is 0.2 and the count is 02.\nRead this sentence and preserve its layout.'
for size in (14, 20):
    for dark in (False, True):
        image = Image.new('RGB', (600, 140), '#1f1f1f' if dark else 'white')
        draw = ImageDraw.Draw(image)
        draw.multiline_text((16, 12), expected, font=ImageFont.truetype('C:/Windows/Fonts/segoeui.ttf', size),
                            fill='white' if dark else '#111111', spacing=10)
        path = out/f'english-{size}-{int(dark)}.png'; image.save(path); samples.append(path)
ocr = RapidOCR(params={
    'Global.font_path': str(ROOT/'native/assets/AlibabaPuHuiTi-3-55-Regular.ttf'),
    'Det.model_path': str(assets/'ch_PP-OCRv5_det_mobile.onnx'),
    'Cls.model_path': str(assets/'ch_PP-LCNet_x0_25_textline_ori_cls_mobile.onnx'),
    'Cls.cls_image_shape': [3, 80, 160],
    'Rec.model_path': str(assets/'en_PP-OCRv5_rec_mobile.onnx'),
    'EngineConfig.onnxruntime.intra_op_num_threads': 2,
    'EngineConfig.onnxruntime.inter_op_num_threads': 1,
    'Global.use_cls': False,
    'Global.return_word_box': True,
})
report = []
for path in samples:
    start = time.perf_counter(); result = ocr(str(path))
    row = dict(image=str(path), ms=round((time.perf_counter()-start)*1000), text=list(result.txts or []))
    if path.parent == out: row['expected'] = expected
    report.append(row); print(json.dumps(row, ensure_ascii=True), flush=True)
(out/'rapidocr.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
