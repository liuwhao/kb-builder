import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_kb
from ragflow_kb_builder.config import ConfigError, load_config, validate_vector_url


class VectorConfigTests(unittest.TestCase):
    def test_desktop_startup_defers_document_libraries(self):
        # A fresh interpreter catches heavy eager imports hidden by other tests.
        script = (
            "import sys, build_kb; from ragflow_kb_builder import desktop; "
            "print(','.join(name for name in ('pandas', 'numpy', 'openpyxl', 'docx') if name in sys.modules))"
        )
        result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
                                check=True, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.stdout.strip(), "")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "settings.yaml"
        self.data = {"provider": "pgvector", "pgvector": {"api_key": "test-only"},
                     "embedding": {"model": "configured-model"}}

    def config(self):
        self.path.write_text(yaml.safe_dump(self.data), encoding="utf8")
        return load_config(self.path)

    def test_manual_empty_key_overrides_saved_yaml_and_dotenv(self):
        self.path.with_name(".env").write_text("EMBEDDING_API_KEY=test-only\n")
        with patch.dict(os.environ, {"PGVECTOR_API_KEY": "", "EMBEDDING_API_KEY": "", "EMBEDDING_MODEL": "local"}):
            result = self.config()
        self.assertEqual((result.pgvector.api_key, result.embedding.api_key, result.embedding.model), ("", "", "local"))

    def test_secrets_in_url_and_invalid_port_are_rejected_without_echo(self):
        for uri in ("postgresql://x:test-only@host/db", "postgresql://x@host/db?password=test-only",
                    "postgresql://x@host:99999/db", "http://x@host/db"):
            self.data["pgvector"]["base_url"] = uri
            with self.subTest(uri=uri), self.assertRaises(ConfigError) as error:
                self.config()
            self.assertNotIn("test-only", str(error.exception))

    def test_postgres_url_allows_an_omitted_query_or_one_sslmode(self):
        base = "postgresql://postgres@localhost:5432/postgres"
        for suffix in ("", "?sslmode=require", "?sslmode=verify-full"):
            with self.subTest(suffix=suffix):
                validate_vector_url(base + suffix, postgres=True)

    def test_postgres_url_rejects_incomplete_duplicate_and_unknown_query_fields(self):
        base = "postgresql://postgres@localhost:5432/postgres?"
        for query in ("sslmode", "sslmode=", "sslmode=invalid", "sslmode=require&",
                      "&sslmode=require", "sslmode=require&sslmode=require", "user=other"):
            with self.subTest(query=query), self.assertRaises(ConfigError):
                validate_vector_url(base + query, postgres=True)

    def test_desktop_switch_accepts_explicit_storage_and_rejects_batch_flags(self):
        with patch.object(sys, "argv", ["build_kb.py", "--gui-demo", "--provider", "pgvector"]):
            self.assertEqual(build_kb.parse_args().provider, "pgvector")
        with patch.object(sys, "argv", ["build_kb.py", "--gui", "--bundle"]), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                build_kb.parse_args()
