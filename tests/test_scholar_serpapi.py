"""Offline checks for the SerpApi adapter; no credentials or live requests."""

from copy import deepcopy
from email.message import Message
from http.client import IncompleteRead
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import traceback
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scholar_serpapi as adapter


PROFILE_ID = "S4HPuI4AAAAJ"
FAKE_KEY = "test-only-sensitive-key"


def result_fixture():
    return {
        "search_metadata": {"status": "Success", "processed_at": "2026-12-01 08:10:11 UTC"},
        "search_parameters": {"engine": "google_scholar_author", "author_id": PROFILE_ID},
        "author": {"name": "Chao Mao"},
        "cited_by": {"table": [
            {"citations": {"all": 130, "since_2021": 125}},
            {"h_index": {"all": 6}}, {"i10_index": {"all": 6}},
        ]},
        "articles": [{
            "citation_id": PROFILE_ID + ":paper_1",
            "title": "An example paper", "authors": "C Mao, A Author",
            "publication": "IEEE Signal Processing Letters 32, 1-5, 2025",
            "year": "2025", "cited_by": {"value": 12},
            "link": "https://untrusted.example/paper",
        }],
    }


class SerpApiTests(unittest.TestCase):
    def setUp(self):
        self.data = result_fixture()

    def fetch(self, data=None, raw=None):
        with patch.object(adapter, "build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = raw if raw is not None else json.dumps(
                self.data if data is None else data).encode()
            result = adapter.fetch_profile(FAKE_KEY, PROFILE_ID)
            return result, opener

    def invalid(self, data):
        with self.assertRaises(adapter.SerpApiError) as raised:
            self.fetch(data)
        self.assertEqual(raised.exception.code, "validation_error")

    def test_success_mapping_request_and_safe_permalink(self):
        result, opener = self.fetch()
        self.assertEqual(result["profile_id"], PROFILE_ID)
        self.assertEqual(result["metrics"], {"citations": 130, "h_index": 6, "i10_index": 6})
        self.assertEqual(result["updated_at"], "2026-12-01T08:10:11+00:00")
        paper = result["papers"][0]
        self.assertEqual(paper["venue"], "IEEE Signal Processing Letters 32, 1-5")
        self.assertEqual((paper["year"], paper["citations"]), (2025, 12))
        self.assertEqual(urlsplit(paper["url"]).netloc, "scholar.google.com.hk")
        self.assertEqual(parse_qs(urlsplit(paper["url"]).query)["citation_for_view"],
                         [PROFILE_ID + ":paper_1"])
        opener.assert_called_once_with(adapter.NoRedirects)
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(urlsplit(request.full_url).scheme, "https")
        self.assertEqual(urlsplit(request.full_url).netloc, "serpapi.com")
        self.assertEqual(urlsplit(request.full_url).path, "/search.json")
        self.assertEqual(parse_qs(urlsplit(request.full_url).query), {
            "engine": ["google_scholar_author"], "author_id": [PROFILE_ID], "hl": ["en"],
            "num": ["100"], "sort": ["pubdate"], "no_cache": ["true"], "api_key": [FAKE_KEY],
        })

    def test_identity_and_author_validation(self):
        for field, value in (("engine", "google"), ("author_id", "another_profile")):
            with self.subTest(field=field):
                data = deepcopy(self.data)
                data["search_parameters"][field] = value
                self.invalid(data)
        self.data["author"]["name"] = "  "
        self.invalid(self.data)

    def test_all_metrics_required_and_exact_nonnegative_integers(self):
        data = deepcopy(self.data)
        data["cited_by"]["table"].pop()
        self.invalid(data)
        for value in (None, -1, True, "130", 130.0):
            with self.subTest(value=value):
                data = deepcopy(self.data)
                data["cited_by"]["table"][0]["citations"]["all"] = value
                self.invalid(data)
        self.data["cited_by"]["table"].append(deepcopy(self.data["cited_by"]["table"][0]))
        self.invalid(self.data)

    def test_incomplete_empty_and_duplicate_articles_rejected(self):
        for size in (0, 100, 101):
            with self.subTest(size=size):
                data = deepcopy(self.data)
                data["articles"] *= size
                self.invalid(data)
        for key in ("pagination", "serpapi_pagination"):
            data = deepcopy(self.data)
            data[key] = {"next": "https://example.test/next"}
            self.invalid(data)
        self.data["articles"] *= 2
        self.invalid(self.data)

    def test_paper_identity_and_strings_rejected(self):
        for field, value in (("citation_id", "other:paper"), ("citation_id", PROFILE_ID + ":bad/id"),
                             ("title", ""), ("authors", None), ("publication", 2025),
                             ("year", True), ("year", "unknown"), ("cited_by", "invalid")):
            with self.subTest(field=field, value=value):
                data = deepcopy(self.data)
                data["articles"][0][field] = value
                self.invalid(data)

    def test_optional_year_and_zero_citations(self):
        for cited in (None, {}, {"value": None}):
            with self.subTest(cited=cited):
                self.data["articles"][0].update(year=None, cited_by=cited)
                result, _ = self.fetch()
                self.assertIsNone(result["papers"][0]["year"])
                self.assertEqual(result["papers"][0]["citations"], 0)
        del self.data["articles"][0]["cited_by"]
        del self.data["articles"][0]["year"]
        result, _ = self.fetch()
        self.assertEqual(result["papers"][0]["citations"], 0)

    def test_real_paper_with_missing_or_null_publication(self):
        article = {
            "citation_id": PROFILE_ID + ":dhFuZR0502QC",
            "title": "Medical Department Classification Based on Patient Describing Symptoms",
            "authors": "C Mao, Q Zhu, R Chen, W Su",
            "year": "2022", "cited_by": {"value": 2},
        }
        self.data["articles"] = [article]
        for has_publication in (False, True):
            with self.subTest(null_publication=has_publication):
                if has_publication:
                    article["publication"] = None
                result, _ = self.fetch()
                paper = result["papers"][0]
                self.assertEqual(paper["id"], article["citation_id"])
                self.assertEqual(paper["title"], article["title"])
                self.assertEqual(paper["authors"], article["authors"])
                self.assertEqual(paper["year"], 2022)
                self.assertEqual(paper["venue"], "")

    def test_optional_publication_rejects_non_string_values(self):
        for value in (False, 0, 2022, [], {}):
            with self.subTest(value=value):
                self.data["articles"][0]["publication"] = value
                self.invalid(self.data)

    def test_only_matching_terminal_year_removed(self):
        for venue in ("Journal, 2024", "Journal 2025", "Journal, 2025, supplement"):
            with self.subTest(venue=venue):
                self.data["articles"][0]["publication"] = venue
                result, _ = self.fetch()
                self.assertEqual(result["papers"][0]["venue"], venue)

    def test_processed_time_required_and_normalized_without_clock_fallback(self):
        for stamp in (None, "invalid", "2026-12-01T08:10:11"):
            with self.subTest(stamp=stamp):
                self.data["search_metadata"]["processed_at"] = stamp
                self.invalid(self.data)
        self.data["search_metadata"]["processed_at"] = "2026-12-01T16:10:11+08:00"
        result, _ = self.fetch()
        self.assertEqual(result["updated_at"], "2026-12-01T08:10:11+00:00")

    def safe_error(self, action, code):
        output = StringIO()
        with patch.object(sys, "stdout", output), patch.object(sys, "stderr", output):
            try:
                action()
            except adapter.SerpApiError as error:
                self.assertEqual(error.code, code)
                diagnostic = "".join(traceback.format_exception(error)) + output.getvalue()
                self.assertNotIn(FAKE_KEY, diagnostic)
                self.assertNotIn("provider-private-detail", diagnostic)
                self.assertNotIn("https://serpapi.com/search", diagnostic)
                self.assertIsNone(error.__context__)
            else:
                self.fail("expected a safe SerpApiError")

    def test_provider_and_invalid_json_errors_are_safe(self):
        self.data["search_metadata"]["status"] = "Error"
        self.data["error"] = "provider-private-detail " + FAKE_KEY
        self.safe_error(lambda: self.fetch(), "provider_error")
        self.safe_error(lambda: self.fetch(raw=("invalid " + FAKE_KEY).encode()), "validation_error")

    @patch.object(adapter.time, "sleep")
    @patch.object(adapter, "build_opener")
    def test_denials_do_not_retry_and_errors_do_not_leak(self, opener, sleep):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                opener.reset_mock()
                opener.return_value.open.side_effect = HTTPError(
                    "https://serpapi.com/search.json?api_key=" + FAKE_KEY,
                    status, "provider-private-detail " + FAKE_KEY, Message(), BytesIO())
                self.safe_error(lambda: adapter.fetch_profile(FAKE_KEY, PROFILE_ID), f"http_{status}")
                self.assertEqual(opener.return_value.open.call_count, 1)
                sleep.assert_not_called()

    @patch.object(adapter.time, "sleep")
    @patch.object(adapter, "build_opener")
    def test_temporary_http_failure_recovers(self, opener, sleep):
        opened = opener.return_value.open.return_value
        opened.__enter__.return_value.read.return_value = json.dumps(self.data).encode()
        opener.return_value.open.side_effect = [HTTPError(
            "https://serpapi.com/search.json?api_key=" + FAKE_KEY, 503, "unavailable", Message(), BytesIO()),
            opened]
        result = adapter.fetch_profile(FAKE_KEY, PROFILE_ID)
        self.assertEqual(result["metrics"]["citations"], 130)
        self.assertEqual(opener.return_value.open.call_count, 2)
        sleep.assert_called_once_with(5)

    @patch.object(adapter.time, "sleep")
    @patch.object(adapter, "build_opener")
    def test_persistent_temporary_http_failure_stops_after_three_attempts(self, opener, sleep):
        opener.return_value.open.side_effect = [HTTPError(
            "https://serpapi.com/search.json?api_key=" + FAKE_KEY, 503,
            "provider-private-detail " + FAKE_KEY, Message(), BytesIO()) for _ in range(3)]
        self.safe_error(lambda: adapter.fetch_profile(FAKE_KEY, PROFILE_ID), "http_503")
        self.assertEqual(opener.return_value.open.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [5, 15])

    @patch.object(adapter.time, "sleep")
    @patch.object(adapter, "build_opener")
    def test_network_retries_bounded_and_safe(self, opener, sleep):
        for failure in (URLError("provider-private-detail " + FAKE_KEY),
                        IncompleteRead(FAKE_KEY.encode())):
            with self.subTest(kind=type(failure).__name__):
                opener.reset_mock()
                sleep.reset_mock()
                opener.return_value.open.side_effect = failure
                self.safe_error(lambda: adapter.fetch_profile(FAKE_KEY, PROFILE_ID), "network_error")
                self.assertEqual(opener.return_value.open.call_count, 3)
                self.assertEqual([call.args[0] for call in sleep.call_args_list], [5, 15])

    def test_redirect_is_rejected(self):
        handler = adapter.NoRedirects()
        self.safe_error(lambda: handler.redirect_request(None, None, 302, "moved", {},
                                                        "https://example.test/?key=" + FAKE_KEY), "redirect")

    @patch.object(adapter, "build_opener")
    def test_missing_key_never_makes_request(self, opener):
        self.safe_error(lambda: adapter.fetch_profile("", PROFILE_ID), "configuration_error")
        opener.assert_not_called()


if __name__ == "__main__":
    unittest.main()
