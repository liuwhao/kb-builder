"""KB Builder single-user browser workbench and read-only sample exporter."""

import argparse
import base64
import binascii
import json
import re
import secrets
import subprocess
import sys
import tempfile
import threading
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from ragflow_kb_builder import __version__
from ragflow_kb_builder.desktop_preview import preview_source
from ragflow_kb_builder.desktop_sources import SourceQueue

LIMIT = 16 * 1024 * 1024
FORMATS = {".docx", ".xls", ".xlsx", ".csv", ".md", ".txt", ".pdf", ".pptx"}
EXAMPLE = ("外采任务.xlsx", "设备借用手册.md", "预约问答.csv", "馆藏设备.csv")


def encoded(body):
    return base64.b64encode(body).decode("ascii")


def unpack(files, folder):
    if not isinstance(files, list) or not 1 <= len(files) <= 32:
        raise ValueError("每批请选择 1 至 32 份资料。")
    total = 0
    names = set()
    for item in files:
        if not isinstance(item, dict):
            raise ValueError("无法读取文件信息。")
        name = item.get("name")
        if (not isinstance(name, str) or not 1 <= len(name.encode()) <= 200
                or name != name.strip() or name.startswith((".", "~$"))
                or re.search(r'[\x00-\x1f\\/:"<>|?*]', name)
                or re.fullmatch(r'(?i:con|prn|aux|nul|com[0-9]|lpt[0-9])', name.split('.')[0].strip())
                or Path(name).suffix.lower() not in FORMATS):
            raise ValueError("请检查文件名及文件类型。")
        if name.casefold() in names:
            raise ValueError("同批文件不能重名，请先改名。")
        names.add(name.casefold())
        if not isinstance(item.get("data"), str):
            raise ValueError("缺少文件内容。")
        raw = base64.b64decode(item["data"], validate=True)
        total += len(raw)
        if not raw or total > LIMIT:
            raise ValueError("文件为空或整批超过 16 MiB。")
        path = folder / name
        with path.open("xb") as out:
            out.write(raw)
        if path.suffix.lower() in {".xlsx", ".docx", ".pptx"}:
            with ZipFile(path) as z:
                if sum(i.file_size for i in z.infolist()) > LIMIT * 4:
                    raise ValueError("Office 文档解压后超过 64 MiB，请拆分后再试。")
        yield path


def preview(path):
    q = SourceQueue()
    q.add_files([path])
    if not q.items:
        raise ValueError("无法读取文件。")
    result = asdict(preview_source(q.items[0]))
    if result["detail"] == "本地文件信息":
        result["text"] = result["text"].replace(str(path), path.name)
    result["size"] = path.stat().st_size
    result["sheets"] = []
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in book.worksheets[:12]:
                rows = []
                for row in sheet.iter_rows(max_row=12, max_col=8, values_only=True):
                    cells = ["" if c is None else str(c)[:180] for c in row]
                    while cells and not cells[-1]:
                        cells.pop()
                    if cells:
                        rows.append(cells)
                result["sheets"].append({"name": sheet.title, "rows": rows})
        finally:
            book.close()
    return result


def build(folder):
    config = folder / "settings.yaml"
    config.write_text("paths:\n  input_dir: input\n  report_dir: reports\n", encoding="utf8")
    # A distinct working tree per call. Never use a user's project config or run a remote job.
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "build_kb.py"), "--config", str(config), "--bundle"],
        cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode:
        raise ValueError("打包失败，请检查文件是否损坏、加密或为空，再分批尝试。")
    out = folder / "reports"
    report = json.loads((out / "preprocess_report.json").read_bytes())
    rows = []
    for rec in report["details"]:
        rows.append(dict(source=Path(rec["original_path"]).name, sheet=rec.get("sheet_name"),
                         output=Path(rec["processed_path"]).name if rec.get("processed_path") else "",
                         status=rec["status"], reason=rec.get("classification_reason") or rec.get("error_message") or ""))
    bundle = out / "documents.zip"
    if not bundle.is_file() or bundle.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("没有可下载的文件或文档包过大，请检查资料后重试。")
    return {"rows": rows, "zip": encoded(bundle.read_bytes()),
            "html": encoded((out / "preprocess_report.html").read_bytes())}


