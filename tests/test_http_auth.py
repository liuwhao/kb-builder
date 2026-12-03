"""Preparing provider requests must not import unrelated credentials from .netrc."""

import logging
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.providers import create_provider
from ragflow_kb_builder.ragflow_client import RAGFlowClient


class ExplicitAuthenticationTests(unittest.TestCase):
    def test_all_platforms_use_selected_api_key_even_when_netrc_matches_host(self):
        base = "https://local-fixture.invalid"
        request = requests.Request("GET", base + "/status")
        with ExitStack() as stack:
            directory = stack.enter_context(tempfile.TemporaryDirectory())
            fixture = Path(directory) / ".netrc"
            fixture.write_text("machine local-fixture.invalid login test-user password test-only\n", encoding="ascii")
            fixture.chmod(0o600)
            stack.enter_context(patch.dict(os.environ, NETRC=str(fixture)))
            default = stack.enter_context(requests.Session())
            self.assertTrue(default.prepare_request(request).headers["Authorization"].startswith("Basic "))

            target = SimpleNamespace(base_url=base, api_key="selected-key")
            for name in ("ragflow", "dify", "weknora"):
                with self.subTest(provider=name):
                    if name == "ragflow":
                        session = RAGFlowClient(base, target.api_key).session
                    else:
                        config = SimpleNamespace(provider=name, dify=target, weknora=target,
                                                 upload=SimpleNamespace(poll_interval_seconds=1, max_wait_minutes=1))
                        session = create_provider(config, logging.getLogger(__name__)).session
                    stack.callback(session.close)
                    actual = session.prepare_request(request).headers
                    if name == "weknora":
                        self.assertEqual(actual["X-API-Key"], target.api_key)
                        self.assertNotIn("Authorization", actual)
                    else:
                        self.assertEqual(actual["Authorization"], "Bearer selected-key")
                    self.assertTrue(session.trust_env, "HTTP proxy and custom CA environment should remain available")
