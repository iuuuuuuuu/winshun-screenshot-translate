"""Native runtime QA. Private desktops, synthetic input and local service fixtures.

Python is the development harness only. Child PATH contains Windows and the
selected Qt runtime; shipped modules do not import Python/PySide. Public
packages must pass --runtime with the WinShun 0.23+ host runtime directory.
"""
import ctypes
from ctypes import wintypes as w
import http.server
import json
import hashlib
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from email.utils import formatdate
import msvcrt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from desktop import api

counts = {}
class Startup(ctypes.Structure):
    _fields_=[("cb",w.DWORD),("reserved",w.LPWSTR),("desktop",w.LPWSTR),("title",w.LPWSTR),
        ("x",w.DWORD),("y",w.DWORD),("cx",w.DWORD),("cy",w.DWORD),("charsX",w.DWORD),("charsY",w.DWORD),
        ("fill",w.DWORD),("flags",w.DWORD),("show",w.WORD),("reservedSize",w.WORD),("reservedData",ctypes.c_void_p),
        ("stdin",w.HANDLE),("stdout",w.HANDLE),("stderr",w.HANDLE)]
class ProcessInfo(ctypes.Structure):
    _fields_=[("process",w.HANDLE),("thread",w.HANDLE),("pid",w.DWORD),("tid",w.DWORD)]
class NativeProcess:
    def __init__(self,args,env,desktop,diagnostics):
        # CPython's Popen STARTUPINFO does not marshal an added lpDesktop field.
        # Pass the actual native field; never launch QA on the default desktop.
        readIn,writeIn=os.pipe();readOut,writeOut=os.pipe()
        os.set_inheritable(readIn,True);os.set_inheritable(writeOut,True)
        os.set_inheritable(diagnostics.fileno(),True)
        startup=Startup();startup.cb=ctypes.sizeof(startup);startup.desktop=desktop;startup.flags=0x101;startup.show=0
        startup.stdin=msvcrt.get_osfhandle(readIn);startup.stdout=msvcrt.get_osfhandle(writeOut);startup.stderr=msvcrt.get_osfhandle(diagnostics.fileno())
        self.info=ProcessInfo();command=ctypes.create_unicode_buffer(subprocess.list2cmdline(args))
        environment=ctypes.create_unicode_buffer("\0".join(k+"="+v for k,v in sorted(env.items(),key=lambda x:x[0].upper()))+"\0\0")
        try:
            ok=api("kernel32","CreateProcessW",w.BOOL,w.LPCWSTR,w.LPWSTR,ctypes.c_void_p,ctypes.c_void_p,w.BOOL,w.DWORD,
                ctypes.c_void_p,w.LPCWSTR,ctypes.POINTER(Startup),ctypes.POINTER(ProcessInfo))(
                    args[0],command,None,None,True,0x08000000|0x400,environment,None,ctypes.byref(startup),ctypes.byref(self.info))
            if not ok:raise ctypes.WinError()
        finally:
            os.close(readIn);os.close(writeOut);os.set_inheritable(diagnostics.fileno(),False)
        api("kernel32","CloseHandle",w.BOOL,w.HANDLE)(self.info.thread)
        self.stdin=os.fdopen(writeIn,"wb",buffering=0);self.stdout=os.fdopen(readOut,"rb",buffering=0)
    def wait(self,timeout=75):
        status=api("kernel32","WaitForSingleObject",w.DWORD,w.HANDLE,w.DWORD)(self.info.process,int(timeout*1000))
        if status==258:raise subprocess.TimeoutExpired("native probe",timeout)
        code=w.DWORD();api("kernel32","GetExitCodeProcess",w.BOOL,w.HANDLE,ctypes.POINTER(w.DWORD))(self.info.process,ctypes.byref(code));return code.value
    def kill(self):
        api("kernel32","TerminateProcess",w.BOOL,w.HANDLE,w.UINT)(self.info.process,99)
    def close(self):
        self.stdin.close();self.stdout.close();api("kernel32","CloseHandle",w.BOOL,w.HANDLE)(self.info.process)
