"""Web search through a search service's API, when a key for one is set."""

import json
import logging
import random
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

log = logging.getLogger("web-browser.search")


def by_api(query: str, num_results: int, engine: str, config: dict) -> tuple[str, bool]:
    """The results of the first service that answers, as JSON, and whether
    any service was asked.  With two keys the services take turns."""
    providers = []
    if str(config.get("SERPAPI_API_KEY") or "").strip():
        providers.append(("serpapi", str(config["SERPAPI_API_KEY"]).strip()))
    if str(config.get("BRAVE_SEARCH_API_KEY") or "").strip():
        providers.append(("brave", str(config["BRAVE_SEARCH_API_KEY"]).strip()))
    random.shuffle(providers)
    for name, key in providers:
        if name == "serpapi":
            result = _search_via_serpapi(query, num_results, engine, key)
        else:
            result = _search_via_brave(query, num_results, key)
        try:
            failed = "error" in json.loads(result)
        except (json.JSONDecodeError, TypeError):
            failed = True
        if not failed:
            return result, True
        log.warning("Search service %s failed, trying the next", name)
    return "", bool(providers)


def _search_via_serpapi(query: str, num_results: int, engine: str, api_key: str) -> str:
    """Perform a search using SerpAPI and return structured results."""
    params: dict[str, str | int] = {
        "q": query,
        "api_key": api_key,
        "num": min(num_results, 20),
    }

    if engine == "duckduckgo":
        params["engine"] = "duckduckgo"
    else:
        params["engine"] = "google"
        params["gl"] = "de"
        params["hl"] = "de"

    url = f"https://serpapi.com/search?{urlencode(params)}"
    log.info("SerpAPI search: engine=%s query=%r", engine, query)

    try:
        req = Request(url)
        req.add_header("Accept", "application/json")
        with urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        log.warning("SerpAPI HTTP error %d: %s", exc.code, body)
        return json.dumps(
            {
                "error": f"SerpAPI returned HTTP {exc.code}",
                "detail": body,
            }
        )
    except (URLError, TimeoutError) as exc:
        log.warning("SerpAPI request failed: %s", exc)
        return json.dumps({"error": f"SerpAPI request failed: {exc}"})

    # Extract organic results
    results = []
    for item in data.get("organic_results", [])[:num_results]:
        result = {
            "position": item.get("position"),
            "title": item.get("title", ""),
            "url": item.get("link", ""),
            "snippet": item.get("snippet", ""),
        }
        # Include displayed link if available
        displayed_link = item.get("displayed_link")
        if displayed_link:
            result["displayed_link"] = displayed_link
        results.append(result)

    # Include knowledge graph if present
    knowledge_graph = data.get("knowledge_graph")
    kg_summary = None
    if knowledge_graph:
        kg_summary = {
            "title": knowledge_graph.get("title", ""),
            "type": knowledge_graph.get("type", ""),
            "description": knowledge_graph.get("description", ""),
        }
        # Include key attributes (address, phone, etc.)
        for key in ("address", "phone", "website", "rating", "hours", "price", "review_count"):
            val = knowledge_graph.get(key)
            if val:
                kg_summary[key] = val

    # Include answer box if present
    answer_box = data.get("answer_box")
    answer = None
    if answer_box:
        answer = {
            "type": answer_box.get("type", ""),
            "title": answer_box.get("title", ""),
            "answer": answer_box.get("answer", answer_box.get("snippet", "")),
        }

    response: dict[str, Any] = {
        "status": "ok",
        "source": "serpapi",
        "engine": data.get("search_metadata", {}).get("google_url", ""),
        "query": query,
        "results": results,
        "total_results": len(results),
    }
    if kg_summary:
        response["knowledge_graph"] = kg_summary
    if answer:
        response["answer_box"] = answer

    return json.dumps(response)


def _search_via_brave(query: str, num_results: int, api_key: str) -> str:
    """Perform a search using the Brave Search API and return structured results."""
    params: dict[str, str | int] = {
        "q": query,
        "count": min(num_results, 20),
        "country": "DE",
        "search_lang": "de",
    }

    url = f"https://api.search.brave.com/res/v1/web/search?{urlencode(params)}"
    log.info("Brave Search: query=%r", query)

    try:
        req = Request(url)
        req.add_header("Accept", "application/json")
        req.add_header("Accept-Encoding", "identity")
        req.add_header("X-Subscription-Token", api_key)
        with urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        log.warning("Brave Search HTTP error %d: %s", exc.code, body)
        return json.dumps(
            {
                "error": f"Brave Search returned HTTP {exc.code}",
                "detail": body,
            }
        )
    except (URLError, TimeoutError) as exc:
        log.warning("Brave Search request failed: %s", exc)
        return json.dumps({"error": f"Brave Search request failed: {exc}"})

    # Extract web results
    results = []
    for i, item in enumerate(data.get("web", {}).get("results", [])[:num_results], 1):
        result = {
            "position": i,
            "title": item.get("title", ""),
            "url": item.get("url", ""),
            "snippet": item.get("description", ""),
        }
        profile = item.get("profile")
        if profile and profile.get("long_name"):
            result["displayed_link"] = profile["long_name"]
        results.append(result)

    response: dict[str, Any] = {
        "status": "ok",
        "source": "brave",
        "query": query,
        "results": results,
        "total_results": len(results),
    }

    return json.dumps(response)
