"""Telegram as the backup of ntfy: a job goes to one of them, never to both."""

import io
import urllib.error

import pytest

from jobwatcher import http, notify
from jobwatcher.config import Filters, load
from jobwatcher.http import FetchError, NotReached, SitePaused
from jobwatcher.models import Job
from jobwatcher.store import Store
from jobwatcher.watcher import check_once
from test_jobwatcher import write_config

TIMEOUT = FetchError("Timed out fetching it")
REFUSED = FetchError("HTTP 429 from it", 429)


@pytest.fixture
def phone(monkeypatch):
    """Both channels with a pretend network: `fail[channel]` is raised, `got` is what each one took."""
    class Phone:
        fail: dict = {}
        got: list = []
        once: set = set()

    p = Phone()
    p.fail, p.got, p.once = {}, [], set()

    def post(url, payload, headers=None, once=False):
        name = "telegram" if "telegram" in url else "ntfy"
        if once:
            p.once.add(name)
        e = p.fail.get(name)
        if e := e(payload) if callable(e) else e:
            raise e
        p.got.append((name, payload.get("message") or payload["text"]))

    monkeypatch.setattr(notify, "post_json", post)
    monkeypatch.setenv("T_TOKEN", "123:secret")
    monkeypatch.setenv("T_CHAT", "42")
    p.channels = lambda: notify.build({
        "ntfy": {"enabled": True, "topic": "t"},
        "telegram": {"enabled": True, "backup": True, "bot_token": "env:T_TOKEN", "chat_id": "env:T_CHAT"}})
    return p


@pytest.fixture
def rounds(tmp_path, monkeypatch, phone):
    """`rounds()` is one check; `rounds.jobs` is what the employer lists."""
    cfg = load(write_config(tmp_path))
    c = cfg.companies[0]
    c.type, c.options, c.filters = "greenhouse", {"company": "acme"}, Filters(include=["werkstudent*"])
    jobs: list[Job] = []
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda co: list(jobs))
    store = Store(cfg.database)

    def go():
        check_once(cfg, store, phone.channels())
        return [channel for channel, *_ in store.unsent()]
    go.jobs = jobs
    go()
    jobs.append(Job("1", "Werkstudent <A> & B", "https://a/1?x=1&y=2", "Berlin"))
    yield go
    store.close()


def test_ntfy_works_so_telegram_gets_nothing(phone, rounds):
    for _ in range(3):
        assert rounds() == []
    assert [n for n, _ in phone.got] == ["ntfy"]


@pytest.mark.parametrize("refusal", [REFUSED, FetchError("HTTP 403", 403), SitePaused("asked for a pause earlier")])
def test_a_refused_alert_goes_to_telegram_once_and_never_to_ntfy_later(phone, rounds, refusal):
    phone.fail["ntfy"] = refusal
    assert rounds() == []                      # nothing waits: it is delivered
    phone.fail.clear()                         # ntfy works again
    for _ in range(3):
        rounds()
    assert [n for n, _ in phone.got] == ["telegram"]
    assert "Werkstudent &lt;A&gt; &amp; B" in phone.got[0][1] and 'href="https://a/1?x=1&amp;y=2"' in phone.got[0][1]


def test_an_alert_that_may_have_arrived_is_never_given_to_telegram(phone, rounds):
    phone.fail["ntfy"] = TIMEOUT
    assert rounds() == ["ntfy?"]
    phone.fail["ntfy"] = REFUSED               # ntfy refuses the second try: the first may be on the phone
    assert rounds() == ["ntfy?"] and not phone.got
    phone.fail.clear()
    assert rounds() == [] and [n for n, _ in phone.got] == ["ntfy"]


def test_a_waiting_alert_whose_second_try_is_unclear_stays_with_ntfy(phone, rounds):
    phone.fail = {"ntfy": REFUSED, "telegram": NotReached("Could not reach it")}
    assert rounds() == ["ntfy"]
    phone.fail["ntfy"] = TIMEOUT
    assert rounds() == ["ntfy?"]
    phone.fail = {"ntfy": REFUSED}
    assert rounds() == ["ntfy?"] and not phone.got


