"""What the phone listener reads and sends: hive, deck, `claude agents` and lcs's GraphQL API.

Every subprocess runs with no shell, every request value as one argument, a 10-second timeout,
stderr to the log only, and an environment without any LCS_* variable (docs/phone-api.md,
"Which process runs the listener"). Every warning is a fixed sentence, never an exception's text.
"""

import json
import logging
import os
import re
import subprocess
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10.0
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
STORED = re.compile(r"^phone message #([0-9]+) stored for ")
REPORTER = re.compile(r"run ([0-9]+)")
KIND_ORDER = {"permission": 0, "cos": 1, "question": 2, "decision": 3}
LCS_LIMIT = 250
# The lcs part's whole budget in one build, items and sub-issues: the build's hive side takes up
# to 20 s (hive projects, then the owner rooms), so the overview stays within about 25 s.
LCS_SECONDS = 20.0

OWNER_ITEMS = """
query OwnerItems($decider: String!, $after: String) {
  designItems(first: 50, after: $after, filter: {deciderId: $decider, status: open}) {
    nodes {
      kind
      reference
      title
      createdAt
      issue { id identifier }
      botActor { name }
      ... on Proposal { decideBy neededBy { identifier } }
      ... on Question { decideBy neededBy { identifier } }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""
SUB_ISSUES = """
query SubIssues($parent: ID!, $after: String) {
  issues(first: 50, after: $after, filter: {parent: {id: {eq: $parent}}}) {
    nodes { identifier }
    pageInfo { hasNextPage endCursor }
  }
}
"""


class SourceError(Exception):
    """A source failed; its message is for the log only."""


def utc(text, seconds=True):
    """RFC 3339 UTC to the second, with Z; None for anything else. A time without a zone is UTC
    (hive room's `YYYY-MM-DD HH:MM`)."""
    try:
        moment = datetime.fromisoformat(text)
    except TypeError, ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ" if seconds else "%Y-%m-%dT%H:%M:00Z"
    )


def first_line(text, limit):
    return next((line.strip() for line in text.splitlines() if line.strip()), "")[
        :limit
    ]


def subprocess_environment(*also_removed):
    return {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("LCS_") and name not in also_removed
    }


def run(command, stdin=None, also_removed=()):
    """stdout of a command that exited 0, else SourceError."""
    try:
        completed = subprocess.run(
            command,
            input=stdin,
            stdin=None if stdin is not None else subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            env=subprocess_environment(*also_removed),
        )
    except subprocess.TimeoutExpired as error:
        raise SourceError(f"{command[:3]} timed out") from error
    except OSError as error:
        raise SourceError(f"{command[:3]} could not start: {error.strerror}") from error
    if completed.returncode != 0:
        logger.error(
            "%s exited %s: %s",
            command[:3],
            completed.returncode,
            completed.stderr.decode("utf-8", "replace")[:2000],
        )
        raise SourceError(f"{command[:3]} failed")
    return completed.stdout


def run_json(command, also_removed=()):
    try:
        return json.loads(run(command, also_removed=also_removed))
    except ValueError as error:
        raise SourceError(f"{command[:3]} printed no JSON") from error


def records(value, key=None):
    """The list of objects at value[key] (or value itself), else SourceError."""
    items = value.get(key) if key and isinstance(value, dict) else value
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise SourceError(f"not a list of objects: {key}")
    return items


