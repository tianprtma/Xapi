"""Unit tests for formatter — GQL → X API v2 normalizers."""

import pytest
from formatter import (
    _user_result_to_obj,
    _tweet_result_to_obj,
    format_tweet,
    format_user,
    format_tweet_collection,
    format_error,
)


class TestUserNormalizer:
    def test_user_result_to_obj_minimal(self):
        """Minimal valid user_result with legacy fields."""
        ur = {
            "rest_id": "123",
            "legacy": {
                "name": "Test User",
                "screen_name": "testuser",
                "followers_count": 100,
                "friends_count": 50,
                "statuses_count": 10,
            },
        }
        obj = _user_result_to_obj(ur)
        assert obj is not None
        assert obj["id"] == "123"
        assert obj["name"] == "Test User"
        assert obj["username"] == "testuser"
        assert obj["public_metrics"]["followers_count"] == 100
        assert obj["public_metrics"]["following_count"] == 50
        assert obj["public_metrics"]["tweet_count"] == 10

    def test_user_result_to_obj_none_input(self):
        assert _user_result_to_obj(None) is None
        assert _user_result_to_obj({}) is None

    def test_user_result_to_obj_unavailable(self):
        ur = {"__typename": "UserUnavailable"}
        assert _user_result_to_obj(ur) is None

    def test_user_result_to_obj_with_core_fields(self):
        """Core fields (X v2) take precedence over legacy."""
        ur = {
            "rest_id": "456",
            "legacy": {"name": "Legacy Name", "screen_name": "legacy"},
            "core": {"name": "Core Name", "screen_name": "core_user", "created_at": "2020-01-01"},
        }
        obj = _user_result_to_obj(ur)
        assert obj["name"] == "Core Name"
        assert obj["username"] == "core_user"
        assert obj["created_at"] == "2020-01-01"

    def test_user_result_to_obj_verified(self):
        ur = {
            "rest_id": "789",
            "legacy": {"verified": True},
            "is_blue_verified": True,
        }
        obj = _user_result_to_obj(ur)
        assert obj["verified"] is True

    def test_format_user_not_found(self):
        """format_user should return {errors: [...]} on missing user."""
        result = format_user({})
        assert "errors" in result
        assert result["errors"][0]["type"] == "not_found"


