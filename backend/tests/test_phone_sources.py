"""The phone listener's reads, with fake hive, deck and claude programs and a fake lcs server."""

import json
import stat
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from session_viewer_backend.phone import sources as phone_sources
from session_viewer_backend.phone.sources import (
    Lcs,
    SourceError,
    Sources,
    post_https,
)

# hive projects --json: a list of objects in hive's order, each with a "project" key.
PROJECTS = [
    {"project": "lantern", "runs": 12, "open": 1},
    {"project": "deck", "runs": 120, "open": 3},
    {"project": "meadow", "runs": 2, "open": 0},
]


def message(id, sender, text, answers=None, settles=None, at="2026-11-26T12:05:00Z"):
    return {
        "id": id,
        "at": at,
        "from": sender,
        "answers": answers,
        "settles": settles,
        "text": text,
    }


ANSWERS = {
    "projects --json": PROJECTS,
    "cos list --json": [{"project": "lantern"}, {"project": "deck"}],
    "cos thread lantern --json": [
        message(6900, "owner", "Is 2.4 ready?", at="2026-11-26T11:00:00Z"),
        message(6905, "cos", "Almost.", answers=6900, at="2026-11-26T11:30:00Z"),
        message(
            6911,
            "cos",
            "\nRelease 2.4 is ready. Only you can push it.\nTests are green.",
            at="2026-11-26T12:05:00Z",
        ),
    ],
    "cos thread deck --json": [
        message(10, "cos", "An old tell.", at="2026-11-26T09:00:00Z"),
        message(11, "owner", "Seen.", at="2026-11-26T09:10:00Z"),
        message(12, "cos", "A new tell.", at="2026-11-26T10:00:00Z"),
        message(13, "cos", "Done at the Mac.", settles=12, at="2026-11-26T10:30:00Z"),
    ],
    "room owner --project lantern --peek --json": [
        {
            "id": 6903,
            "project": "lantern",
            "time": "2026-11-26 11:50",
            "from": "owner",
            "to": None,
            "text": "Hello",
        },
        {
            "id": 6904,
            "project": "lantern",
            "time": "2026-11-26 11:58",
            "from": "run 1261",
            "to": None,
            "text": "\nRelease 2.4 is ready: tests green.\nDetails follow.",
        },
        {
            "id": 6906,
            "project": "lantern",
            "time": "2026-11-26 12:10",
            "from": "run 1262",
            "to": None,
            "text": "hive: run 1262 ended its turn",
        },
        {
            "id": 6902,
            "project": "lantern",
            "time": "2026-11-26 11:40",
            "from": "run 1260",
            "to": None,
            "text": "Older report. Approve the release now?",
        },
    ],
    "room owner --project deck --peek --json": [],
    "cos send deck": "phone message #15 stored for deck's CoS\n",
    "room owner --project meadow --peek --json": [],
    "now --json": {
        "minutes": 15,
        "at": "2026-11-26T17:20:00.000Z",
        "sessions": [
            {
                "session_id": "s1",
                "title": "Release 2.4 smoke tests",
                "issue": "SHE-2050",
                "last_change": "2026-11-26T17:19:00.000Z",
            }
        ],
        "mid_turn": [
            {
                "run": {
                    "id": 1263,
                    "kind": "worker",
                    "role": "tester",
                    "project": "lantern",
                },
                "session_id": "s1",
                "since": "2026-11-26T17:02:41.512Z",
                "transcript_found": True,
                "call_state": "in_flight",
            },
            {
                "run": {
                    "id": 1270,
                    "kind": "worker",
                    "role": "developer",
                    "project": "deck",
                },
                "session_id": None,
                "since": "2026-11-26T16:00:00.000Z",
                "transcript_found": False,
                "call_state": None,
            },
        ],
    },
    "now --minutes 1440 --json": {
        "minutes": 1440,
        "at": "2026-11-26T17:20:00.000Z",
        "sessions": [
            {
                "session_id": "w1",
                "title": "Billing cleanup",
                "issue": None,
                "last_change": "2026-11-26T17:12:34.900Z",
            }
        ],
        "mid_turn": [],
    },
    "list --json": {
        "sessions": [
            {
                "session_id": "w2",
                "title": "",
                "issue": None,
                "last_activity": "2026-11-20T08:00Z",
                "run": {"kind": "manager", "role": "manager", "project": "deck"},
            }
        ]
    },
    "list --since 30d --json": {
        "sessions": [
            {
                "session_id": "a",
                "issue": "SHE-2050",
                "run": {"kind": "manager", "role": "manager", "project": "lantern"},
            },
            {
                "session_id": "b",
                "issue": "SHE-2041",
                "run": {"kind": "manager", "role": "manager", "project": "harbor"},
            },
            {
                "session_id": "c",
                "issue": "SHE-2041",
                "run": {"kind": "manager", "role": "manager", "project": "deck"},
            },
            {"session_id": "d", "issue": "SHE-9999", "title": "no run"},
        ]
    },
    "agents --json": [
        {"sessionId": "w1", "status": "waiting"},
        {"sessionId": "w2", "status": "waiting"},
        {"sessionId": "w3-0000-unknown", "status": "waiting"},
        {"sessionId": "b1", "status": "busy"},
    ],
}

