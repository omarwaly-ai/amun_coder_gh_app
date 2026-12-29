"""Prune GitHub JSON before it reaches the agent.

Every endpoint's minimal output lives here and nowhere else: each route pairs
an action (GET/POST/PUT) and a URL pattern with the exact fields to keep.
Error bodies match no route (empty method) and fall through to _strip_noise.
"""

from __future__ import annotations

import copy
import json
import re
import urllib.parse
from typing import Any

_LOGIN = {"login": True}
_LABELS = [{"name": True, "description": True}]
_MILESTONE = {"title": True}
_PR_BRANCH = {"ref": True, "sha": True}
_BANNED_KEYS = {
    "node_id", "_links", "avatar_url", "gravatar_id", "url", "followers_url",
    "following_url", "gists_url", "starred_url", "subscriptions_url",
    "organizations_url", "repos_url", "events_url", "received_events_url",
    "site_admin", "performed_via_github_app", "reactions", "body_html", "body_text",
}
_ACTOR_KEYS = {"user", "sender", "author", "assignee", "actor", "closed_by"}

# REST-verified MinimalIssue subset (issue_read).
_ISSUE_SCHEMA = {
    "number": True,
    "title": True,
    "body": True,
    "state": True,
    "state_reason": True,
    "draft": True,
    "locked": True,
    "html_url": True,
    "user": _LOGIN,
    "author_association": True,
    "labels": _LABELS,
    "assignees": [_LOGIN],
    "milestone": _MILESTONE,
    "comments": True,
    "reactions": True,
    "created_at": True,
    "updated_at": True,
    "closed_at": True,
    "closed_by": _LOGIN,
    "sub_issues_summary": True,
}
# listIssuesItemFieldEnum adjusted to REST: GraphQL-only field_values dropped,
# pull_request kept so issues and PRs can be told apart on this endpoint.
_ISSUE_LIST_ITEM_SCHEMA = {
    "number": True,
    "title": True,
    "body": True,
    "state": True,
    "user": _LOGIN,
    "labels": _LABELS,
    "assignees": [_LOGIN],
    "comments": True,
    "created_at": True,
    "updated_at": True,
    "pull_request": True,
}
# MinimalPullRequest; head/base keep ref + sha (the SHA source for review/merge).
_PULL_REQUEST_SCHEMA = {
    "number": True,
    "title": True,
    "body": True,
    "state": True,
    "draft": True,
    "merged": True,
    "mergeable_state": True,
    "html_url": True,
    "user": _LOGIN,
    "labels": _LABELS,
    "assignees": [_LOGIN],
    "requested_reviewers": [_LOGIN],
    "merged_by": _LOGIN,
    "head": _PR_BRANCH,
    "base": _PR_BRANCH,
    "additions": True,
    "deletions": True,
    "changed_files": True,
    "commits": True,
    "comments": True,
    "created_at": True,
    "updated_at": True,
    "closed_at": True,
    "merged_at": True,
    "milestone": _MILESTONE,
}
_COMMENT_SCHEMA = {"id": True, "user": _LOGIN, "body": True, "created_at": True, "updated_at": True}
_REVIEW_COMMENT_SCHEMA = {
    "id": True, "in_reply_to_id": True, "pull_request_review_id": True, "user": _LOGIN,
    "body": True, "created_at": True, "updated_at": True, "path": True, "line": True,
    "side": True, "start_line": True, "start_side": True, "diff_hunk": True,
    "commit_id": True, "original_commit_id": True,
}
_REVIEW_SCHEMA = {
    "id": True, "user": _LOGIN, "state": True, "body": True, "submitted_at": True, "commit_id": True,
}
_CHECK_RUNS_SCHEMA = {
    "total_count": True,
    "check_runs": [{
        "id": True, "name": True, "status": True, "conclusion": True,
        "output": {"title": True, "summary": True}, "annotations_count": True,
        "head_sha": True, "started_at": True, "completed_at": True, "html_url": True,
    }],
}
_TIMELINE_SCHEMA = {
    "event": True, "actor": _LOGIN, "created_at": True, "label": {"name": True},
    "assignee": _LOGIN, "commit_id": True,
}
_CREATE_RESULT_SCHEMA = {"id": True, "html_url": True, "number": True}
_COMMENT_RESULT_SCHEMA = {"id": True, "html_url": True}
_MERGE_RESULT_SCHEMA = {"merged": True, "message": True, "sha": True}
_REVIEW_RESULT_SCHEMA = {"id": True, "state": True, "html_url": True}
_INSTALLATION_REPOSITORIES_SCHEMA = {"repositories": [{"full_name": True}]}

_ROUTED_SCHEMAS = (
    ("GET", r"/installation/repositories", _INSTALLATION_REPOSITORIES_SCHEMA),
    ("GET", r"/repos/[^/]+/[^/]+/issues", _ISSUE_LIST_ITEM_SCHEMA),
    ("POST", r"/repos/[^/]+/[^/]+/issues", _CREATE_RESULT_SCHEMA),
    ("GET", r"/repos/[^/]+/[^/]+/issues/\d+", _ISSUE_SCHEMA),
    ("GET", r"/repos/[^/]+/[^/]+/issues/\d+/comments", _COMMENT_SCHEMA),
    ("POST", r"/repos/[^/]+/[^/]+/issues/\d+/comments", _COMMENT_RESULT_SCHEMA),
    ("GET", r"/repos/[^/]+/[^/]+/issues/\d+/timeline", _TIMELINE_SCHEMA),
    ("GET", r"/repos/[^/]+/[^/]+/pulls", _PULL_REQUEST_SCHEMA),
    ("POST", r"/repos/[^/]+/[^/]+/pulls", _CREATE_RESULT_SCHEMA),
    ("GET", r"/repos/[^/]+/[^/]+/pulls/\d+", _PULL_REQUEST_SCHEMA),
    ("PUT", r"/repos/[^/]+/[^/]+/pulls/\d+/merge", _MERGE_RESULT_SCHEMA),
    ("POST", r"/repos/[^/]+/[^/]+/pulls/\d+/reviews", _REVIEW_RESULT_SCHEMA),
    ("GET", r"/repos/[^/]+/[^/]+/pulls/\d+/reviews", _REVIEW_SCHEMA),
    ("GET", r"/repos/[^/]+/[^/]+/pulls/\d+/comments", _REVIEW_COMMENT_SCHEMA),
    ("GET", r"/repos/[^/]+/[^/]+/commits/[^/]+/check-runs", _CHECK_RUNS_SCHEMA),
)