def process(files, pack):
    with tempfile.TemporaryDirectory(prefix="kb-web-") as directory:
        folder = Path(directory)
        (folder / "input").mkdir()
        items = list(unpack(files, folder / "input"))
        return build(folder) if pack else [preview(p) for p in items]


def page(local_key=""):
    files = [{"name": name, "data": encoded((ROOT / "examples/handbook" / name).read_bytes())}
             for name in EXAMPLE]
    sample = {"version": __version__, "key": local_key, "previews": process(files, False),
              "report": json.loads((ROOT / "docs/retrieval-example.json").read_bytes()),
              "icon": encoded((ROOT / "src/ragflow_kb_builder/workbench-mark.png").read_bytes())}
    if local_key:
        sample["files"] = files
    else:
        sample["bundle"] = process(files, True)
    web = ROOT / "web"
    return ((web / "index.html").read_text(encoding="utf8")
            .replace("/*CSS*/", (web / "style.css").read_text(encoding="utf8"))
            .replace("/*JS*/", (web / "app.js").read_text(encoding="utf8"))
            .replace("/*DATA*/", json.dumps(sample, ensure_ascii=False).replace("<", "\\u003c"))).encode()


class Workbench(BaseHTTPRequestHandler):
    gate = threading.Lock()

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def respond(self, code, body):
        self.send_response(code)
        self.send_header("Content-Type", ("text/html" if self.command == "GET" else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def host_ok(self):
        port = self.server.server_port
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def do_GET(self):
        if self.path != "/" or (self.server.key and not self.host_ok()):
            return self.respond(404, b"")
        self.respond(200, self.server.document)

    def do_POST(self):
        # No key means a static demo. Reject all writes before reading the request body.
        if (not self.server.key or self.path not in ("/preview", "/pack") or not self.host_ok()
                or self.headers.get("Origin") != "http://" + self.headers["Host"]
                or self.headers.get("X-KB-Key") != self.server.key):
            return self.respond(403, b"{}")
        if not self.gate.acquire(blocking=False):
            return self.respond(409, '{"error":"正在处理另一批文件，请稍后重试。"}'.encode())
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > 23 * 1024 * 1024:
                return self.respond(413, b"{}")
            result = process(json.loads(self.rfile.read(size)), self.path == "/pack")
            self.respond(200, json.dumps(result, ensure_ascii=False).encode())
        except subprocess.TimeoutExpired:
            self.respond(408, '{"error":"处理超过两分钟，请拆成更小的批次。"}'.encode())
        except (ValueError, BadZipFile, binascii.Error, OSError):
            self.respond(400, '{"error":"请检查文件名、大小和格式，确认文档可以正常打开。"}'.encode())
        except Exception:
            self.respond(500, '{"error":"无法处理这批文件，请逐个文件尝试。"}'.encode())
        finally:
            self.gate.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--public-demo", action="store_true",
                      help="Serve only a prebuilt sample on all IPv4 interfaces. No uploads.")
    mode.add_argument("--export", type=Path, help="Write a standalone read-only sample page and exit")
    args = parser.parse_args()
    if args.export:
        args.export.write_bytes(page())
        print(args.export.resolve())
        return
    address = "0.0.0.0" if args.public_demo else "127.0.0.1"
    with ThreadingHTTPServer((address, args.port), Workbench) as server:
        server.key = "" if args.public_demo else secrets.token_urlsafe(24)
        server.document = page(server.key)
        if args.public_demo:
            print(f"Read-only demo on port {server.server_port}. Open http://<server-ip>:{server.server_port}/", flush=True)
        else:
            print(f"KB Builder  http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
