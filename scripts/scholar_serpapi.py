"""Read and validate a Google Scholar author result from SerpApi.

Schema: https://serpapi.com/google-scholar-author-api
This module never logs a request URL, API key, or provider error body.
"""

from datetime import datetime, timezone
from http.client import HTTPException
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


ENDPOINT = "https://serpapi.com/search.json"
ENGINE = "google_scholar_author"
TRANSIENT_HTTP = {500, 502, 503, 504}


class SerpApiError(ValueError):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SerpApiError("SerpApi redirected the request.", "redirect") from None


def _read_json(request):
    for attempt in range(3):
        try:
            with build_opener(NoRedirects).open(request, timeout=30) as response:
                body = response.read()
        except HTTPError as error:
            status = error.code
            error.close()
            code = f"http_{status}"
            message = f"SerpApi request failed (HTTP {status})."
            retry = status in TRANSIENT_HTTP
        except (URLError, TimeoutError, ConnectionError, HTTPException, OSError):
            code = "network_error"
            message = "SerpApi could not be reached."
            retry = True
        else:
            try:
                return json.loads(body)
            except (ValueError, UnicodeError):
                pass
            raise SerpApiError("SerpApi returned invalid JSON.", "validation_error")

        # Raise outside the except block: the unsafe transport exception is not
        # chained into the public exception or its traceback.
        if not retry or attempt == 2:
            raise SerpApiError(message, code)
        time.sleep((5, 15)[attempt])


def _invalid():
    raise SerpApiError("SerpApi returned an incomplete or invalid author result.",
                       "validation_error")


def _count(value):
    if type(value) is not int or value < 0:
        _invalid()
    return value


def _text(value, required=False):
    if not isinstance(value, str) or (required and not value.strip()):
        _invalid()
    return " ".join(value.split())


def _year(value):
    if value is None or value == "":
        return None
    if type(value) is int and 1000 <= value <= 9999:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}", value):
        return int(value) if int(value) >= 1000 else _invalid()
    _invalid()


def _processed_at(value):
    parsed = None
    if isinstance(value, str):
        try:
            if value.endswith(" UTC"):
                parsed = datetime.strptime(value, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
            else:
                parsed = datetime.fromisoformat(value)
        except ValueError:
            pass
    if parsed is None or parsed.tzinfo is None:
        _invalid()
    return parsed.astimezone(timezone.utc).isoformat()


def _normalize(data, profile_id):
    if not isinstance(data, dict):
        _invalid()
    metadata = data.get("search_metadata")
    if not isinstance(metadata, dict):
        _invalid()
    if data.get("error") or metadata.get("status") != "Success":
        raise SerpApiError("SerpApi did not complete the author search.", "provider_error")
    parameters = data.get("search_parameters")
    author = data.get("author")
    if (not isinstance(parameters, dict) or parameters.get("engine") != ENGINE
            or parameters.get("author_id") != profile_id or not isinstance(author, dict)):
        _invalid()
    _text(author.get("name"), required=True)
    timestamp = _processed_at(metadata.get("processed_at"))

    cited_by = data.get("cited_by")
    table = cited_by.get("table") if isinstance(cited_by, dict) else None
    if not isinstance(table, list):
        _invalid()
    metrics = {}
    for row in table:
        if not isinstance(row, dict):
            _invalid()
        for key in ("citations", "h_index", "i10_index"):
            if key in row:
                if key in metrics or not isinstance(row[key], dict):
                    _invalid()
                metrics[key] = _count(row[key].get("all"))
    if len(metrics) != 3:
        _invalid()

    articles = data.get("articles")
    if not isinstance(articles, list) or not 0 < len(articles) < 100:
        _invalid()
    for key in ("pagination", "serpapi_pagination"):
        pagination = data.get(key)
        if pagination is not None and (not isinstance(pagination, dict) or pagination.get("next")):
            _invalid()

    papers = []
    ids = set()
    for article in articles:
        if not isinstance(article, dict):
            _invalid()
        paper_id = article.get("citation_id")
        if (not isinstance(paper_id, str)
                or not re.fullmatch(re.escape(profile_id) + r":[A-Za-z0-9_-]+", paper_id)
                or paper_id in ids):
            _invalid()
        ids.add(paper_id)
        year = _year(article.get("year"))
        publication = article.get("publication")
        venue = "" if publication is None else _text(publication)
        if year is not None:
            venue = re.sub(r",\s*" + str(year) + r"$", "", venue).rstrip()
        cited = article.get("cited_by")
        if cited is not None and not isinstance(cited, dict):
            _invalid()
        count = cited.get("value") if cited is not None else None
        permalink = urlencode({"view_op": "view_citation", "user": profile_id,
                               "citation_for_view": paper_id})
        papers.append({
            "id": paper_id,
            "title": _text(article.get("title"), required=True),
            "authors": _text(article.get("authors")),
            "venue": venue,
            "year": year,
            "citations": 0 if count is None else _count(count),
            "url": "https://scholar.google.com.hk/citations?" + permalink,
        })
    return {"profile_id": profile_id, "metrics": metrics, "papers": papers,
            "updated_at": timestamp}


def fetch_profile(api_key, profile_id):
    """Return a complete normalized snapshot, or a safe SerpApiError."""
    if not isinstance(api_key, str) or not api_key.strip():
        raise SerpApiError("A SerpApi key is required.", "configuration_error")
    if not isinstance(profile_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", profile_id):
        raise SerpApiError("A valid Scholar profile ID is required.", "configuration_error")
    query = urlencode({"engine": ENGINE, "author_id": profile_id, "hl": "en",
                       "num": 100, "sort": "pubdate", "no_cache": "true", "api_key": api_key})
    request = Request(ENDPOINT + "?" + query, headers={"Accept": "application/json"})
    return _normalize(_read_json(request), profile_id)