NODES = [
    {
        "kind": "question",
        "reference": "SHE-2041 Q2",
        "title": "Keep the old PDF library, or switch?\nMore.",
        "createdAt": "2026-11-26T09:41:12.345Z",
        "issue": {"id": "i-2041", "identifier": "SHE-2041"},
        "botActor": {"name": "Claude"},
        "decideBy": None,
        "neededBy": {"identifier": "SHE-2044"},
    },
    {
        "kind": "proposal",
        "reference": "ZZ P7",
        "title": "One retry policy for every exporter",
        "createdAt": "2026-11-25T16:02:47Z",
        "issue": None,
        "botActor": None,
        "decideBy": None,
        "neededBy": None,
    },
    {
        "kind": "proposal",
        "reference": "SHE-3000 P1",
        "title": "Split the build",
        "createdAt": "2026-11-24T10:00:00Z",
        "issue": {"id": "i-3000", "identifier": "SHE-3000"},
        "botActor": None,
        "decideBy": "2026-12-01",
        "neededBy": {"identifier": "SHE-3001"},
    },
]


class FakeLcs:
    def __init__(self, nodes=NODES, pages=1, fail=None, slow=None, delay=0.0):
        self.calls, self.nodes, self.pages, self.fail = [], nodes, pages, fail
        # Calls whose query holds `slow` take `delay` seconds, as a slow lcs would.
        self.slow, self.delay, self.timeouts = slow, delay, []

    def __call__(self, url, key, body, timeout):
        request = json.loads(body)
        self.calls.append((url, key, request))
        self.timeouts.append(timeout)
        if self.fail:
            raise self.fail
        if self.slow and self.slow in request["query"]:
            time.sleep(min(self.delay, timeout))
            if self.delay > timeout:
                raise TimeoutError("timed out")
        if "viewer" in request["query"]:
            return json.dumps({"data": {"viewer": {"id": "user-1"}}}).encode()
        if "SubIssues" in request["query"]:
            # i-3000's sub-issues come in two pages; the hive run is on the second.
            pages = {
                "i-3000": [[{"identifier": "SHE-2999"}], [{"identifier": "SHE-2050"}]]
            }
            pages = pages.get(request["variables"]["parent"], [[]])
            page = int(request["variables"]["after"] or 0)
            more = page + 1 < len(pages)
            connection = {
                "nodes": pages[page],
                "pageInfo": {
                    "hasNextPage": more,
                    "endCursor": str(page + 1) if more else None,
                },
            }
            return json.dumps({"data": {"issues": connection}}).encode()
        page = int(request["variables"]["after"] or 0)
        more = page + 1 < self.pages
        connection = {
            "nodes": self.nodes,
            "pageInfo": {
                "hasNextPage": more,
                "endCursor": str(page + 1) if more else None,
            },
        }
        return json.dumps({"data": {"designItems": connection}}).encode()