@dataclass
class Lcs:
    """lcs's GraphQL API, with the owner's key, only over HTTPS. post is replaced by tests."""

    url: str | None
    key: str | None
    post: object = None
    viewer_id: str | None = None
    # time.monotonic() past which no call is made; each call gets only the time left.
    deadline: float | None = None

    @classmethod
    def from_settings(cls, settings_file=None):
        """The lcs CLI's settings; an LCS_* variable in the environment wins over the file."""
        settings_file = settings_file or Path.home() / ".config" / "lcs" / "lcs.env"
        values = {}
        try:
            text = settings_file.read_text()
        except OSError:
            text = ""
        for line in text.splitlines():
            name, equals, value = line.strip().removeprefix("export ").partition("=")
            if equals and name in ("LCS_URL", "LCS_API_KEY"):
                values[name] = value.strip().strip("'\"")
        for name in ("LCS_URL", "LCS_API_KEY"):
            if os.environ.get(name):
                values[name] = os.environ[name]
        return cls(values.get("LCS_URL"), values.get("LCS_API_KEY"))

    @property
    def usable(self):
        return bool(self.key) and bool(self.url) and self.url.startswith("https://")

    def query(self, query, variables):
        if not self.usable:
            raise SourceError("lcs is not configured over HTTPS")
        body = json.dumps({"query": query, "variables": variables}).encode()
        timeout = TIMEOUT_SECONDS
        if self.deadline is not None:
            timeout = min(timeout, self.deadline - time.monotonic())
            if timeout <= 0:
                raise SourceError("lcs ran out of the build's time")
        try:
            answer = (self.post or post_https)(
                self.url.rstrip("/") + "/graphql", self.key, body, timeout
            )
            result = json.loads(answer)
        except Exception as error:
            # Its text names the server: the log gets only its type.
            raise SourceError(f"lcs call failed: {type(error).__name__}") from None
        if (
            not isinstance(result, dict)
            or result.get("errors")
            or not isinstance(result.get("data"), dict)
        ):
            raise SourceError("lcs answered GraphQL errors or no data")
        return result["data"]

    def owner_id(self):
        if self.viewer_id is None:
            viewer = self.query("query { viewer { id } }", {}).get("viewer")
            if not isinstance(viewer, dict) or not isinstance(viewer.get("id"), str):
                raise SourceError("lcs gave no viewer id")
            self.viewer_id = viewer["id"]
        return self.viewer_id

    def owner_items(self):
        """Open proposals and questions the owner decides, at most LCS_LIMIT, and whether more exist."""
        owner = self.owner_id()
        items, after = [], None
        while True:
            page = self.query(OWNER_ITEMS, {"decider": owner, "after": after}).get(
                "designItems"
            )
            if not isinstance(page, dict):
                raise SourceError("lcs gave no designItems")
            items += records(page, "nodes")
            info = page.get("pageInfo") or {}
            if len(items) >= LCS_LIMIT:
                return items[:LCS_LIMIT], len(items) > LCS_LIMIT or info.get(
                    "hasNextPage"
                ) is True
            if info.get("hasNextPage") is not True or not isinstance(
                info.get("endCursor"), str
            ):
                return items, False
            after = info["endCursor"]

    def sub_issues(self, issue_id):
        """Every direct sub-issue's identifier, page after page; the build's lcs time bounds it."""
        identifiers, after = [], None
        while True:
            page = self.query(SUB_ISSUES, {"parent": issue_id, "after": after}).get(
                "issues"
            )
            nodes = records(page if isinstance(page, dict) else None, "nodes")
            identifiers += [node.get("identifier") for node in nodes]
            info = page.get("pageInfo") or {}
            if info.get("hasNextPage") is not True or not isinstance(
                info.get("endCursor"), str
            ):
                return identifiers
            after = info["endCursor"]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # urllib would resend the Authorization header to wherever a redirect points, even plain HTTP.
    def redirect_request(self, *_args):
        return None


def post_https(url, key, body, timeout=TIMEOUT_SECONDS):
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": key,
            "User-Agent": "sessions-viewer-phone",
        },
    )
    with urllib.request.build_opener(_NoRedirect).open(
        request, timeout=timeout
    ) as response:
        return response.read(8 * 1024 * 1024)


