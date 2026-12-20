"""The GitHub status check (github.py), against a fake GitHub."""

import httpx
from sqlmodel import Session, select

from app import github
from app.tables import OssPick, OssPr
from test_oss import api, seed  # noqa: F401  (api is a fixture)

ME = "https://github.com/acme/tool/pull/9"

ROUTES = {
    "/repos/acme/tool/issues/1": {"state": "open", "assignees": []},
    "/repos/acme/tool/issues/1/timeline": [{"event": "commented"}],
    "/repos/acme/tool/issues/2": {"state": "open", "assignees": [{"login": "ana"}]},
    "/repos/acme/tool/issues/3": {"state": "closed", "state_reason": "completed"},
    "/repos/acme/tool/issues/4": {"state": "open", "assignees": []},
    "/repos/acme/tool/issues/4/timeline": [{"event": "cross-referenced", "source": {"issue": {
        "number": 7, "state": "open", "pull_request": {}, "html_url": "https://github.com/acme/tool/pull/7", "user": {"login": "bo"}}}}],
    "/repos/acme/tool/issues/5": {"state": "open", "assignees": []},
    "/repos/acme/tool/issues/5/timeline": [{"event": "cross-referenced", "source": {"issue": {
        "number": 9, "state": "open", "pull_request": {}, "html_url": ME, "user": {"login": "me"}}}}],
    "/repos/acme/tool/pulls/9": {"state": "open", "merged": False, "draft": False},
    "/repos/acme/tool/pulls/9/reviews": [{"state": "CHANGES_REQUESTED", "user": {"login": "x"}},
                                         {"state": "APPROVED", "user": {"login": "x"}}],
    "/repos/acme/tool/pulls/10": {"state": "closed", "merged": True},
    "/repos/acme/tool/pulls/11": {"state": "open", "merged": False, "draft": False},
    "/repos/acme/tool/pulls/11/reviews": [{"state": "COMMENTED", "user": {"login": "x"}},
                                          {"state": "CHANGES_REQUESTED", "user": {"login": "y"}}],
}


def fake(request: httpx.Request) -> httpx.Response:
    body = ROUTES.get(request.url.path)
    return httpx.Response(404) if body is None else httpx.Response(200, json=body)


def labels(result: dict, kind: str) -> dict:
    return {k: v["label"] for k, v in result[kind].items()}


def test_picks_and_prs_get_their_github_status(monkeypatch):
    monkeypatch.setattr(github, "transport", httpx.MockTransport(fake))
    result = github.check(
        [(1, "acme/tool", 1), (2, "acme/tool", 2), (3, "acme/tool", 3), (4, "acme/tool", 4), (5, "acme/tool", 5), (6, "acme/tool", 99)],
        [(9, "acme/tool", 9, ME), (10, "acme/tool", 10, "u10"), (11, "acme/tool", 11, "u11")],
    )
    assert labels(result, "picks") == {1: "Available", 2: "Taken", 3: "Closed · fixed", 4: "Taken", 5: "Your PR", 6: "Not found"}
    assert result["picks"][4]["detail"] == "Open PR #7 by @bo."
    # x's latest review approves; 11 still has y's change request.
    assert labels(result, "prs") == {9: "Approved", 10: "Merged", 11: "Changes requested"}
    assert result["error"] is None


def test_the_rate_limit_is_the_error_and_a_server_error_is_one_item(monkeypatch):
    def limited(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/1"):
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "0"})
        return httpx.Response(500)

    monkeypatch.setattr(github, "transport", httpx.MockTransport(limited))
    result = github.check([(1, "acme/tool", 1), (2, "acme/tool", 2)], [])
    assert result["error"].startswith("GitHub's hourly limit is used up")
    assert labels(result, "picks") == {2: "Couldn't check"}


def test_the_endpoint_checks_open_picks_and_open_prs(api, monkeypatch):  # noqa: F811
    seed(api.engine)
    seen: list[str] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(404)

    monkeypatch.setattr(github, "transport", httpx.MockTransport(record))
    body = api.post("/api/oss/check").json()
    with Session(api.engine) as session:
        open_prs = session.exec(select(OssPr).where(OssPr.state == "open")).all()
        picks = session.exec(select(OssPick).where(OssPick.state == "picked")).all()
    assert len(body["picks"]) == len(picks) == 5
    assert len(body["prs"]) == len(open_prs)
    assert all(s["label"] == "Not found" for s in [*body["picks"].values(), *body["prs"].values()])
    assert len(seen) == len(picks) + len(open_prs)