def fake_program(tmp_path, name, answers, log):
    """A program that prints answers[' '.join(argv)] and logs its argv, stdin and environment."""
    (tmp_path / f"{name}.json").write_text(
        json.dumps(
            {k: v if isinstance(v, str) else json.dumps(v) for k, v in answers.items()}
        )
    )
    program = tmp_path / name
    program.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        f"answers = json.load(open({str(tmp_path / f'{name}.json')!r}))\n"
        f"with open({str(log)!r}, 'a') as log:\n"
        f"    log.write(json.dumps({{'program': {name!r}, 'argv': sys.argv[1:], 'stdin': sys.stdin.read(), 'env': sorted(os.environ)}}) + '\\n')\n"
        "key = ' '.join(sys.argv[1:])\n"
        "if key not in answers:\n"
        "    print('no answer for ' + key, file=sys.stderr)\n"
        "    sys.exit(3)\n"
        "sys.stdout.write(answers[key])\n"
    )
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    return str(program)


def make_sources(tmp_path, answers=ANSWERS, lcs=None, drop=()):
    answers = {k: v for k, v in answers.items() if k not in drop}
    log = tmp_path / "calls.jsonl"
    split = {"hive": {}, "deck": {}, "claude": {}}
    for key, value in answers.items():
        program = (
            "claude"
            if key.startswith("agents")
            else "deck"
            if key.startswith(("now", "list"))
            else "hive"
        )
        split[program][key] = value
    lcs = (
        Lcs("https://lcs.example.com/api", "lcs-test-key", FakeLcs())
        if lcs is None
        else lcs
    )
    sources = Sources(
        *(
            fake_program(tmp_path, name, split[name], log)
            for name in ("hive", "deck", "claude")
        ),
        lcs,
    )
    return sources, log


def calls(log):
    return (
        [json.loads(line) for line in log.read_text().splitlines()]
        if log.exists()
        else []
    )


EXPECTED_NEEDS = [
    {
        "id": "session:w2:2026-11-20T08:00:00Z",
        "kind": "permission",
        "project": "deck",
        "title": "w2 waits on a permission prompt",
        "detail": "Answer it at the Mac.",
        "since": "2026-11-20T08:00:00Z",
        "ref": "session w2",
        "filed_by": None,
    },
    {
        "id": "session:w1:2026-11-26T17:12:00Z",
        "kind": "permission",
        "project": None,
        "title": "Billing cleanup waits on a permission prompt",
        "detail": "Answer it at the Mac.",
        "since": "2026-11-26T17:12:00Z",
        "ref": "session w1",
        "filed_by": None,
    },
    {
        "id": "session:w3-0000-unknown:unknown",
        "kind": "permission",
        "project": None,
        "title": "w3-0000- waits on a permission prompt",
        "detail": "Answer it at the Mac.",
        "since": None,
        "ref": "session w3-0000-",
        "filed_by": None,
    },
    {
        "id": "cos:deck:10",
        "kind": "cos",
        "project": "deck",
        "title": "An old tell.",
        "detail": "An old tell.",
        "since": "2026-11-26T09:00:00Z",
        "ref": "deck CoS #10",
        "filed_by": None,
    },
    {
        "id": "cos:lantern:6911",
        "kind": "cos",
        "project": "lantern",
        "title": "Release 2.4 is ready. Only you can push it.",
        "detail": "\nRelease 2.4 is ready. Only you can push it.\nTests are green.",
        "since": "2026-11-26T12:05:00Z",
        "ref": "lantern CoS #6911",
        "filed_by": None,
    },
    {
        "id": "lcs:SHE-2041:Q2",
        "kind": "question",
        "project": "harbor",
        "title": "Keep the old PDF library, or switch?",
        "detail": "Needed by SHE-2044.",
        "since": "2026-11-26T09:41:12Z",
        "ref": "SHE-2041 Q2",
        "filed_by": "Claude",
    },
    {
        "id": "lcs:SHE-3000:P1",
        "kind": "decision",
        "project": "lantern",
        "title": "Split the build",
        "detail": "Needed by SHE-3001. Decide by 2026-12-01.",
        "since": "2026-11-24T10:00:00Z",
        "ref": "SHE-3000 P1",
        "filed_by": None,
    },
    {
        "id": "lcs:ZZ:P7",
        "kind": "decision",
        "project": None,
        "title": "One retry policy for every exporter",
        "detail": "",
        "since": "2026-11-25T16:02:47Z",
        "ref": "ZZ P7",
        "filed_by": None,
    },
]


