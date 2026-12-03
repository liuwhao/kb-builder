"""Exercise the desktop-to-CLI handoff without opening a window."""

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.desktop_runner import start_job


class DesktopRunnerTests(unittest.TestCase):
    def test_offline_run_streams_output_and_uses_chosen_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "另选的 输入目录"
            source.mkdir()
            (source / "操作手册.md").write_text("# 示例", encoding="utf-8")
            config = root / "测试 配置.yaml"
            config.write_text("{}", encoding="utf-8")
            lines, codes = [], []
            complete = threading.Event()

            def on_done(code):
                codes.append(code)
                complete.set()

            process = start_job(config, source, "weknora", True, lines.append, on_done)
            try:
                self.assertTrue(complete.wait(45))
                self.assertEqual(codes, [0], lines)
                self.assertTrue(any("Prepared 1" in line for line in lines))
                report = json.loads((root / "reports/preprocess_report.json").read_text(encoding="utf-8"))
                self.assertEqual(report["summary"]["provider"], "weknora")
                self.assertTrue((root / "reports/documents.zip").is_file())
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
