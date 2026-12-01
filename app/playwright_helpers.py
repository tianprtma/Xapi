"""Playwright-based resolvers for endpoints yang tidak dapat di-handle httpx.

X anti-bot di-block direct request ke beberapa GraphQL op (UserByRestId,
SearchTimeline, dll). Pakai Playwright headless browser untuk render halaman
publik + intercept network response.
"""

from __future__ import annotations

import contextvars
from typing import Any, Callable, Optional

from playwright_search import fetch_via_browser, search_via_browser

from .clients import graphql_call, is_dead_proxy_error_result
from .config import redact_proxy_creds

_LAST_RESOLVE_SCREEN_NAME_ERR: contextvars.ContextVar[Optional[dict[str, Any]]] = contextvars.ContextVar(
    "xapi_last_resolve_screen_name_err", default=None
)
_LAST_TWEET_AUTHOR_ERR: contextvars.ContextVar[Optional[dict[str, Any]]] = contextvars.ContextVar(
    "xapi_last_tweet_author_err", default=None
)


def reset_last_resolve_screen_name_err() -> None:
    _LAST_RESOLVE_SCREEN_NAME_ERR.set(None)


def pop_last_resolve_screen_name_err() -> Optional[dict[str, Any]]:
    err = _LAST_RESOLVE_SCREEN_NAME_ERR.get()
    _LAST_RESOLVE_SCREEN_NAME_ERR.set(None)
    return err


def reset_last_tweet_author_err() -> None:
    _LAST_TWEET_AUTHOR_ERR.set(None)


def pop_last_tweet_author_err() -> Optional[dict[str, Any]]:
    err = _LAST_TWEET_AUTHOR_ERR.get()
    _LAST_TWEET_AUTHOR_ERR.set(None)
    return err


async def resolve_screen_name(user_id: str, auth_token: str) -> Optional[str]:
    """Lookup screen_name dari user_id via Playwright (UserByRestId/UserByScreenName)."""
    _LAST_RESOLVE_SCREEN_NAME_ERR.set(None)
    try:
        pw = await fetch_via_browser(
            auth_token=auth_token,
            navigate_url=f"https://x.com/i/user/{user_id}",
            match_path=["/UserByRestId", "/UserByScreenName"],
            timeout=15.0,
        )
        if pw.get("status") != "ok":
            _LAST_RESOLVE_SCREEN_NAME_ERR.set({
                "status": pw.get("status") or "error",
                "http_status": pw.get("http_status") or 502,
                "error": pw.get("error"),
                "data": None,
            })
            return None
        u = (pw.get("data") or {}).get("data", {}).get("user", {}).get("result", {})
        return (
            (u.get("core") or {}).get("screen_name")
            or (u.get("legacy") or {}).get("screen_name")
        )
    except Exception as exc:  # noqa: BLE001
        _LAST_RESOLVE_SCREEN_NAME_ERR.set({
            "status": "error",
            "http_status": 502,
            "error": redact_proxy_creds(f"{type(exc).__name__}: {exc}"),
            "data": None,
        })
        return None


async def tweet_author_handle(tweet_id: str, auth_token: str) -> Optional[str]:
    """Resolve author screen_name dari tweet_id via TweetResultByRestId."""
    _LAST_TWEET_AUTHOR_ERR.set(None)
    try:
        result = await graphql_call(
            "TweetResultByRestId",
            {
                "tweetId": tweet_id,
                "withCommunity": False,
                "includePromotedContent": False,
                "withVoice": False,
            },
            auth_token,
        )
        if result["status"] != "ok":
            _LAST_TWEET_AUTHOR_ERR.set(result)
            return None
        tw = (result.get("data") or {}).get("data", {}).get("tweetResult", {}).get("result", {})
        if tw.get("__typename") == "TweetWithVisibilityResults":
            tw = tw.get("tweet", {}) or {}
        core = (tw.get("core") or {}).get("user_results", {}).get("result", {})
        return (
            (core.get("core") or {}).get("screen_name")
            or (core.get("legacy") or {}).get("screen_name")
        )
    except Exception as exc:  # noqa: BLE001
        _LAST_TWEET_AUTHOR_ERR.set({
            "status": "error",
            "http_status": 502,
            "error": redact_proxy_creds(f"upstream request failed: {type(exc).__name__}: {exc}"),
            "data": None,
        })
        return None


_SEARCH_PRODUCTS: dict[str, str] = {
    "Latest": "Latest",
    "Top": "Top",
    "Media": "Media",
    "People": "People",
}


async def search_timeline_with_fallback(
    *,
    query: str,
    auth_token: str,
    max_results: int = 20,
    cursor: Optional[str] = None,
    search_type: str = "Latest",
    graphql_fn: Optional[Callable[..., Any]] = None,
    browser_fn: Optional[Callable[..., Any]] = None,
) -> dict[str, Any]:
    """Run SearchTimeline GraphQL first, falling back to Playwright only when safe.

    Short-circuits without launching a browser on invalid tokens (401), paginated
    cursors (browser search cannot honour cursors), or dead-proxy failures, and
    preserves upstream 429 rate-limit responses when Playwright fallback errors.
    """
    product = _SEARCH_PRODUCTS.get(search_type, "Latest")
    variables: dict[str, Any] = {
        "rawQuery": query,
        "count": max_results,
        "product": product,
        "querySource": "typed_query",
    }
    if cursor:
        variables["cursor"] = cursor

    gql = await (graphql_fn or graphql_call)(
        "SearchTimeline", variables, auth_token, method="POST"
    )
    if gql.get("status") == "ok":
        return {
            "engine": "graphql",
            "status": "ok",
            "http_status": 200,
            "data": gql.get("data"),
            "error": None,
        }
    if (
        gql.get("status") == "invalid"
        or cursor
        or is_dead_proxy_error_result(gql)
    ):
        return gql

    try:
        pw = await (browser_fn or search_via_browser)(
            auth_token=auth_token, q=query, search_type=search_type
        )
        if pw.get("status") == "error" and gql.get("http_status") == 429:
            return gql
        return {
            "engine": "playwright",
            "status": pw["status"],
            "http_status": pw.get("http_status") or (200 if pw.get("status") == "ok" else 502),
            "data": pw.get("data"),
            "error": pw.get("error"),
        }
    except Exception:  # noqa: BLE001 — PW disabled/launch failed → surface GQL error
        return gql
