import json
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from sqlalchemy import select, update

from clams import abuse, cli, db, links, notify, safebrowsing, users
from clams.settings import settings
from conftest import csrf_of, shorten, signup

PERSON = {"user-agent": "Mozilla/5.0 (Macintosh) Chrome/131.0 Safari/537.36"}


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "send", lambda title, message, link: out.append((title, message, link)) or True)
    return out


@pytest.mark.parametrize("url, site", [
    ("https://poshmark.pay-help.example/m/1", "pay-help.example"),
    ("https://www.shop.co.uk/", "shop.co.uk"),
    ("https://someone.github.io/x", "someone.github.io"),
    ("https://github.io/", "github.io"),
    ("http://93.184.216.34/x", "93.184.216.34"),
])
def test_site_of(url, site):
    assert abuse.site_of(url) == site


def test_third_link_to_a_site_alerts_once(client, sent, monkeypatch):
    monkeypatch.setattr(settings, "anon_links_per_hour", 0)
    shorten(client, "https://a.scam.example/1")
    shorten(client, "https://b.scam.example/2")
    shorten(client, "https://notscam.example/")  # ends the same way, but is another site
    assert sent == []
    client.post("/api/v1/shorten", json={"url": "https://a.scam.example/3"})
    shorten(client, "https://a.scam.example/4")
    assert len(sent) == 1
    title, message, link = sent[0]
    assert title == "3 new links to one site" and "scam[.]example" in message and "scam.example" not in message
    assert "/admin?code=" in link


def test_old_links_and_trusted_accounts_do_not_alert(client, sent, monkeypatch):
    monkeypatch.setattr(settings, "trusted_accounts", ["bot@example.com"])
    shorten(client, "https://a.example/1")
    shorten(client, "https://a.example/2")
    with db.tx() as conn:
        conn.execute(update(db.links).values(created_at=db.utcnow() - timedelta(days=2)))
    shorten(client, "https://a.example/3")
    signup(client, "bot@example.com")
    for n in range(4):
        shorten(client, f"https://news.example/{n}")
    assert sent == []


def test_burst_of_clicks_across_a_site_alerts_once(client, sent, monkeypatch):
    monkeypatch.setattr(settings, "alert_clicks", 4)
    codes = [links.create(f"https://x.scam.example/{n}", user_id=None).link["code"] for n in range(2)]
    for _ in range(5):
        client.get(f"/{codes[0]}", headers={"user-agent": "Googlebot/2.1"})
    client.get(f"/{codes[0]}", headers=PERSON)
    client.get(f"/{codes[0]}", headers=PERSON)
    client.get(f"/{codes[1]}", headers=PERSON)
    assert sent == []
    client.get(f"/{codes[1]}", headers=PERSON)
    client.get(f"/{codes[1]}", headers=PERSON)
    assert [t for t, _, _ in sent] == ["4 clicks to one site"]


def test_a_failed_alert_is_tried_again_and_never_breaks_the_page(client, monkeypatch):
    tries = []
    monkeypatch.setattr(settings, "alert_links", 1)
    monkeypatch.setattr(notify, "send", lambda *a: tries.append(a) or False)
    shorten(client, "https://a.example/1")
    shorten(client, "https://a.example/2")
    assert len(tries) == 2

    def boom(*a):
        raise RuntimeError

    monkeypatch.setattr(notify, "send", boom)
    shorten(client, "https://a.example/3")


def test_a_report_alerts_once_per_clam(client, sent):
    code = links.create("https://bad.example/", user_id=None).link["code"]
    for _ in range(2):
        r = client.post("/report", data={"code": code, "reason": "phishing", "details": "fake shop",
                                         "email": "me@example.com", "csrf": csrf_of(client)})
        assert r.headers["location"] == "/"
    assert len(sent) == 1
    assert sent[0][0] == "Clam reported: phishing"
    assert "fake shop" in sent[0][1] and "me@example.com" not in sent[0][1]


def test_push_falls_back_to_email(monkeypatch):
    users.sign_up("boss@example.com", "password123")
    users.set_admin("boss@example.com", True)
    users.sign_up("other@example.com", "password123")
    monkeypatch.setattr(settings, "ntfy_url", "http://127.0.0.1:9")
    monkeypatch.setattr(settings, "ntfy_topic", "t")
    monkeypatch.setattr(settings, "resend_api_key", "k")
    mails = []
    monkeypatch.setattr(notify.mailer, "send", lambda to, subject, text: mails.append((to, subject)) or True)
    assert notify.send("Title", "Body", "https://x.example/")
    assert mails == [("boss@example.com", "Clams: Title")]


# --- the daily review --------------------------------------------------------


def off(code):
    return links.by_code(code)["disabled_reason"]