class TestTweetNormalizer:
    def test_tweet_result_to_obj_minimal(self):
        tr = {
            "rest_id": "111",
            "legacy": {
                "full_text": "hello world",
                "created_at": "2024-01-01T00:00:00Z",
                "user_id_str": "999",
                "conversation_id_str": "111",
            },
            "core": {
                "user_results": {
                    "result": {"rest_id": "999", "legacy": {"screen_name": "author"}}
                }
            },
        }
        obj = _tweet_result_to_obj(tr)
        assert obj is not None
        assert obj["id"] == "111"
        assert obj["text"] == "hello world"
        assert obj["author_id"] == "999"

    def test_tweet_result_to_obj_none(self):
        assert _tweet_result_to_obj(None) is None
        assert _tweet_result_to_obj({}) is None

    def test_tweet_result_to_obj_tombstone(self):
        assert _tweet_result_to_obj({"__typename": "TweetTombstone"}) is None

    def test_tweet_result_to_obj_visibility_wrapper(self):
        """TweetWithVisibilityResults should unwrap inner tweet."""
        tr = {
            "__typename": "TweetWithVisibilityResults",
            "tweet": {
                "rest_id": "222",
                "legacy": {"full_text": "wrapped tweet", "user_id_str": "888"},
                "core": {"user_results": {"result": {"rest_id": "888", "legacy": {"screen_name": "x"}}}},
            },
        }
        obj = _tweet_result_to_obj(tr)
        assert obj is not None
        assert obj["id"] == "222"
        assert obj["text"] == "wrapped tweet"

    def test_format_tweet_collection(self):
        """format_tweet_collection should return a v2 list shape."""
        raw = {
            "data": {
                "threaded_conversation_with_injections_v2": {
                    "instructions": [
                        {
                            "type": "TimelineAddEntries",
                            "entries": [
                                {
                                    "entryId": "tweet-123",
                                    "content": {
                                        "itemContent": {
                                            "tweet_results": {
                                                "result": {
                                                    "rest_id": "123",
                                                    "legacy": {
                                                        "full_text": "hello",
                                                        "user_id_str": "456",
                                                    },
                                                    "core": {
                                                        "user_results": {
                                                            "result": {
                                                                "rest_id": "456",
                                                                "legacy": {"screen_name": "u"},
                                                            }
                                                        }
                                                    },
                                                }
                                            }
                                        }
                                    },
                                }
                            ],
                        }
                    ]
                }
            }
        }
        result = format_tweet_collection(raw)
        assert "data" in result

    def test_tweet_result_to_obj_edit_history_unedited(self):
        tr = {
            "rest_id": "100",
            "legacy": {"full_text": "hello", "user_id_str": "1"},
            "edit_control": {"edit_tweet_ids": ["100"], "edits_remaining": "5"},
        }
        obj = _tweet_result_to_obj(tr)
        assert obj is not None
        assert obj["edit_history_tweet_ids"] == ["100"]

    def test_tweet_result_to_obj_edit_history_initial_version(self):
        tr = {
            "rest_id": "100",
            "legacy": {"full_text": "v1", "user_id_str": "1"},
            "edit_control": {"edit_tweet_ids": ["100", "200"], "edits_remaining": "4"},
        }
        obj = _tweet_result_to_obj(tr)
        assert obj is not None
        assert obj["edit_history_tweet_ids"] == ["100", "200"]

    def test_tweet_result_to_obj_edit_history_edited_version(self):
        tr = {
            "rest_id": "200",
            "legacy": {"full_text": "v2", "user_id_str": "1"},
            "edit_control": {
                "edit_control_initial": {
                    "edit_tweet_ids": ["100", "200"],
                    "edits_remaining": "4",
                },
                "initial_tweet_id": "100",
            },
        }
        obj = _tweet_result_to_obj(tr)
        assert obj is not None
        assert obj["edit_history_tweet_ids"] == ["100", "200"]

    def test_tweet_result_to_obj_edit_history_missing_edit_control(self):
        tr = {"rest_id": "300", "legacy": {"full_text": "plain"}}
        obj = _tweet_result_to_obj(tr)
        assert obj is not None
        assert obj["edit_history_tweet_ids"] == ["300"]


class TestFormatError:
    def test_format_error_structure(self):
        result = format_error("Test Title", "test detail", "test_type", 400)
        assert "errors" in result
        assert result["errors"][0]["title"] == "Test Title"
        assert result["errors"][0]["detail"] == "test detail"
        assert result["errors"][0]["type"] == "test_type"
        assert result["errors"][0]["status"] == 400



def test_format_tweet_collection_extracts_cursor_from_timeline_replace_entry():
    """Halaman ke-2+ SearchTimeline/Timeline mengirim cursor Bottom melalui
    instruksi `TimelineReplaceEntry` — harus tetap terekstrak ke meta.next_token."""
    gql = {
        "data": {
            "search_by_raw_query": {
                "search_timeline": {
                    "timeline": {
                        "instructions": [
                            {
                                "type": "TimelineAddEntries",
                                "entries": [
                                    {
                                        "content": {
                                            "itemContent": {
                                                "itemType": "TimelineTweet",
                                                "tweet_results": {
                                                    "result": {
                                                        "rest_id": "1900000000000000001",
                                                        "legacy": {
                                                            "id_str": "1900000000000000001",
                                                            "full_text": "!report tweet ini",
                                                            "user_id_str": "42",
                                                        },
                                                    }
                                                },
                                            }
                                        }
                                    }
                                ],
                            },
                            {
                                "type": "TimelineReplaceEntry",
                                "entry_id_to_replace": "cursor-bottom-0",
                                "entry": {
                                    "content": {
                                        "entryType": "TimelineTimelineCursor",
                                        "cursorType": "Bottom",
                                        "value": "DAABCgABGpage3cursor",
                                    }
                                },
                            },
                        ]
                    }
                }
            }
        }
    }
    res = format_tweet_collection(gql)
    assert len(res["data"]) == 1
    assert res["meta"]["next_token"] == "DAABCgABGpage3cursor"