def test_the_overview_from_every_source(tmp_path):
    sources, _ = make_sources(tmp_path)
    overview = sources.overview()
    assert overview["needs"] == EXPECTED_NEEDS
    assert overview["warnings"] == []
    assert overview["projects"] == [
        {
            "project": "lantern",
            "messageable": True,
            "needs": 2,
            "report": {
                "id": 6904,
                "run": 1261,
                "at": "2026-11-26T11:58:00Z",
                "line": "Release 2.4 is ready: tests green.",
            },
            "running": [
                {
                    "run": 1263,
                    "role": "tester",
                    "issue": "SHE-2050",
                    "title": "Release 2.4 smoke tests",
                    "since": "2026-11-26T17:02:41Z",
                    "state": "in_flight",
                }
            ],
        },
        {
            "project": "deck",
            "messageable": True,
            "needs": 2,
            "report": None,
            "running": [
                {
                    "run": 1270,
                    "role": "developer",
                    "issue": None,
                    "title": None,
                    "since": "2026-11-26T16:00:00Z",
                    "state": None,
                }
            ],
        },
        {
            "project": "meadow",
            "messageable": False,
            "needs": 0,
            "report": None,
            "running": [],
        },
    ]
    assert overview["at"].endswith("Z") and len(overview["at"]) == 20


def test_tells_stay_until_settled_and_replies_settles_and_owner_rooms_never_count(
    tmp_path,
):
    sources, _ = make_sources(tmp_path)
    cos = [item for item in sources.overview()["needs"] if item["kind"] == "cos"]
    # deck: tell 10 stays though the owner wrote 11; tell 12 is settled by 13, a settle row,
    # never an item itself. lantern: 6905 is a reply, never an item; 6911 is a tell.
    assert [item["id"] for item in cos] == ["cos:deck:10", "cos:lantern:6911"]
    answers = dict(ANSWERS)
    answers["cos thread lantern --json"] = ANSWERS["cos thread lantern --json"] + [
        message(6920, "owner", "Go."),
        message(6921, "cos", "Pushed.", answers=6920),
    ]
    sources, _ = make_sources(tmp_path, answers)
    overview = sources.overview()
    assert [item["id"] for item in overview["needs"] if item["kind"] == "cos"] == [
        "cos:deck:10",
        "cos:lantern:6911",
    ]
    answers["cos thread lantern --json"] = answers["cos thread lantern --json"] + [
        message(6922, "cos", "Done at the Mac.", settles=6911)
    ]
    sources, _ = make_sources(tmp_path, answers)
    overview = sources.overview()
    assert [item["id"] for item in overview["needs"] if item["kind"] == "cos"] == [
        "cos:deck:10"
    ]
    # An owner-room post that asks the owner something is news, never an item.
    assert not any(
        "Approve" in item["title"] + item["detail"] for item in overview["needs"]
    )


@pytest.mark.parametrize(
    "failing, warning",
    [
        ("cos list --json", phone_sources.MESSAGEABLE_FAILED),
        (
            "cos thread deck --json",
            "deck's phone conversation could not be read: its CoS tells may be missing.",
        ),
        (
            "room owner --project lantern --peek --json",
            "lantern's owner room could not be read: its report line is missing.",
        ),
        ("now --json", phone_sources.DECK_FAILED),
        ("agents --json", phone_sources.AGENTS_FAILED),
    ],
)
def test_each_source_failing_alone_is_a_warning(tmp_path, failing, warning):
    sources, _ = make_sources(tmp_path, drop={failing})
    overview = sources.overview()
    assert overview["warnings"] == [warning]
    assert [p["project"] for p in overview["projects"]] == ["lantern", "deck", "meadow"]