def test_review_turns_off_what_google_now_lists(sent, monkeypatch, capsys):
    monkeypatch.setattr(settings, "safe_browsing_key", "k")
    monkeypatch.setattr(safebrowsing, "_matches", lambda urls: set())
    good = links.create("https://good.example/", user_id=None).link["code"]
    bad = links.create("https://bad.example/x", user_id=None).link["code"]
    monkeypatch.setattr(safebrowsing, "_matches", lambda urls: {u for u in urls if "bad" in u})
    assert cli.main(["review", "--dry-run"]) == 0
    assert off(bad) is None and sent == []
    assert cli.main(["review"]) == 0
    assert off(bad) == "review:safe-browsing" and off(good) is None
    assert sent[0][0] == "Turned off 1 unsafe link(s)" and "bad[.]example" in sent[0][1]


def test_review_fails_loudly_when_google_does_not_answer(sent, monkeypatch, capsys):
    monkeypatch.setattr(settings, "safe_browsing_key", "k")
    links.create("https://good.example/", user_id=None)

    def down(urls):
        raise RuntimeError

    monkeypatch.setattr(safebrowsing, "_matches", down)
    assert cli.main(["review"]) == 1
    assert "Safe Browsing recheck failed" in capsys.readouterr().err


def test_lookup_copes_when_google_rewrites_an_address(monkeypatch):
    monkeypatch.setattr(safebrowsing, "_matches", lambda urls: {"https://bad.example/~x"} if "https://bad.example/%7Ex" in urls else set())
    assert safebrowsing.lookup(["https://ok.example/", "https://bad.example/%7Ex"]) == {"https://bad.example/%7Ex"}


@pytest.fixture
def claude(monkeypatch):
    """A stand-in for the Claude API, so the real SDK builds and parses every request."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append(body)
            listing = body["messages"][0]["content"]
            rows = [ln.split(" ", 1) for ln in listing.splitlines() if ln[:1].isdigit()]
            refuse = "refuseme" in listing
            verdicts = [{"id": int(n), "suspicious": "poshmark." in u, "reason": "imitates Poshmark" if "poshmark." in u else ""}
                        for n, u in rows]
            out = json.dumps({"id": "m", "type": "message", "role": "assistant", "model": body["model"],
                              "content": [] if refuse else [{"type": "text", "text": json.dumps({"verdicts": verdicts})}],
                              "stop_reason": "refusal" if refuse else "end_turn", "stop_sequence": None,
                              "usage": {"input_tokens": 1, "output_tokens": 1}}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    yield seen
    server.shutdown()


def test_claude_reads_each_address_once_without_private_parts(claude, sent):
    links.create("https://user:pw@fine.example/a?token=secret#frag", user_id=None)
    bad = links.create("https://poshmark.pay-help.example/m/1", user_id=None).link
    assert cli.main(["review"]) == 0
    assert "secret" not in json.dumps(claude) and "pw@" not in json.dumps(claude) and "frag" not in json.dumps(claude)
    assert claude[0]["model"] == "claude-haiku-5-5" and claude[0]["output_config"]["effort"] == "low"
    assert claude[0]["output_config"]["format"]["type"] == "json_schema"
    assert sent[0][0] == "1 suspicious link(s)" and "imitates Poshmark" in sent[0][1]
    assert off(bad["code"]) is None  # a person decides
    assert cli.main(["review"]) == 0
    assert len(claude) == 1 and len(sent) == 1

    links.edit(links.by_code(bad["code"]), url="https://poshmark.other.example/")
    cli.main(["review"])
    assert len(claude) == 2 and len(sent) == 2


def test_a_refused_address_goes_to_a_person_and_the_rest_are_read(claude, sent):
    for u in ("https://a.example/", "https://refuseme.example/", "https://poshmark.x.example/"):
        links.create(u, user_id=None)
    r = abuse.review()
    assert not r.problems and r.read == 3
    assert {abuse.site_of(row.url) for row, _ in r.suspicious} == {"refuseme.example", "x.example"}


def test_unsent_suspicions_are_raised_again(claude, monkeypatch):
    links.create("https://poshmark.x.example/", user_id=None)
    monkeypatch.setattr(notify, "send", lambda *a: False)
    assert cli.main(["review"]) == 1
    with db.tx() as conn:
        assert conn.execute(select(db.link_reviews)).first() is None


def test_admin_sees_and_clears_suspicious_clams(claude, sent, client):
    link = links.create("https://poshmark.x.example/", user_id=None).link
    abuse.review()
    signup(client, "boss@example.com")
    assert client.post(f"/admin/reviews/{link['id']}/clear", data={"csrf": csrf_of(client)}).status_code == 404
    users.set_admin("boss@example.com", True)
    assert "imitates Poshmark" in client.get("/admin").text
    client.post(f"/admin/reviews/{link['id']}/clear", data={"csrf": csrf_of(client)})
    assert "imitates Poshmark" not in client.get("/admin").text