class TestTweetUnavailableAndTombstone:
    def test_tweet_result_to_obj_rejects_unavailable_and_missing_id(self):
        assert _tweet_result_to_obj({"__typename": "TweetUnavailable", "reason": "NsfwViewerHasNoStatedAge"}) is None
        assert _tweet_result_to_obj({"__typename": "Tweet", "legacy": {"full_text": "orphan"}}) is None

    def test_format_tweet_unavailable_age_gate_returns_403_error(self):
        gql = {
            "data": {
                "tweetResult": {
                    "result": {
                        "__typename": "TweetUnavailable",
                        "reason": "NsfwViewerHasNoStatedAge",
                    }
                }
            }
        }
        out = format_tweet(gql)
        assert "data" not in out
        err = out["errors"][0]
        assert err["type"] == "tweet_unavailable"
        assert err["status"] == 403
        assert err["reason"] == "NsfwViewerHasNoStatedAge"

    def test_format_tweet_unavailable_bounce_deleted_stays_not_found(self):
        gql = {
            "data": {
                "tweetResult": {
                    "result": {
                        "__typename": "TweetUnavailable",
                        "reason": "BounceDeleted",
                    }
                }
            }
        }
        out = format_tweet(gql)
        assert out["errors"][0]["type"] == "not_found"

    def test_format_tweet_tombstone_suspended_vs_deleted(self):
        suspended = {
            "data": {
                "tweetResult": {
                    "result": {
                        "__typename": "TweetTombstone",
                        "tombstone": {
                            "text": {"text": "This Post is from a suspended account."}
                        },
                    }
                }
            }
        }
        out_susp = format_tweet(suspended)
        assert out_susp["errors"][0]["type"] == "tweet_unavailable"
        assert out_susp["errors"][0]["status"] == 403

        deleted = {
            "data": {
                "tweetResult": {
                    "result": {
                        "__typename": "TweetTombstone",
                        "tombstone": {
                            "text": {"text": "This Post was deleted by the Post author."}
                        },
                    }
                }
            }
        }
        assert format_tweet(deleted)["errors"][0]["type"] == "not_found"

        empty_tomb = {"data": {"tweetResult": {"result": {"__typename": "TweetTombstone"}}}}
        assert format_tweet(empty_tomb)["errors"][0]["type"] == "not_found"

    def test_format_tweet_visibility_wrapper_around_unavailable(self):
        gql = {
            "data": {
                "tweetResult": {
                    "result": {
                        "__typename": "TweetWithVisibilityResults",
                        "tweet": {
                            "__typename": "TweetUnavailable",
                            "reason": "NsfwLoggedOut",
                        },
                    }
                }
            }
        }
        out = format_tweet(gql)
        assert out["errors"][0]["type"] == "tweet_unavailable"
        assert out["errors"][0]["status"] == 403
        assert out["errors"][0]["reason"] == "NsfwLoggedOut"

    def test_format_tweet_collection_skips_unavailable_entries(self):
        gql = {
            "data": {
                "user": {
                    "result": {
                        "timeline_v2": {
                            "timeline": {
                                "instructions": [
                                    {
                                        "type": "TimelineAddEntries",
                                        "entries": [
                                            {
                                                "entryId": "tweet-1",
                                                "content": {
                                                    "itemContent": {
                                                        "itemType": "TimelineTweet",
                                                        "tweet_results": {
                                                            "result": {
                                                                "__typename": "TweetUnavailable",
                                                                "reason": "NsfwViewerHasNoStatedAge",
                                                            }
                                                        },
                                                    }
                                                },
                                            },
                                            {
                                                "entryId": "tweet-2",
                                                "content": {
                                                    "itemContent": {
                                                        "itemType": "TimelineTweet",
                                                        "tweet_results": {
                                                            "result": {
                                                                "rest_id": "222",
                                                                "legacy": {"full_text": "live"},
                                                            }
                                                        },
                                                    }
                                                },
                                            },
                                        ],
                                    }
                                ]
                            }
                        }
                    }
                }
            }
        }
        res = format_tweet_collection(gql)
        assert [t["id"] for t in res["data"]] == ["222"]