def _pick(value: Any, schema: Any) -> Any:
    if schema is True:
        return value
    if isinstance(schema, list):
        item_schema = schema[0]
        return [_pick(item, item_schema) for item in value] if isinstance(value, list) else value
    if isinstance(schema, dict):
        if isinstance(value, list):
            return [_pick(item, schema) for item in value]
        if isinstance(value, dict):
            return {key: _pick(value[key], rule) for key, rule in schema.items() if key in value}
    return value


def _strip_noise(value: Any) -> Any:
    if isinstance(value, list):
        return [_strip_noise(item) for item in value]
    if not isinstance(value, dict):
        return value
    cleaned = {}
    for key, item in value.items():
        if key in _BANNED_KEYS:
            continue
        if key in _ACTOR_KEYS and isinstance(item, dict):
            cleaned[key] = item.get("login") or item.get("name")
        else:
            cleaned[key] = _strip_noise(item)
    return cleaned


def _serialized(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _list_notice(kept: int, total: int) -> dict[str, str]:
    return {"_notice": f"Truncated to {kept} of {total} items to protect context. Use per_page or a narrower endpoint."}


def _clamp_list(value: list[Any]) -> list[Any]:
    total = len(value)
    low, high = 0, total
    best: list[Any] = [_list_notice(0, total)]
    while low <= high:
        kept = (low + high) // 2
        candidate = [*value[:kept], _list_notice(kept, total)]
        if len(_serialized(candidate)) <= 19_500:
            best = candidate
            low = kept + 1
        else:
            high = kept - 1
    return best


def _longest_string_path(value: Any, path: tuple[Any, ...] = ()) -> tuple[tuple[Any, ...], int]:
    if isinstance(value, str):
        return path, len(value)
    best: tuple[tuple[Any, ...], int] = ((), 0)
    children = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, child in children:
        candidate = _longest_string_path(child, (*path, key))
        if candidate[1] > best[1]:
            best = candidate
    return best


def _truncate_at_path(value: Any, path: tuple[Any, ...], new_length: int) -> None:
    target = value
    for part in path[:-1]:
        target = target[part]
    key = path[-1]
    target[key] = target[key][:new_length]


def _clamp_object(value: Any) -> Any:
    result = copy.deepcopy(value)
    if isinstance(result, dict):
        result["_notice"] = "Large response truncated to protect context; narrow the request."
    while len(_serialized(result)) > 20_000:
        path, length = _longest_string_path(result)
        if not path or not length:
            break
        excess = len(_serialized(result)) - 19_500
        _truncate_at_path(result, path, max(0, length - excess))
    if len(_serialized(result)) <= 20_000:
        return result
    text = _serialized(value)
    notice = "Large response serialized as truncated text to protect context."
    low, high = 0, len(text)
    best = {"_notice": notice, "data": ""}
    while low <= high:
        length = (low + high) // 2
        candidate = {"_notice": notice, "data": text[:length]}
        if len(_serialized(candidate)) <= 19_500:
            best = candidate
            low = length + 1
        else:
            high = length - 1
    return best


def _clamp_nested_list(value: dict[str, Any]) -> Any:
    list_keys = [key for key, item in value.items() if isinstance(item, list)]
    if not list_keys:
        return _clamp_object(value)
    key = max(list_keys, key=lambda name: len(_serialized(value[name])))
    items = value[key]
    total = len(items)
    low, high = 0, total
    best: dict[str, Any] | None = None
    while low <= high:
        kept = (low + high) // 2
        candidate = {**value, key: items[:kept], "_notice": _list_notice(kept, total)["_notice"]}
        if len(_serialized(candidate)) <= 19_500:
            best = candidate
            low = kept + 1
        else:
            high = kept - 1
    return best if best is not None else _clamp_object(value)


def _clamp_size(data: Any) -> Any:
    if len(_serialized(data)) <= 20_000:
        return data
    if isinstance(data, list):
        return _clamp_list(data)
    if isinstance(data, dict):
        return _clamp_nested_list(data)
    return _clamp_object(data)


def prune_response(data: Any, endpoint: str, method: str = "") -> Any:
    """Apply the route's allowlist (matched by action + path), generic cleanup, and the context ceiling."""
    path = urllib.parse.unquote(urllib.parse.urlsplit(endpoint).path)
    pruned = data
    for route_method, pattern, schema in _ROUTED_SCHEMAS:
        if method == route_method and re.fullmatch(pattern, path):
            pruned = _pick(data, schema)
            break
    else:
        pruned = _strip_noise(data)
    return _clamp_size(pruned)


def clamp_context(data: Any) -> Any:
    """Apply the same hard size ceiling to an entire tool response wrapper."""
    return _clamp_size(data)