def test_permission_items_fall_back_when_deck_fails(tmp_path):
    sources, _ = make_sources(
        tmp_path, drop={"now --minutes 1440 --json", "list --json"}
    )
    overview = sources.overview()
    permission = [item for item in overview["needs"] if item["kind"] == "permission"]
    assert [item["id"] for item in permission] == [
        "session:w1:unknown",
        "session:w2:unknown",
        "session:w3-0000-unknown:unknown",
    ]
    assert overview["warnings"] == []


def test_lcs_failing_is_a_fixed_warning_without_the_exception_text(tmp_path, caplog):
    secret = "https://lcs-secret-host.example.com/api/graphql refused lcs-test-key"
    fake = FakeLcs(fail=urllib.error.URLError(secret))
    sources, _ = make_sources(
        tmp_path,
        lcs=Lcs("https://lcs-secret-host.example.com/api", "lcs-test-key", fake),
    )
    overview = sources.overview()
    assert overview["warnings"] == [phone_sources.LCS_FAILED]
    assert not any(
        item["kind"] in ("decision", "question") for item in overview["needs"]
    )
    assert "lcs-secret-host" not in caplog.text and "lcs-test-key" not in caplog.text


def test_graphql_errors_are_a_warning(tmp_path):
    lcs = Lcs(
        "https://lcs.example.com/api",
        "k",
        lambda *_: b'{"errors": [{"message": "no"}], "data": null}',
    )
    sources, _ = make_sources(tmp_path, lcs=lcs)
    assert sources.overview()["warnings"] == [phone_sources.LCS_FAILED]


@pytest.mark.parametrize(
    "url", ["http://lcs.example.com/api", "lcs.example.com/api", None]
)
def test_lcs_is_never_called_without_https(tmp_path, url):
    fake = FakeLcs()
    sources, _ = make_sources(tmp_path, lcs=Lcs(url, "lcs-test-key", fake))
    overview = sources.overview()
    assert fake.calls == []
    assert overview["warnings"] == [phone_sources.LCS_NOT_HTTPS]


def test_the_lcs_call_its_address_key_paging_and_limit(tmp_path):
    fake = FakeLcs(nodes=NODES * 20, pages=9)
    lcs = Lcs("https://lcs.example.com/api", "lcs-test-key", fake)
    sources, _ = make_sources(tmp_path, lcs=lcs)
    overview = sources.overview()
    assert overview["warnings"] == [phone_sources.LCS_MORE]
    assert (
        sum(item["kind"] in ("decision", "question") for item in overview["needs"])
        == 250
    )
    assert {url for url, _, _ in fake.calls} == {"https://lcs.example.com/api/graphql"}
    assert {key for _, key, _ in fake.calls} == {"lcs-test-key"}
    pages = [
        request["variables"]
        for _, _, request in fake.calls
        if "OwnerItems" in request["query"]
    ]
    assert pages == [
        {"decider": "user-1", "after": None},
        {"decider": "user-1", "after": "1"},
        {"decider": "user-1", "after": "2"},
        {"decider": "user-1", "after": "3"},
        {"decider": "user-1", "after": "4"},
    ]
    # The viewer's id is asked once, then kept.
    sources.overview()
    assert sum("viewer" in request["query"] for _, _, request in fake.calls) == 1


def test_lcs_settings_come_from_the_cli_file_with_the_environment_winning(
    tmp_path, monkeypatch
):
    settings = tmp_path / "lcs.env"
    settings.write_text(
        "# lcs\nexport LCS_URL=https://file.example.com/api\nLCS_API_KEY='file-key'\nOTHER=x\n"
    )
    monkeypatch.delenv("LCS_URL", raising=False)
    monkeypatch.delenv("LCS_API_KEY", raising=False)
    assert (Lcs.from_settings(settings).url, Lcs.from_settings(settings).key) == (
        "https://file.example.com/api",
        "file-key",
    )
    monkeypatch.setenv("LCS_URL", "https://env.example.com/api")
    assert (Lcs.from_settings(settings).url, Lcs.from_settings(settings).key) == (
        "https://env.example.com/api",
        "file-key",
    )
    monkeypatch.delenv("LCS_URL")
    assert Lcs.from_settings(tmp_path / "missing").usable is False