@dataclass
class Sources:
    hive: str = "hive"
    deck: str = "deck"
    claude: str = "claude"
    lcs: Lcs | None = None

    @classmethod
    def from_environment(cls, lcs):
        return cls(
            os.environ.get("VIEWER_HIVE", "hive"),
            os.environ.get("VIEWER_DECK", "deck"),
            os.environ.get("VIEWER_CLAUDE", "claude"),
            lcs,
        )

    # The three routes' own reads and the send.

    def projects(self):
        return self.listed_projects()[0]

    def listed_projects(self):
        """hive's projects in its order, and how many names were left out. A hive without --json
        fails here: no fallback to its table."""
        names = [
            item.get("project")
            for item in records(run_json([self.hive, "projects", "--json"]))
        ]
        # Each name becomes one argument of hive commands: never one that reads as an option.
        # One such name is left out, so that the other projects still work.
        kept = [
            name for name in names if isinstance(name, str) and PROJECT.fullmatch(name)
        ]
        if len(kept) < len(names):
            logger.warning(
                "hive projects listed %s project names that are not plain names: left out",
                len(names) - len(kept),
            )
        return kept, len(names) - len(kept)

    def messageable(self):
        listed = records(run_json([self.hive, "cop", "list", "--json"]))
        return {
            item["project"] for item in listed if isinstance(item.get("project"), str)
        }

    def thread(self, project, after=None):
        command = [self.hive, "cop", "thread", project, "--json"]
        if after is not None:
            command[4:4] = ["--after", str(after)]
        messages = records(run_json(command))
        if not all(isinstance(message.get("id"), int) for message in messages):
            raise SourceError("hive cop thread printed a message without an id")
        return messages

    def send(self, project, text):
        printed = run([self.hive, "cop", "send", project], stdin=text.encode())
        match = STORED.match(printed.decode("utf-8", "replace"))
        if match is None:
            raise SourceError("hive cop send printed an unexpected line")
        return int(match.group(1))

    # The overview.

    def overview(self):
        """GET /phone/v1/overview's plaintext; SourceError only when the project list fails."""
        warnings = []
        with ThreadPoolExecutor(max_workers=16) as pool:
            projects = pool.submit(self.listed_projects)
            messageable = pool.submit(self.messageable)
            now = pool.submit(run_json, [self.deck, "now", "--json"])
            day = pool.submit(
                run_json, [self.deck, "now", "--minutes", "1440", "--json"]
            )
            listed = pool.submit(run_json, [self.deck, "list", "--json"])
            month = pool.submit(
                run_json, [self.deck, "list", "--since", "30d", "--json"]
            )
            agents = pool.submit(
                run_json, [self.claude, "agents", "--json"], ("CLAUDE_CONFIG_DIR",)
            )
            if self.lcs is not None and self.lcs.usable:
                lcs = pool.submit(self.lcs_items, month)
            else:
                lcs = None
                warnings.append(LCS_NOT_HTTPS)
            names, left_out = projects.result()
            if left_out:
                warnings.append(PROJECT_LEFT_OUT)
            rooms = {name: pool.submit(self.report, name) for name in names}
            cos = set(self.result(messageable, warnings, MESSAGEABLE_FAILED) or ())
            threads = {
                name: pool.submit(self.thread, name) for name in names if name in cos
            }

            needs = self.permission_items(agents, day, listed, warnings)
            for name, thread in threads.items():
                needs += tells(
                    name,
                    self.result(
                        thread,
                        warnings,
                        f"{name}'s phone conversation could not be read: its CoS tells may be missing.",
                    )
                    or [],
                )
            if lcs is not None:
                items, more, unmatched = self.result(lcs, warnings, LCS_FAILED) or (
                    [],
                    False,
                    False,
                )
                needs += items
                if more:
                    warnings.append(LCS_MORE)
                if unmatched:
                    warnings.append(LCS_UNMATCHED)
            running = self.running(now, warnings)
            reports = {
                name: self.result(
                    room,
                    warnings,
                    f"{name}'s owner room could not be read: its report line is missing.",
                )
                for name, room in rooms.items()
            }
        needs.sort(
            key=lambda item: (
                KIND_ORDER.get(item["kind"], 9),
                item["since"] is None,
                item["since"] or "",
            )
        )
        entries = []
        for name in names:
            count = sum(item["project"] == name for item in needs)
            entry = {
                "project": name,
                "messageable": name in cos,
                "needs": count,
                "report": reports[name],
                "running": running.get(name, [])[:20],
            }
            entries.append(entry)
        entries.sort(key=lambda entry: (entry["needs"] == 0, newest_negated(entry)))
        return {
            "at": utc(datetime.now(UTC).isoformat()),
            "needs": needs,
            "projects": entries,
            "warnings": warnings,
        }

    @staticmethod
    def result(future, warnings, warning):
        try:
            return future.result()
        except SourceError as error:
            logger.warning("%s", error)
        except Exception:
            logger.exception("A source failed")
        warnings.append(warning)
        return None

    def report(self, name):
        """The newest owner-room message from a run, not hive's own lines, or None."""
        messages = records(
            run_json(
                [self.hive, "room", "owner", "--project", name, "--peek", "--json"]
            )
        )
        reports = [
            message
            for message in messages
            if isinstance(message.get("id"), int)
            and isinstance(message.get("text"), str)
            and REPORTER.fullmatch(str(message.get("from")))
            and not message["text"].startswith("hive: ")
        ]
        if not reports:
            return None
        newest = max(reports, key=lambda message: message["id"])
        return {
            "id": newest["id"],
            "run": int(REPORTER.fullmatch(newest["from"]).group(1)),
            "at": utc(newest.get("time")),
            "line": first_line(newest["text"], 300),
        }

    def running(self, now, warnings):
        answer = self.result(now, warnings, DECK_FAILED)
        if answer is None:
            return {}
        try:
            sessions = {s.get("session_id"): s for s in records(answer, "sessions")}
            mid_turn = records(answer, "mid_turn")
        except SourceError as error:
            logger.warning("%s", error)
            warnings.append(DECK_FAILED)
            return {}
        running = {}
        for entry in mid_turn:
            run_ref = entry.get("run") if isinstance(entry.get("run"), dict) else {}
            if not isinstance(run_ref.get("project"), str) or not isinstance(
                run_ref.get("id"), int
            ):
                continue
            session = sessions.get(entry.get("session_id")) or {}
            issue = (
                session.get("issue") if isinstance(session.get("issue"), str) else None
            )
            title = (
                session.get("title")
                if isinstance(session.get("title"), str) and session.get("title")
                else issue
            )
            running.setdefault(run_ref["project"], []).append(
                {
                    "run": run_ref["id"],
                    "role": run_ref.get("role")
                    if isinstance(run_ref.get("role"), str)
                    else None,
                    "issue": issue,
                    "title": title,
                    "since": utc(entry.get("since")),
                    "state": entry.get("call_state")
                    if isinstance(entry.get("call_state"), str)
                    else None,
                }
            )
        return running

    def permission_items(self, agents, day, listed, warnings):
        """One item per Claude Code session `claude agents` lists as waiting (open point 2)."""
        answer = self.result(agents, warnings, AGENTS_FAILED)
        if answer is None:
            return []
        if not isinstance(answer, list):
            logger.warning("claude agents printed no list")
            warnings.append(AGENTS_FAILED)
            return []
        sources = []
        for future, key, field in (
            (day, "sessions", "last_change"),
            (listed, "sessions", "last_activity"),
        ):
            try:
                found = {s.get("session_id"): s for s in records(future.result(), key)}
            except Exception as error:
                logger.warning(
                    "A session source for permission items failed: %s",
                    type(error).__name__,
                )
                found = {}
            sources.append((found, field))
        items = []
        for agent in answer:
            session_id = agent.get("sessionId") if isinstance(agent, dict) else None
            if not isinstance(session_id, str) or agent.get("status") != "waiting":
                continue
            session_id = session_id[:100]
            session, since = {}, None
            for found, field in sources:
                if session_id in found and utc(found[session_id].get(field)):
                    session, since = (
                        found[session_id],
                        utc(found[session_id][field], seconds=False),
                    )
                    break
            title = (
                session.get("title")
                if isinstance(session.get("title"), str) and session.get("title")
                else session_id[:8]
            )
            run_ref = session.get("run") if isinstance(session.get("run"), dict) else {}
            items.append(
                {
                    "id": f"session:{session_id}:{since or 'unknown'}"[:200],
                    "kind": "permission",
                    "project": run_ref.get("project")
                    if isinstance(run_ref.get("project"), str)
                    else None,
                    "title": first_line(f"{title} waits on a permission prompt", 300),
                    "detail": "Answer it at the Mac.",
                    "since": since,
                    "ref": f"session {session_id[:8]}",
                    "filed_by": None,
                }
            )
        return items

    def lcs_items(self, month):
        """Open lcs proposals and questions the owner decides, each matched to a hive project, and
        whether lcs has more than LCS_LIMIT, and whether some items were left unmatched for lack
        of time. Past LCS_SECONDS, reading the items fails (LCS_FAILED); matching them leaves
        the rest with project null (LCS_UNMATCHED)."""
        self.lcs.deadline = time.monotonic() + LCS_SECONDS
        nodes, more = self.lcs.owner_items()
        try:
            sessions = records(month.result(), "sessions")
        except Exception as error:
            logger.warning("deck list --since 30d failed: %s", type(error).__name__)
            sessions = []
        projects = {}
        for session in sessions:
            run_ref = session.get("run") if isinstance(session.get("run"), dict) else {}
            # deck lists the most recently active first, so the first run seen is the newest.
            if isinstance(session.get("issue"), str) and isinstance(
                run_ref.get("project"), str
            ):
                projects.setdefault(session["issue"], run_ref["project"])
        # Sub-issues per issue id, for this build: several items often share one issue.
        children, unmatched = {}, []
        items = []
        for node in nodes:
            kind = {"proposal": "decision", "question": "question"}.get(
                node.get("kind")
            )
            reference = node.get("reference")
            if kind is None or not isinstance(reference, str) or " " not in reference:
                continue
            owner, number = reference.rsplit(" ", 1)
            needed_by = (node.get("neededBy") or {}).get("identifier")
            parts = [f"Needed by {needed_by}"] if isinstance(needed_by, str) else []
            if isinstance(node.get("decideBy"), str):
                parts.append(f"Decide by {node['decideBy']}")
            bot = node.get("botActor") if isinstance(node.get("botActor"), dict) else {}
            items.append(
                {
                    "id": f"lcs:{owner}:{number}"[:200],
                    "kind": kind,
                    "project": self.lcs_project(
                        node.get("issue"), projects, children, unmatched
                    ),
                    "title": first_line(str(node.get("title") or ""), 300),
                    "detail": (". ".join(parts) + ".") if parts else "",
                    "since": utc(node.get("createdAt")),
                    "ref": reference[:300],
                    "filed_by": bot.get("name")
                    if isinstance(bot.get("name"), str)
                    else None,
                }
            )
        return items, more, bool(unmatched)

    def lcs_project(self, issue, projects, children, unmatched):
        """The project of the newest hive run on the issue, else on one of its direct sub-issues;
        None, noted in unmatched, when its sub-issues cannot be read in the time left."""
        if not isinstance(issue, dict) or not isinstance(issue.get("identifier"), str):
            return None
        if issue["identifier"] in projects:
            return projects[issue["identifier"]]
        if not isinstance(issue.get("id"), str):
            return None
        if issue["id"] not in children:
            try:
                children[issue["id"]] = set(self.lcs.sub_issues(issue["id"]))
            except SourceError as failure:
                logger.warning("%s", failure)
                unmatched.append(issue["id"])
                return None
        # projects keeps deck's newest-first order, so the first child found is the newest run.
        return next(
            (
                project
                for found, project in projects.items()
                if found in children[issue["id"]]
            ),
            None,
        )


