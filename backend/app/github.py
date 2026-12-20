"""
GitHub status for the Open source page: is a pick's issue still free to take,
and where does each waiting PR stand. Called with httpx against GitHub's public
REST API, no token; tests swap `transport` for an httpx.MockTransport.

Nothing here is saved: the skills (through cli.py) and the page own pick and
PR state (docs/adr/0008-switched-skills-end-their-import.md), so the page shows
the result and Shehzar decides (Drop stays a click).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import httpx

API = "https://api.github.com"
# None is the real network; tests put an httpx.MockTransport here.
transport: httpx.BaseTransport | None = None


class RateLimited(Exception):
    """GitHub's 60 calls an hour without a token are used up."""


def _client() -> httpx.Client:
    # ponytail: IPv4 only, as gmail.py, for the same broken-IPv6 networks.
    return httpx.Client(
        transport=transport or httpx.HTTPTransport(local_address="0.0.0.0"),
        base_url=API, timeout=15,
        headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
    )


def _get(client: httpx.Client, path: str) -> dict | list | None:
    """The JSON at path; None when GitHub says it isn't there (404, 410)."""
    response = client.get(path)
    if response.status_code in (403, 429) and response.headers.get("x-ratelimit-remaining") == "0":
        reset = response.headers.get("x-ratelimit-reset")
        at = datetime.fromtimestamp(int(reset)).strftime("%H:%M") if reset else "an hour"
        raise RateLimited(f"GitHub's hourly limit is used up. Try again after {at}.")
    if response.status_code in (404, 410):
        return None
    response.raise_for_status()
    return response.json()


def _status(label: str, tone: str, detail: str = "") -> dict:
    """tone: ok (go ahead or done well), warn (someone else, or changes asked), muted."""
    return {"label": label, "tone": tone, "detail": detail}


def issue_status(client: httpx.Client, repo: str, number: int, mine: set[str]) -> dict:
    """Available, Taken (assigned, or an open PR links it), or Closed. mine: the
    bare URLs of Shehzar's own PRs, so his PR on the issue reads as his."""
    issue = _get(client, f"/repos/{repo}/issues/{number}")
    if issue is None:
        return _status("Not found", "muted", "GitHub has no such issue, or it was deleted.")
    if issue["state"] == "closed":
        reason = issue.get("state_reason")
        return _status("Closed · fixed" if reason == "completed" else "Closed · not planned" if reason == "not_planned" else "Closed", "muted")
    if issue.get("assignees"):
        return _status("Taken", "warn", "Assigned to " + ", ".join("@" + a["login"] for a in issue["assignees"]) + ".")
    # ponytail: the first 100 timeline events; an issue busier than that is rarely a good pick.
    for event in _get(client, f"/repos/{repo}/issues/{number}/timeline?per_page=100") or []:
        source = (event.get("source") or {}).get("issue") or {}
        if event.get("event") == "cross-referenced" and "pull_request" in source and source.get("state") == "open":
            url = source.get("html_url", "")
            if url in mine:
                return _status("Your PR", "ok", f"Your PR #{source.get('number')} is open on it.")
            who = (source.get("user") or {}).get("login", "someone")
            return _status("Taken", "warn", f"Open PR #{source.get('number')} by @{who}.")
    return _status("Available", "ok", "Open, nobody assigned, no open PR linked.")


def pr_status(client: httpx.Client, repo: str, number: int) -> dict:
    """Merged, Closed, Draft, or open: Changes requested, Approved, Awaiting review
    (each reviewer's latest approve or change request counts)."""
    pr = _get(client, f"/repos/{repo}/pulls/{number}")
    if pr is None:
        return _status("Not found", "muted", "GitHub has no such pull request.")
    if pr.get("merged"):
        return _status("Merged", "ok")
    if pr["state"] == "closed":
        return _status("Closed", "muted", "Closed without merging.")
    if pr.get("draft"):
        return _status("Draft", "muted")
    latest: dict[str, str] = {}
    for review in _get(client, f"/repos/{repo}/pulls/{number}/reviews?per_page=100") or []:
        if review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[(review.get("user") or {}).get("login", "")] = review["state"]
    if "CHANGES_REQUESTED" in latest.values():
        return _status("Changes requested", "warn")
    if "APPROVED" in latest.values():
        return _status("Approved", "ok", "Approved, not merged yet.")
    return _status("Awaiting review", "muted")


def check(picks: list[tuple[int, str, int]], prs: list[tuple[int, str, int, str]]) -> dict:
    """{picks: {id: status}, prs: {id: status}, error}. picks are (id, repo,
    number); prs (id, repo, number, url). A failed item gets a "Couldn't check"
    status; the rate limit stops the rest and is the error."""
    mine = {url for *_, url in prs}
    out: dict = {"picks": {}, "prs": {}, "error": None}
    jobs = [("picks", i, lambda c, r=r, n=n: issue_status(c, r, n, mine)) for i, r, n in picks]
    jobs += [("prs", i, lambda c, r=r, n=n: pr_status(c, r, n)) for i, r, n, _ in prs]

    with _client() as client:
        def run(job):
            kind, item_id, call = job
            try:
                return kind, item_id, call(client)
            except RateLimited:
                raise
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
                return kind, item_id, _status("Couldn't check", "muted", str(error) or type(error).__name__)

        # ponytail: 8 at a time; a page has tens of items, well under the hourly limit's reach.
        with ThreadPoolExecutor(8) as pool:
            futures = [pool.submit(run, job) for job in jobs]
            for future in futures:
                try:
                    kind, item_id, status = future.result()
                    out[kind][item_id] = status
                except RateLimited as error:
                    out["error"] = str(error)
    return out
