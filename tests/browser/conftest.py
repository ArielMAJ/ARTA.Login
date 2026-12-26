"""Starts the site as in production, with a mailbox in the place of ARTA.Notifications."""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import pytest
import redis
from playwright.sync_api import sync_playwright

PHONE = {"width": 360, "height": 740}
COMPUTER = {"width": 1280, "height": 800}


class Mailbox(BaseHTTPRequestHandler):
    emails: list[dict] = []
    refused: set[str] = set()
    """Addresses whose emails can't be sent now"""
    is_down = False

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        sent = json.loads(self.rfile.read(size))
        # The others are for who takes care of the platform
        is_refused = sent.get("to") in self.refused
        if self.path == "/emails" and not is_refused:
            self.emails.append(sent)
        self.send_response(502 if is_refused else 200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")

    def do_GET(self):
        """If it is working, which is asked before some emails."""
        self.send_response(503 if self.is_down else 200)
        self.end_headers()

    def log_message(self, *_):
        pass


@pytest.fixture(scope="session")
def mailbox():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Mailbox)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


@pytest.fixture(scope="session")
def site(mailbox):
    port = os.getenv("SITE_TEST_PORT", "3456")
    address = f"http://localhost:{port}"
    # Apart from the other tests, and counting from zero
    redis_url = os.environ["REDIS_URL"].rstrip("/") + "/9"
    redis.Redis.from_url(redis_url).flushdb()
    settings = {
        "SITE_URL": address,
        "REDIS_URL": redis_url,
        "APPLICATION_PORT": port,
        "RELOAD": "false",
        "NOTIFICATIONS_URL": f"http://127.0.0.1:{mailbox.server_port}",
        "NOTIFICATIONS_API_KEY": "only-for-tests",
        "APP_URL": address,
        "SITE_CONTACT": "privacy@example.com",
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "src.main"], env={**os.environ, **settings}
    )
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"{address}/health", timeout=1)
                break
            except OSError:
                time.sleep(0.5)
        yield address
    finally:
        process.terminate()
        process.wait()


@pytest.fixture(scope="session")
def chromium():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or None
        )
        yield browser
        browser.close()


@pytest.fixture
def open_page(chromium, site):
    contexts = []

    def open_one(size=PHONE, **options):
        context = chromium.new_context(
            viewport=size, base_url=site, **{"locale": "en-US", **options}
        )
        contexts.append(context)
        page = context.new_page()
        page.problems = []
        page.on("pageerror", lambda error: page.problems.append(str(error)))
        page.on(
            "console",
            lambda message: (
                # The answers of 400 and more are also there, and are not of the page
                page.problems.append(message.text)
                if message.type == "error" and "status of" not in message.text
                else None
            ),
        )
        return page

    yield open_one
    problems = [p for c in contexts for page in c.pages for p in page.problems]
    for context in contexts:
        context.close()
    assert not problems


@pytest.fixture
def email():
    return f"{uuid4().hex[:12]}@example.com"


@pytest.fixture
def link(mailbox):
    def newest(template: str, email: str) -> str:
        for _ in range(50):
            for sent in reversed(Mailbox.emails):
                if (sent["template"], sent["to"]) == (template, email):
                    return sent["link"]
            time.sleep(0.1)
        raise AssertionError(f"No {template} for {email}")

    return newest