def tells(project, messages):
    """The CoS tells of a thread still on the owner's list: each until a later row settles it
    (`hive cop settle`, SHE-1142). A settle row is never a tell itself."""
    settled = {m["settles"] for m in messages if m.get("settles") is not None}
    return [
        {
            "id": f"cos:{project}:{m['id']}",
            "kind": "cos",
            "project": project,
            "title": first_line(m["text"], 300),
            "detail": m["text"][:1000],
            "since": utc(m.get("at")),
            "ref": f"{project} CoS #{m['id']}",
            "filed_by": None,
        }
        for m in messages
        if m.get("from") == "cos"
        and m.get("answers") is None
        and m.get("settles") is None
        and isinstance(m.get("text"), str)
        and m["id"] not in settled
    ]


def newest_negated(entry):
    """Sorts the newest of report.at and running[].since first, and a project with neither last."""
    times = [entry["report"]["at"]] if entry["report"] and entry["report"]["at"] else []
    times += [
        run_entry["since"] for run_entry in entry["running"] if run_entry["since"]
    ]
    if not times:
        return (1, 0)
    return (0, -datetime.fromisoformat(max(times)).timestamp())


MESSAGEABLE_FAILED = "The list of projects with a CoS did not answer: no project can be messaged, and CoS tells are missing."
LCS_NOT_HTTPS = (
    "lcs is not configured with an HTTPS address: lcs items are missing from this list."
)
LCS_FAILED = "lcs did not answer: lcs items are missing from this list."
PROJECT_LEFT_OUT = "A project name hive listed is not a plain name: it is left out."
LCS_UNMATCHED = (
    "lcs did not answer in time for every item: some lcs items show under no project."
)
LCS_MORE = "lcs has more than 250 open items for you: only the first 250 are listed."
DECK_FAILED = "deck did not answer: what is running now is missing."
AGENTS_FAILED = "Claude Code's session check did not answer: sessions waiting on a permission prompt may be missing."
