"""Page through offline service responses using actual prepared discovery requests."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.desktop_discovery import Target, list_targets
from ragflow_kb_builder.desktop_profiles import Profile, ProfileError


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.response = {}

        def send(_session, request, **_kwargs):
            self.requests.append(request)
            response = requests.Response()
            response.status_code = 200
            response._content = json.dumps(self.response).encode()
            response._content_consumed = True
            return response

        transport = patch.object(requests.Session, "send", autospec=True, side_effect=send)
        transport.start()
        self.addCleanup(transport.stop)

    def page(self, provider, payload, page=1, size=2):
        self.response = payload
        prefix = "https://kb.invalid" + ("/v1" if provider == "dify" else "")
        profile = Profile(provider, prefix, dataset="previous-target", api_key="fixture-key")
        rows, more = list_targets(profile, page, size)
        request = self.requests[-1]
        parts = urlsplit(request.url)
        self.assertEqual(request.method, "GET")
        self.assertEqual(parts.path, {
            "ragflow": "/api/v1/datasets", "dify": "/v1/datasets", "weknora": "/api/v1/knowledge-bases",
        }[provider])
        key = "limit" if provider == "dify" else "page_size"
        self.assertEqual(parse_qs(parts.query), {"page": [str(page)], key: [str(size)]})
        if provider == "weknora":
            self.assertEqual(request.headers["X-API-Key"], "fixture-key")
            self.assertNotIn("Authorization", request.headers)
        else:
            self.assertEqual(request.headers["Authorization"], "Bearer fixture-key")
        return rows, more

    def test_dify_has_more_survives_filtered_pages_and_stops_on_full_last_page(self):
        hidden = [
            {"id": "x", "name": "Imported", "provider": "external"},
            {"id": "y", "name": "Keywords", "indexing_technique": "economy"},
            {"id": "z", "name": "Pipeline", "runtime_mode": "rag_pipeline"},
        ]
        first = {"data": hidden, "has_more": True}
        self.assertEqual(self.page("dify", first, size=3), ([], True))
        visible = [
            {"id": "a", "name": "Classic", "indexing_technique": "high_quality", "runtime_mode": "general"},
            {"id": "b", "name": "Empty", "indexing_technique": None}, None,
        ]
        last = {"data": visible, "has_more": False}
        self.assertEqual(self.page("dify", last, page=2, size=3),
                         ([Target("a", "Classic"), Target("b", "Empty")], False))

    def test_ragflow_skips_custom_pipelines_and_handles_missing_pagination_metadata(self):
        first = {"code": 0, "data": [{"id": "r", "name": "Office", "embd_id": "model@provider"},
                                      {"id": "c", "name": "Custom", "parse_type": 2}]}
        self.assertEqual(self.page("ragflow", first), ([Target("r", "Office", "model@provider")], True))
        self.assertEqual(self.page("ragflow", {"code": "0", "data": []}, page=2), ([], False))

    def test_weknora_unpaginated_list_is_sliced_before_filtering(self):
        response = {"success": True, "data": [
            {"id": "f", "name": "Answers", "type": "faq"}, {"id": "a", "name": "Alpha"},
            {"id": "b", "name": "Beta", "type": "document"},
        ]}
        self.assertEqual(self.page("weknora", response, 1), ([Target("a", "Alpha")], True))
        self.assertEqual(self.page("weknora", response, 2), ([Target("b", "Beta")], False))
        self.assertEqual(self.page("weknora", response, 3), ([], False))

    def test_paginated_weknora_response_is_never_sliced_a_second_time(self):
        response = {"success": True, "total": 3, "data": [{"id": "b", "name": "Beta"}]}
        for metadata in ({}, {"page": 2}, {"has_more": False}):
            with self.subTest(metadata=metadata):
                self.assertEqual(self.page("weknora", {**response, **metadata}, 2),
                                 ([Target("b", "Beta")], False))

    def test_rejected_and_malformed_payloads_are_distinct_from_empty_results(self):
        for provider, payload in [
            ("dify", {"data": {}}), ("weknora", {"success": False, "data": []}),
            ("ragflow", {"code": 401, "data": []}),
        ]:
            with self.subTest(provider=provider), self.assertRaises(ProfileError):
                self.page(provider, payload)

    def test_invalid_pagination_never_reaches_the_service(self):
        for number, size in ((0, 10), (1, 0), (1, 101), (1.5, 10), (True, 10), (1, 2.5)):
            with self.subTest(number=number, size=size), self.assertRaises(ValueError):
                self.page("dify", {"data": []}, number, size)
        self.assertFalse(self.requests)
