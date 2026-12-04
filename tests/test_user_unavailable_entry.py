"""Regression: entry user yang `UserUnavailable` tetap dihitung di collection.

Kasus nyata (produksi): X membalas timeline Following dengan entry
`user-<id>` yang valid, tapi `user_results.result` = `UserUnavailable`
(`reason: NoReason`). Sebelum fix, entry dibuang oleh formatter sehingga
konsumen (bot JKT48) menganggap akun itu berhenti di-follow -> false unfollow.
"""

from __future__ import annotations

from formatter import format_tweet_collection, format_user


def _cursor(value: str) -> dict:
    return {
        "entryId": "cursor-bottom-1",
        "content": {
            "entryType": "TimelineTimelineCursor",
            "cursorType": "Bottom",
            "value": value,
        },
    }


def _user_item(entry_id: str, result: dict) -> dict:
    return {
        "entryId": entry_id,
        "content": {
            "entryType": "TimelineTimelineItem",
            "itemContent": {
                "itemType": "TimelineUser",
                "user_results": {"result": result},
            },
        },
    }


def _payload(entries: list[dict]) -> dict:
    return {
        "data": {
            "user": {
                "result": {
                    "timeline": {
                        "timeline": {
                            "instructions": [
                                {"type": "TimelineAddEntries", "entries": entries}
                            ]
                        }
                    }
                }
            }
        }
    }


def test_userunavailable_entry_keeps_id_from_entry_id():
    gql = _payload([
        _user_item("user-886471094", {
            "__typename": "UserUnavailable",
            "reason": "NoReason",
        }),
        _user_item("user-123", {
            "__typename": "User",
            "rest_id": "123",
            "core": {"screen_name": "active_user", "name": "Active"},
            "legacy": {},
        }),
        _cursor("0|999"),
    ])

    out = format_tweet_collection(gql, item="user")
    ids = [u["id"] for u in out["data"]]

    assert "886471094" in ids, "entry UserUnavailable harus tetap muncul via entryId"
    assert "123" in ids
    assert len(ids) == 2

    recovered = next(u for u in out["data"] if u["id"] == "886471094")
    assert recovered["unavailable"] is True
    assert recovered["username"] == ""


def test_userunavailable_without_user_entry_id_is_dropped():
    """Entry tanpa prefix `user-<digits>` tetap dibuang (tidak menebak id)."""
    gql = _payload([
        _user_item("module-1", {"__typename": "UserUnavailable", "reason": "NoReason"}),
        _cursor("0|999"),
    ])
    out = format_tweet_collection(gql, item="user")
    assert out["data"] == []


def test_single_user_unavailable_still_not_found():
    """format_user (UserByRestId) tidak berubah: Unavailable tetap Not Found."""
    gql = {"data": {"user": {"result": {"__typename": "UserUnavailable", "reason": "NoReason"}}}}
    out = format_user(gql)
    assert "errors" in out
    assert out["errors"][0]["type"] == "not_found"


def test_unavailable_suspended_reason_stays_dropped():
    """Alasan terminal (suspended/deactivated) tidak di-recover: alur disclaimer
    suspend di bot tetap jalan seperti sebelumnya."""
    gql = _payload([
        _user_item("user-555", {"__typename": "UserUnavailable", "reason": "Suspended"}),
        _user_item("user-666", {"__typename": "UserUnavailable", "reason": "Deactivated"}),
        _cursor("0|999"),
    ])
    out = format_tweet_collection(gql, item="user")
    assert out["data"] == []