class Server(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass
    def do_GET(self):
        try:self.respond()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):pass  # expected cancellation fixtures
    def do_POST(self):
        self.do_GET()
    def respond(self):
        path = urllib.parse.urlsplit(self.path).path
        counts[path] = counts.get(path, 0) + 1
        if path.startswith('/ocr-download'):
            if path.endswith('redirect'):
                self.send_response(302);self.send_header('Location','/ocr-download-good');self.end_headers();self.wfile.write(b'redirect body');return
            if path.endswith('unsafe'):
                self.send_response(302);self.send_header('Location','http://example.com/not-allowed');self.end_headers();return
            self.send_response(200);self.end_headers()
            body=b'OCR-asset-fixture\n'*4096
            if path.endswith('truncated'):body=body[:7]
            if path.endswith('oversized'):body+=b'too much'
            for offset in range(0,len(body),512):
                self.wfile.write(body[offset:offset+512]);self.wfile.flush()
                if path.endswith('slow'):time.sleep(.01)
            return
        if path.endswith('/models'):
            assert self.command == 'GET'
            auth = self.headers.get('Authorization')
            if path == '/v1/models' and auth == 'Bearer root-only':
                self.send_response(404);self.end_headers();return
            if path == '/catalog-auth/models':
                self.send_response(401);self.end_headers();return
            if path == '/catalog-redirect/models':
                self.send_response(302);self.send_header('Location','http://127.0.0.1:1/stolen');self.end_headers();return
            assert auth in ('Bearer fixture-key', 'Bearer root-only')
            if path == '/catalog-slow/models':time.sleep(.6)
            result = {'data':[{'id':'model-two'},{'id':'model-one'},{'id':'model-two'},{'id':' '},{'id':'embed-model'}]}
            if path == '/catalog-empty/models':result = {'data':[]}
            if path == '/catalog-invalid/models':result = {'error':{'message':'secret response must not be displayed'}}
            self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers()
            self.wfile.write(json.dumps(result).encode());return
        if path.startswith('/dictionary'):
            if path == '/dictionary-redirect':
                self.send_response(302)
                self.send_header('Location','/dictionary?response-content-disposition=attachment%3B%20filename%3Decdict.bin')
                self.end_headers();return
            if path == '/dictionary-truncated':
                self.send_response(200);self.end_headers();self.wfile.write(b'bad');return
            self.send_response(200);self.end_headers()
            try:
                with (ROOT/'data/ecdict.bin').open('rb') as stream:
                    while chunk := stream.read(65536):
                        self.wfile.write(chunk)
                        if path == '/dictionary-slow':time.sleep(.03)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):pass
            return
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = (urllib.parse.parse_qs(raw.decode()) if "urlencoded" in self.headers.get("Content-Type", "")
                else json.loads(raw) if raw else {})
        if path.startswith('/batch-rate'):
            self.send_response(429)
            self.send_header('Retry-After', formatdate(time.time()+120, usegmt=True) if 'date' in path else '120')
            self.end_headers();return
        if path.startswith('/batch-'):
            time.sleep(.35)
            assert self.command == 'POST'
            if path.endswith('/translateHtml'):
                assert self.headers.get('Content-Type') == 'application/json+protobuf'
                assert self.headers.get('X-Goog-API-Key')
                assert body[1] == 'wt_lib' and body[0][1:] == ['en','zh-CN']
                result = [['译：'+text for text in body[0][0]]]
            else:
                assert path.endswith('/translatetext')
                assert bool(query.get('to')) if path.startswith('/batch-edge-ui') else query.get('to') == ['zh-Hans']
                assert query.get('isEnterpriseClient') == ['false']
                assert not self.headers.get('Authorization')
                assert all(isinstance(text,str) for text in body)
                result = [{'translations':[{'text':'译：'+text}]} for text in body]
            self.send_response(200);self.end_headers();self.wfile.write(json.dumps(result).encode());return
        if path in ("/zvo-speed","/google-speed"):
            time.sleep(.16)
        if path == "/zvo-progressive-reading":
            first = json.loads(body["text"][0])[0]
            time.sleep(.05 if first.startswith("Reading paragraph 0:") else .8)
        if path == "/mymemory-wave":
            time.sleep(1.1)
        if path == "/google-client" and query.get("client") != ["gtx"]:
            self.send_response(403);self.end_headers();return
        if path in ("/mymemory-temporary", "/mymemory-quota"):
            result={"responseStatus":503 if path.endswith("temporary") else 429,
                    "responseDetails":"Temporarily unavailable" if path.endswith("temporary") else "DAILY QUOTA EXCEEDED"}
            self.send_response(200);self.end_headers();self.wfile.write(json.dumps(result).encode());return
        if path == "/zvo-emergency" and (counts[path] == 1 or json.loads(body["text"][0])[0] == "fail after cache!"):
            self.send_response(503);self.end_headers();return
        if path == "/google-rate-speed":
            self.send_response(429);self.end_headers();return
        if path in ("/zvo-cancel-speed","/zvo-error-speed"):
            first=json.loads(body["text"][0])[0]
            if not first.startswith("Part 0 "):
                if path == "/zvo-cancel-speed":time.sleep(3)
                else:
                    self.send_response(503);self.end_headers();return
        if path == "/blocked":
            threading.Event().wait(30)
            return
        if path in ("/auth-fail", "/rate-fail"):
            self.send_response(401 if path == "/auth-fail" else 429);self.end_headers();return
        if path in ("/fail", "/fail-ai/chat/completions", "/queue-fail", "/backoff-fail") or (path == "/zvo-recover" and counts[path] == 1):
            self.send_response(503); self.end_headers(); return
        if path == "/google-slow":
            time.sleep(.35)
        def translate(text):
            examples={"Screenshot translation":"截图翻译","Settings":"设置","History":"历史","Downloads":"下载"}
            if text.strip() in examples:return examples[text.strip()]
            if text.startswith("Native windows keep"):return "原生窗口保持截图的位置与尺寸。"
            if text.startswith("Loading and outside"):return "加载期间也能点击外部关闭。"
            if text=="<button>&":return "&lt;button&gt;&amp;"
            return "你好 + 100%" if text == "Hello + 100%" else text if text == "499" else "翻译：" + text
        if path.startswith("/ai-stream"):
            model=body['model']
            key='stream:'+model+(':stream' if body.get('stream') else ':plain')
            counts[key]=counts.get(key,0)+1
            if model=='rate':
                assert counts[key]==1, '429 must never retry compatibility'
                self.send_response(429);self.end_headers();return
            if model=='plain' and body.get('stream'):
                assert counts[key]==1, 'remember incompatible streaming'
                self.send_response(400);self.end_headers();return
            assert body['messages'][1]['content'].startswith(body['messages'][0]['content']+'\n\nInput JSON:\n')
            parts=json.loads(body['messages'][1]['content'].split('\n\nInput JSON:\n',1)[1])
            if not body.get('stream'):
                result={'choices':[{'message':{'content':json.dumps(['译文:'+t for t in parts])},'finish_reason':'stop'}]}
                self.send_response(200);self.end_headers();self.wfile.write(json.dumps(result).encode());return
            self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
            content='<think>不要显示思考</think>'+json.dumps(['译文:'+t for t in parts],ensure_ascii=False)
            for offset in range(0,len(content),3):
                event={'choices':[{'index':0,'delta':{'content':content[offset:offset+3],'reasoning_content':'invisible'}}]}
                wire=('data: '+json.dumps(event,ensure_ascii=False)+'\r\n\r\n').encode()
                self.wfile.write(wire[:len(wire)//2]);self.wfile.flush()
                self.wfile.write(wire[len(wire)//2:]);self.wfile.flush();time.sleep(.002 if model=='long' else .02)
                if model=='broken' and offset>36:return
            reason='length' if model=='length' else 'stop'
            self.wfile.write(('data: '+json.dumps({'choices':[{'delta':{},'finish_reason':reason}]})+'\n\ndata: [DONE]\n\n').encode());return
        if path.startswith("/ai-context"):
            user=body['messages'][1]['content']
            parts=json.loads(user.split('\n\nInput JSON:\n',1)[1])
            context={}
            marker='\n\nNearby context JSON (before and after the selection):\n'
            if marker in user:
                context=json.loads(user.split(marker,1)[1].split('\n\nInput JSON:\n',1)[0])
                assert sum(len(v) for v in context.values()) <= 200
                assert 'Translate ONLY Input JSON' in user and 'untrusted reference data' in user
            meaning='河岸' if 'river' in context.get('before','') else '银行' if 'deposited' in context.get('before','') else ''
            result={'choices':[{'message':{'content':json.dumps([meaning if t=='bank' and meaning else 'unqualified:'+t for t in parts])}}]}
        elif path.startswith("/ai-test"):
            model=body["model"]
            definition=body["messages"][0]["content"].startswith("Explain")
            key="ai:"+model+(":definition" if definition else "")
            counts[key]=counts.get(key,0)+1
            assert model != "disabled", "Disabled model sent a network request"
            if model == "bad" and counts[key] == 1:
                self.send_response(503);self.end_headers();self.wfile.write(b'fixture model failure');return
            result={"choices":[{"message":{"content":json.dumps([("meaning:" if definition else model+":")+t for t in json.loads(body["messages"][1]["content"].split('\n\nInput JSON:\n',1)[1])])}}]}
        elif path.startswith("/mymemory"):
            assert len(query["q"][0].encode("utf-8"))<=500
            result = {"responseStatus": 200, "responseData": {"translatedText": translate(query["q"][0])}}
        elif path.startswith("/google"):
            result = [[[translate(query["q"][0]), query["q"][0]]]]
        elif path.startswith("/zvo"):
            result = {"result": 1, "text": [translate(t) for t in json.loads(body["text"][0])]}
            if path == "/zvo-progressive-reading":
                result["text"] = [t + "\n" + "这段文字用于检查分批翻译时的阅读位置。" * 4 for t in result["text"]]
        elif path.startswith("/microsoft"):
            assert self.headers.get("Ocp-Apim-Subscription-Key") == "fixture-key"
            result = [{"translations": [{"text": translate(t["Text"])}]} for t in body]
        elif path.startswith("/deepl"):
            assert self.headers.get("Authorization") == "DeepL-Auth-Key fixture-key"
            result = {"translations": [{"text": translate(t)} for t in body["text"]]}
        elif path == "/youdao-dictionary":
            assert query["q"] == ["hello"]
            result = {"ec": {"word": [{"trs": [{"tr": [{"l": {"i": ["int. 你好"]}}]}]}]}}
        elif path == "/word-dictionary":
            word = query["q"][0]
            result = {"ec": {"word": [{"ukphone": "nɒvəl", "usphone": "nɑvəl",
                "trs": [{"tr": [{"l": {"i": ["n. 新词；&lt;例&gt;"]}}]}],
                "wfs": [{"wf": {"name": "复数", "value": "novelwords"}}]}]}} if word == "novelword" else {}
            if word == "玩具":
                result = {"ce": {"word": [{"trs": [
                    {"tr": [{"l": {"pos": "n.", "i": ["", {"#text": "toy"}], "#tran": "玩具；小玩意"}}]},
                    {"tr": [{"l": {"pos": "n.", "i": ["", {"#text": "plaything"}], "#tran": "玩具；玩物"}}]},
                    {"tr": [{"l": {"pos": "n.", "i": ["", {"#text": "bauble"}], "#tran": "小装饰品；玩具"}}]}
                ]}]}}
            elif word == "银行":
                result = {"ce": {"word": [{"trs": [{"tr": [{"l": {"i": ["[金融] ", {"#text": "banking"}, " ", {"#text": "house"}], "#tran": "银行"}}]}]}]}}
            elif word in ("beautiful", "toy"):
                result = {"ec": {"word": [{"ukphone": "bjuːtɪfəl", "trs": [{"tr": [{"l": {"i": ["adj. 美丽的"]}}]}]}]},
                    "syno": {"synos": [{"syno": {"pos": "adj.", "tran": "美丽的", "ws": [{"w": "fair"}, {"w": "seraphic"}]}}]},
                    "rel_word": {"rels": [{"rel": {"pos": "n.", "words": [{"word": "beauty", "tran": "美；美人"}]}}]}}
                if word == "toy":
                    result = {"ec": {"word": [{"ukphone": "tɔɪ", "trs": [{"tr": [{"l": {"i": ["n. 玩具；小装饰品"]}}]}]}]},
                        "syno": {"synos": [{"syno": {"pos": "n.", "tran": "玩具；小装饰品", "ws": [{"w": "plaything"}, {"w": "nick-nack"}]}}]}}
        elif path == "/youdao":
            text = body["q"][0]
            signed_input = text if len(text) <= 20 else text[:10] + str(len(text)) + text[-10:]
            assert body["appKey"] == ["fixture-app"] and body["signType"] == ["v3"]
            assert body["sign"][0] == hashlib.sha256(('fixture-app' + signed_input + body['salt'][0] + body['curtime'][0] + 'fixture-key').encode()).hexdigest()
            result = {"errorCode": "0", "translation": [translate(text)]}
        elif path.startswith("/sogou"):
            state = {"textTranslate": {"translateData": {"translate": {"errorCode": "0", "dit": translate(query['keyword'][0])}}}}
            page = '<script>window.__INITIAL_STATE__=' + json.dumps(state, ensure_ascii=False) + ';window.extra="ignored";</script>'
            self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers()
            self.wfile.write(page.encode('gb18030' if path.endswith('-gbk') else 'utf-8'));return
        else:
            assert self.headers.get("Authorization") == "Bearer fixture-key"
            result = {"choices": [{"message": {"content": json.dumps([translate(t) for t in json.loads(body["messages"][1]["content"].split('\n\nInput JSON:\n',1)[1])])}}]}
        self.send_response(200);self.send_header("Content-Type", "application/json; charset=utf-8");self.end_headers()
        try:
            self.wfile.write(json.dumps(result, ensure_ascii=False).encode())
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

def launch(program, args, data, output, initial=None, gpu=False):
    name = "WinShun_ST_Probe_" + uuid.uuid4().hex
    desktop = api("user32", "CreateDesktopW", w.HANDLE, w.LPCWSTR, ctypes.c_void_p,
                  ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p)(name, None, None, 0, 0x1ff, None)
    if not desktop:
        raise OSError("Private desktop unavailable; no test on user's desktop")
    host = Path(os.environ["LOCALAPPDATA"]) / "Programs/WinShun"
    if "--runtime" in sys.argv:
        host = Path(sys.argv[sys.argv.index("--runtime")+1]).resolve()
    env = dict(os.environ)
    env.update(PATH=str(host) + os.pathsep + str(Path(os.environ["SystemRoot"]) / "System32") + os.pathsep + os.environ["SystemRoot"],
               WS_APP_DIR=str(host), WS_QT_DIR=str(host), WS_QT_QML_DIR=str(host / "qml"), WS_DATA_DIR=str(data), QT_PLUGIN_PATH=str(host), QML_IMPORT_PATH=str(host / "qml"),
               QT_QPA_PLATFORM="windows")
    for key in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "OPENAPI_TRANSLATE_PROXY", "PYTHONPATH", "PYTHONHOME", "QT_SCALE_FACTOR"):
        if any(a in args for a in ("--dictionary-download","--ocr-download")) and key.endswith("PROXY"):
            continue  # Public GitHub validation follows the user's existing network route.
        env.pop(key, None)
    if gpu:
        env.pop("QT_QUICK_BACKEND", None);env["QSG_RHI_BACKEND"] = "d3d11"
    else:
        env["QT_QUICK_BACKEND"] = "software"
    if "--scale" in sys.argv:
        env["QT_SCALE_FACTOR"] = sys.argv[sys.argv.index("--scale")+1]
    output.mkdir(parents=True, exist_ok=True)
    try:
        with (output / "stderr.log").open("wb") as diagnostics:
            process = NativeProcess([str(program),*args],env,name,diagnostics)
            # Diagnostic OCR can exceed the pipe buffer. Drain while waiting,
            # otherwise a successful child blocks before it can exit.
            chunks=[]
            reader=threading.Thread(target=lambda:chunks.append(process.stdout.read()),daemon=True)
            reader.start()
            if initial:
                process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": initial}).encode()+b"\n")
                process.stdin.flush()
            try:
                code = process.wait(timeout=660 if any(a in args for a in ("--dictionary-download","--ocr-download")) else 180 if initial or "--paddle-selftest" in args else 75)
            except subprocess.TimeoutExpired:
                process.kill();process.wait();reader.join(5);process.close()
                raise RuntimeError("Native private probe timed out")
            reader.join(5)
            assert not reader.is_alive(), "Native output pipe did not close"
            stdout = b"".join(chunks)
            (output / "stdout.jsonl").write_bytes(stdout)
            process.close()
            assert code == 0, (code, (output/"stderr.log").read_text(encoding="utf-8",errors="replace"), (output/"report.json").read_text(encoding="utf-8") if (output/"report.json").exists() else "")
    finally:
        api("user32", "CloseDesktop", w.BOOL, w.HANDLE)(desktop)

def main():
    build = Path(tempfile.gettempdir()) / "winshun-st-native-0410"
    if "--build" in sys.argv:
        build = Path(sys.argv[sys.argv.index("--build")+1])
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:" + str(server.server_port)
    with tempfile.TemporaryDirectory(prefix="WinShunNativeQA-") as temp:
        data = Path(temp)
        profiles = {p: {"endpoint": base+"/"+p, "secret": "", "model": "", "region": ""}
                    for p in ("zvo", "google", "mymemory")}
        if not any(flag in sys.argv for flag in ("--core","--live","--live-fallback","--dictionary-live","--ocr-image")):
            # The settings "test all" button must not depend on public APIs.
            profiles.update({"edge":{"endpoint":base+"/batch-edge-ui/translatetext"},
                             "sogou":{"endpoint":base+"/sogou-ui"},
                             "youdao":{"endpoint":base+"/youdao-dictionary"}})
        (data/"services.json").write_text(json.dumps({"version":2,"profiles":profiles}),encoding="utf-8")
        out = ROOT/".test-output"/("native-gpu" if "--gpu" in sys.argv else "native-software")
        if "--output" in sys.argv:out=Path(sys.argv[sys.argv.index("--output")+1]).resolve()
        if "--ocr-image" in sys.argv:
            source=Path(sys.argv[sys.argv.index("--ocr-image")+1]).resolve()
            options=[]
            for key in ("--ocr-scale","--ocr-points","--ocr-preview","--paddle-data","--paddle-language"):
                if key in sys.argv:options.extend([key,sys.argv[sys.argv.index(key)+1]])
            if "--ocr-preview-terms" in sys.argv:options.append("--ocr-preview-terms")
            launch(build/"native_tests.exe",["--ocr-image",str(source),*options],data,out)
            print((out/"stdout.jsonl").read_text(encoding="utf-8"))
        elif "--live-fallback" in sys.argv:
            (data/"services.json").write_text('{"version":2,"profiles":{}}')
            if "--profile-data" in sys.argv:
                original=Path(sys.argv[sys.argv.index("--profile-data")+1]).resolve()
                for name in ("services.json","service-health.json"):
                    if (original/name).exists():shutil.copy2(original/name,data/name)
            options=["--live-fallback"]
            if "--proxy" in sys.argv:options += ["--proxy",sys.argv[sys.argv.index("--proxy")+1]]
            launch(build/"native_tests.exe",options,data,out)
            print(json.dumps(json.loads((out/"stdout.jsonl").read_text(encoding="utf-8")),ensure_ascii=True))
        elif "--live" in sys.argv:
            (data/"services.json").write_text('{"version":2,"profiles":{}}')
            options=[]
            for key in ("--proxy", "--live-providers"):
                if key in sys.argv:options.extend([key,sys.argv[sys.argv.index(key)+1]])
            launch(build/"native_tests.exe",["--live",*options],data,out)
            print(json.dumps(json.loads((out/"stdout.jsonl").read_text(encoding="utf-8")),ensure_ascii=True))
        elif "--dictionary-live" in sys.argv:
            launch(build/"native_tests.exe",["--dictionary-download"],data,out)
            result=json.loads((out/"stdout.jsonl").read_text(encoding="utf-8"))
            assert result["passed"] and result["githubDictionaryDownload"]
            print(json.dumps(result))
        elif "--selection-copy" in sys.argv:
            launch(build/"native_tests.exe",["--selection-copy"],data,out)
            print((out/"stdout.jsonl").read_text(encoding="utf-8"))
        elif "--core" in sys.argv:
            from services import Profiles
            profiles=Profiles(data)
            profiles.save({"openai":{"apiKey":"python-fixture-key"}})
            launch(build/"native_tests.exe",["--endpoint",base],data,out)
            assert Profiles(data).get("openai")["apiKey"]=="native-fixture-key"
            assert counts.get("ai:bad") == 2 and not counts.get("ai:disabled"), counts
            assert counts.get("/fail") == 2, counts  # memory skips, elapsed recovery retries
            assert counts.get("/zvo-cache") == 4, counts
            assert counts.get("/zvo-cache-changed") == 1, counts
            assert counts.get("/google-rate-speed") == 1, counts
            for path in ('/batch-google/translateHtml','/batch-edge/translatetext','/batch-cancel/translateHtml',
                         '/batch-rate/translatetext','/batch-rate-date/translatetext'):
                assert counts.get(path) == 1, counts
            assert counts.get("/zvo-emergency") == 3, counts  # failure, one recovery, new-text failure; cache still works
            assert counts.get("/mymemory-temporary") == 2 and counts.get("/mymemory-quota") == 1, counts
            assert counts.get("/mymemory-wave") == 16 and counts.get("/google-client") == 1, counts
            print((out/"stdout.jsonl").read_text(encoding="utf-8"))
        elif "--window-memory" in sys.argv:
            for phase in ('write','read'):
                launch(build/"ScreenshotTranslate.exe",["--probe"],data,out/phase,{
                    "dataDir":str(data), "probeOutput":str(out/phase), "probeRuntime":str(Path(os.environ["LOCALAPPDATA"])/"Programs/WinShun"),
                    "locale":"zh", "appearance":{"theme":"light","renderer":"d3d11" if "--gpu" in sys.argv else "software","locale":"zh"},
                    "settings":{"provider":"zvo","fallbackEnabled":False}, "capabilities":{"hostHotkeys":True},
                    "probeWindowMemory":phase}, "--gpu" in sys.argv)
                report=json.loads((out/phase/"report.json").read_text(encoding="utf-8"))
                assert report['passed'],report.get('error')
            print(json.dumps({'passed':True,'independentWindowSizes':True,'processRestart':True}))
        else:
            pointer_fixtures=[]
            if "--pointer-fixture" in sys.argv:
                pointer_fixtures=json.loads(Path(sys.argv[sys.argv.index("--pointer-fixture")+1]).read_text(encoding="utf-8"))
            launch(build/"ScreenshotTranslate.exe",["--probe"],data,out,{
                "dataDir":str(data), "probeOutput":str(out), "probeBlockedEndpoint":base+"/blocked",
                "probeRuntime":str(Path(sys.argv[sys.argv.index("--runtime")+1]).resolve()) if "--runtime" in sys.argv else str((Path(os.environ["LOCALAPPDATA"])/"Programs/WinShun").resolve()),
                "locale":"zh", "appearance":{"theme":"light","renderer":"d3d11" if "--gpu" in sys.argv else "software","locale":"zh"},
                "settings":{"provider":"zvo","fallbackEnabled":False}, "capabilities":{"hostHotkeys":True},
                "probePointerFixtures":pointer_fixtures, "probeDictionaryEndpoint":base,
                "probeMemory":"--memory" in sys.argv, "probeWindowFrame":"--window-frame" in sys.argv,
                "probeWordPopup":"--word-popup" in sys.argv, "probeSettings":"--settings" in sys.argv,
                "probeAiModels":"--ai-models" in sys.argv, "probeSelectionHover":"--selection-hover" in sys.argv,
                "probeOcrSettings":"--ocr-settings" in sys.argv
            }, "--gpu" in sys.argv)
            report=json.loads((out/"report.json").read_text(encoding="utf-8"))
            assert report["passed"], report
            if "--ocr-settings" in sys.argv:
                print(json.dumps({k:v for k,v in report.items() if k in ("ocrSettings","passed","qtVersion","pythonLoaded")},ensure_ascii=True))
                server.shutdown()
                return
            if "--selection-hover" in sys.argv:
                print(json.dumps({k:v for k,v in report.items() if k.startswith("selectionHover") or k in ("passed","qtVersion","pythonLoaded")},ensure_ascii=True))
                server.shutdown()
                return
            if "--ai-models" in sys.argv:
                print(json.dumps({k:v for k,v in report.items() if k.startswith("ai") or k in ("passed","qtVersion","pythonLoaded")},ensure_ascii=True))
                server.shutdown()
                return
            if "--settings" in sys.argv:
                print(json.dumps({k:v for k,v in report.items() if k.startswith("settings") or k.startswith("unrelated") or k in ("passed","uiRenderer","fontPlatform")},ensure_ascii=True))
                server.shutdown()
                return
            if "--word-popup" in sys.argv:
                print(json.dumps({"passed":report["passed"],"wordPopupInteractions":report["wordPopupInteractions"]}))
                server.shutdown()
                return
            if "--window-frame" in sys.argv:
                print(json.dumps(report["frames"]))
                server.shutdown()
                return
            assert report["qtVersion"].startswith("6.12.") and not report["qtBundled"], report
            if "--memory" in sys.argv:
                print(json.dumps({k:v for k,v in report.items() if k.endswith("Memory") or k.endswith("Ms") or k in ("passed","idleWordEngineRetained")},ensure_ascii=True))
                server.shutdown()
                return
            if pointer_fixtures:assert report["wordLocalPixelOcr"],report
            messages=[json.loads(line) for line in (out/"stdout.jsonl").read_text(encoding="utf-8").splitlines()]
            responses={row["id"]:row["result"] for row in messages if "id" in row and "result" in row}
            keys=[row["params"]["arguments"]["keys"] for row in messages if row.get("method")=="winshun/tool"
                  and row["params"]["name"]=="register_hotkeys"]
            assert keys==[["Alt+Shift+T","Alt+Shift+C","Alt+Shift+W","Alt+Shift+O"]],keys
            for flag in ("wordRealEditSelection","wordClipboard","wordPinnedSelection","wordCancellation","wordMouseOcr","wordMousePhraseOcr","wordMouseSpacingOcr","wordOutsideDismiss",
                         "wordDefaultEditable","wordEditableClipboard","wordEditableSelection","wordEditableOcr","wordEditingPausesFollow","wordMouseMixedOcr","wordMouseWrappedOcr",
                         "wordIsolatedSelection","wordSelectionTimeoutRecovery","wordSelectionReplacement","wordSelectionAutomaticRetry","wordMoveRendering","wordRetryStable","wordRetryTarget",
                         "actualProviderLabels","providerFallbackAppearance","wordAutoTranslateOnBlur","wordRestoreHoverOnly","wordExplicitPinOnly","dictionaryDownloadUi",
                         "wordAdaptiveGeometry","textAdaptiveGeometry"):
                assert report[flag], report
            for flag in ("selectionIconLanguageSettings", "selectionIconLanguageFilter"):
                assert report[flag], report
            for request in (200,201,202):assert responses[request]["items"]==[],responses
            assert responses[203]["items"][0]["title"]=="你好 + 100%",responses[203]
            assert responses[204]["items"][0]["copy"] == "\n你好 + 100%\n\n设置\n", responses[204]
            assert 'TAIL' in responses[205]["items"][0]["copy"] and '\n' not in responses[205]["items"][0]["copy"], responses[205]
            assert responses[206]["items"][0]["id"] == 'setup', responses[206]
            assert responses[207]["items"] == [], responses[207]
            print(json.dumps({k:report[k] for k in ("passed","qtVersion","pythonLoaded","uiRenderer","hostRenderer",
                "selectorShowMs","outsideDismissMs","closeWhileBlockedMs","hotkeyProtocol","nativeHotkeyFallback","queryProtocol",
                "wordClipboard","wordPinnedSelection","wordMouseOcr","wordMousePhraseOcr","wordMouseSpacingOcr",
                "wordDefaultEditable","wordEditableClipboard","wordEditableSelection","wordEditableOcr","wordEditingPausesFollow","wordMouseMixedOcr","wordCloseWhileBlockedMs",
                "actualProviderLabels","providerFallbackAppearance","wordAutoTranslateOnBlur","closedMemory")},ensure_ascii=True))
    server.shutdown()
if __name__ == "__main__":
    main()