def test_both_refuse_then_one_delivers(phone, rounds):
    phone.fail = {"ntfy": REFUSED, "telegram": FetchError("HTTP 401", 401)}
    assert rounds() == ["ntfy"]
    phone.fail = {"ntfy": REFUSED}
    assert rounds() == []
    phone.fail.clear()
    rounds()
    assert [n for n, _ in phone.got] == ["telegram"]


def test_telegram_without_an_answer_is_not_sent_again(phone):
    phone.fail = {"ntfy": REFUSED, "telegram": TIMEOUT}
    [ntfy] = phone.channels()
    assert notify.send_all([ntfy], "Acme", [Job("1", "Werkstudent A", "https://a/1")]) == []
    assert (ntfy.handed_over, ntfy.in_doubt) == (1, 1) and phone.once == {"telegram"}


def test_only_the_refused_jobs_of_an_employer_go_to_telegram(phone):
    phone.fail["ntfy"] = lambda p: REFUSED if "Werkstudent B" in p["message"] else TIMEOUT
    [ntfy] = phone.channels()
    left = notify.send_all([ntfy], "Acme", [Job(x, f"Werkstudent {x}", f"https://a/{x}") for x in "ABC"])
    assert [(c, j.id) for c, j in left] == [("ntfy?", "A"), ("ntfy?", "C")]
    assert len(phone.got) == 1 and "Werkstudent B" in phone.got[0][1]


def test_many_jobs_fit_into_telegram_messages_and_a_failed_part_alone_waits(phone):
    jobs = [Job(str(i), f"Werkstudent {i} " + "x" * 200, f"https://a/{i}", "Berlin " * 20) for i in range(45)]
    phone.fail = {"ntfy": REFUSED, "telegram": None}
    [ntfy] = phone.channels()
    assert notify.send_all([ntfy], "Acme", jobs) == []
    assert len(phone.got) == 13 and all(len(text) < 4096 for _, text in phone.got)      # 10 alone, 35 in three lists
    phone.got.clear()
    phone.fail["telegram"] = lambda p: FetchError("HTTP 400", 400) if "Werkstudent 44" in p["text"] else None
    left = notify.send_all([ntfy], "Acme", jobs)
    assert [j.id for _, j in left] == [str(i) for i in range(40, 45)]


def test_the_same_alert_sent_again_replaces_the_first_on_the_phone(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "post_json", lambda url, payload, headers=None: sent.append(payload))
    n = notify.Ntfy({"topic": "t"})
    n.push("Werkstudent · Acme", "Data\n1 hour old", "https://a/1")
    n.push("Werkstudent · Acme", "Data\n3 hours old", "https://a/1")
    n.push("Werkstudent · Acme", "Software\n1 hour old", "https://a/1")       # another job behind the same link
    a, b, c = (p["sequence_id"] for p in sent)
    assert a == b != c and a.isalnum()


def test_without_its_secrets_there_is_no_backup(monkeypatch):
    monkeypatch.setenv("T_EMPTY", "")
    [ntfy] = notify.build({"ntfy": {"enabled": True, "topic": "t"},
                           "telegram": {"enabled": True, "backup": True, "bot_token": "env:T_EMPTY", "chat_id": "env:T_EMPTY"}})
    assert ntfy.backup is None


def test_the_bots_token_is_in_no_error(phone):
    phone.fail["telegram"] = FetchError("HTTP 404 from https://api.telegram.org/bot123:secret/sendMessage", 404)
    with pytest.raises(FetchError) as e:
        phone.channels()[0].backup.push("a", "b", "")
    assert "secret" not in str(e.value) and e.value.status == 404


@pytest.mark.parametrize("trouble, tries", [(ConnectionResetError("gone"), 2), (503, 3)])
def test_once_means_one_request(monkeypatch, trouble, tries):
    asked = []

    def answer(req, timeout):
        asked.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, trouble, "", {}, io.BytesIO()) if trouble == 503 else trouble
    monkeypatch.setattr(http, "_open", answer)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    for once, expected in ((True, 1), (False, tries)):
        asked.clear()
        with pytest.raises(FetchError):
            http.post_json(f"https://once-{once}-{tries}.example/x".lower(), {}, once=once)
        assert len(asked) == expected