def test_subprocesses_get_no_lcs_variable_and_claude_no_config_dir(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("LCS_API_KEY", "lcs-test-key")
    monkeypatch.setenv("LCS_URL", "https://lcs.example.com/api")
    monkeypatch.setenv("LCS_AGENT_NAME", "x")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    sources, log = make_sources(tmp_path)
    sources.overview()
    sources.send("deck", "hi")
    seen = calls(log)
    assert {call["program"] for call in seen} == {"hive", "deck", "claude"}
    for call in seen:
        assert not [name for name in call["env"] if name.startswith("LCS_")]
        assert ("CLAUDE_CONFIG_DIR" in call["env"]) == (call["program"] != "claude")
        assert not any("lcs-test-key" in argument for argument in call["argv"])


def test_send_passes_the_text_on_stdin_and_reads_the_id(tmp_path):
    answers = {**ANSWERS, "cos send deck": "phone message #15 stored for deck's CoS\n"}
    sources, log = make_sources(tmp_path, answers)
    assert sources.send("deck", "Pause; rm -rf / --all") == 15
    sent = calls(log)[-1]
    assert sent["argv"] == ["cos", "send", "deck"]
    assert sent["stdin"] == "Pause; rm -rf / --all"


@pytest.mark.parametrize(
    "printed",
    [
        "stored #15\n",
        "",
        "phone message #x stored for deck's CoS\n",
        "note: phone message #15 stored for deck's CoS\n",
    ],
)
def test_send_refuses_an_unexpected_line(tmp_path, printed):
    sources, _ = make_sources(tmp_path, {**ANSWERS, "cos send deck": printed})
    with pytest.raises(SourceError):
        sources.send("deck", "hi")


def test_thread_passes_after_as_one_argument(tmp_path):
    answers = {
        **ANSWERS,
        "cos thread deck --after 11 --json": ANSWERS["cos thread deck --json"][2:],
    }
    sources, log = make_sources(tmp_path, answers)
    assert [m["id"] for m in sources.thread("deck", 11)] == [12, 13]
    assert calls(log)[-1]["argv"] == [
        "cos",
        "thread",
        "deck",
        "--after",
        "11",
        "--json",
    ]


def test_hive_projects_failing_fails_the_overview(tmp_path):
    sources, _ = make_sources(tmp_path, drop={"projects --json"})
    with pytest.raises(SourceError):
        sources.overview()


@pytest.mark.parametrize(
    "printed",
    [
        " project | runs\n---------+-----\n deck    |    1\n",
        '{"projects": []}',
        '[["deck"]]',
    ],
)
def test_hive_projects_without_its_json_shape_fails_without_reading_text(
    tmp_path, printed
):
    """A hive without --json, or another shape, is a source failure: no fallback to the table."""
    sources, _ = make_sources(tmp_path, {**ANSWERS, "projects --json": printed})
    with pytest.raises(SourceError):
        sources.projects()


def test_a_project_name_that_is_not_plain_is_left_out_and_the_others_still_work(
    tmp_path, caplog
):
    odd = [{"project": "-x"}, {"project": "deck; rm"}, {"project": 1}, {"name": "deck"}]
    answers = {**ANSWERS, "projects --json": PROJECTS[:1] + odd + PROJECTS[1:]}
    sources, log = make_sources(tmp_path, answers)
    assert sources.projects() == ["lantern", "deck", "meadow"]
    assert caplog.text.count("4 project names that are not plain names") == 1
    overview = sources.overview()
    assert [p["project"] for p in overview["projects"]] == ["lantern", "deck", "meadow"]
    assert overview["warnings"] == [phone_sources.PROJECT_LEFT_OUT]
    assert not any(
        "-x" in call["argv"] or "deck; rm" in call["argv"] for call in calls(log)
    )


def test_hive_projects_in_its_order(tmp_path):
    sources, log = make_sources(tmp_path)
    assert sources.projects() == ["lantern", "deck", "meadow"]
    assert calls(log)[-1]["argv"] == ["projects", "--json"]


def test_a_command_that_never_answers_times_out(tmp_path, monkeypatch):
    monkeypatch.setattr(phone_sources, "TIMEOUT_SECONDS", 0.2)
    slow = tmp_path / "slow"
    slow.write_text("#!/bin/sh\nsleep 5\n")
    slow.chmod(0o755)
    with pytest.raises(SourceError, match="timed out"):
        Sources(hive=str(slow)).projects()


def test_post_https_never_follows_a_redirect():
    """urllib would otherwise resend the Authorization header wherever the redirect points."""
    received = []

    class Target(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass

    target = ThreadingHTTPServer(("127.0.0.1", 0), Target)

    class Redirect(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(307)
            self.send_header(
                "Location", f"http://127.0.0.1:{target.server_address[1]}/"
            )
            self.end_headers()

        def log_message(self, *_):
            pass

    redirect = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
    for server in (target, redirect):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(urllib.error.HTTPError):
            post_https(
                f"http://127.0.0.1:{redirect.server_address[1]}/graphql",
                "lcs-test-key",
                b"{}",
            )
    finally:
        for server in (target, redirect):
            server.shutdown()
            server.server_close()
    assert received == []


def lcs_node(number, issue_id):
    return {
        "kind": "question",
        "reference": f"SHE-{number} Q1",
        "title": f"Question {number}",
        "createdAt": "2026-11-26T09:41:12Z",
        "issue": {"id": issue_id, "identifier": f"SHE-{number}"},
        "botActor": None,
        "decideBy": None,
        "neededBy": None,
    }


def test_sub_issues_are_read_once_per_issue_in_a_build(tmp_path):
    nodes = [lcs_node(3000 + n, "i-3000") for n in range(3)]
    fake = FakeLcs(nodes=nodes)
    sources, _ = make_sources(
        tmp_path, lcs=Lcs("https://lcs.example.com/api", "k", fake)
    )
    overview = sources.overview()
    assert [i["project"] for i in overview["needs"] if i["kind"] == "question"] == [
        "lantern"
    ] * 3
    # One issue, read once, in its two pages.
    assert sum("SubIssues" in request["query"] for _, _, request in fake.calls) == 2


def test_past_the_lcs_budget_the_remaining_items_have_no_project(tmp_path, monkeypatch):
    monkeypatch.setattr(phone_sources, "LCS_SECONDS", 1.5)
    nodes = [lcs_node(4000 + n, f"i-{n}") for n in range(10)]
    fake = FakeLcs(nodes=nodes, slow="SubIssues", delay=0.4)
    sources, _ = make_sources(
        tmp_path, lcs=Lcs("https://lcs.example.com/api", "k", fake)
    )
    started = time.monotonic()
    overview = sources.overview()
    lcs_items = [i for i in overview["needs"] if i["kind"] == "question"]
    assert len(lcs_items) == 10
    assert all(i["project"] is None for i in lcs_items)
    assert phone_sources.LCS_UNMATCHED in overview["warnings"]
    lookups = sum("SubIssues" in request["query"] for _, _, request in fake.calls)
    assert 2 <= lookups < 10
    # Every call got only the time left, never more than the budget.
    assert max(fake.timeouts) <= 1.5
    assert time.monotonic() - started < 1.5 + 2


def test_past_the_lcs_budget_while_reading_items_lcs_items_are_left_out(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(phone_sources, "LCS_SECONDS", 1.0)
    fake = FakeLcs(nodes=NODES * 20, pages=9, slow="OwnerItems", delay=0.4)
    sources, _ = make_sources(
        tmp_path, lcs=Lcs("https://lcs.example.com/api", "k", fake)
    )
    overview = sources.overview()
    assert phone_sources.LCS_FAILED in overview["warnings"]
    assert not [i for i in overview["needs"] if i["kind"] in ("question", "decision")]
    assert sum("OwnerItems" in request["query"] for _, _, request in fake.calls) < 5
