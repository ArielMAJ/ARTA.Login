"""Going from an app to the ARTA account and back, in a browser."""

import base64
import hashlib
import json
import os
import secrets
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from tests.browser.conftest import COMPUTER, PHONE, Mailbox
from tests.browser.test_pages import PASSWORD, sign_up


class PretendApp(BaseHTTPRequestHandler):
    """Begins the login, and says who came back."""

    site = slug = ""
    verifiers: dict[str, str] = {}

    def do_GET(self):
        here = f"http://127.0.0.1:{self.server.server_port}/back"
        where = urlsplit(self.path)
        if where.path == "/login":
            state, verifier = uuid4().hex, secrets.token_urlsafe(48)
            self.verifiers[state] = verifier
            digest = hashlib.sha256(verifier.encode()).digest()
            question = {
                "client_id": self.slug,
                "redirect_uri": here,
                "response_type": "code",
                "scope": "openid profile email",
                "state": state,
                "code_challenge": base64.urlsafe_b64encode(digest).decode().strip("="),
                "code_challenge_method": "S256",
            }
            self.send_response(302)
            self.send_header(
                "Location", f"{self.site}/oauth/authorize?{urlencode(question)}"
            )
            self.end_headers()
            return
        text = "Welcome to the app"
        if where.path == "/back":
            given = {k: v[0] for k, v in parse_qs(where.query).items()}
            text = given.get("error") or f"Hello {self.name_of(given, here)}"
        self.send_response(200)
        self.end_headers()
        self.wfile.write(f"<h1>{text}</h1>".encode())

    def name_of(self, given: dict, here: str) -> str:
        form = {
            "grant_type": "authorization_code",
            "code": given["code"],
            "redirect_uri": here,
            "client_id": self.slug,
            "code_verifier": self.verifiers.pop(given["state"]),
        }
        got = urllib.request.urlopen(
            f"{self.site}/oauth/token", urlencode(form).encode()
        )
        token = json.load(got)["access_token"]
        ask = urllib.request.Request(
            f"{self.site}/oauth/userinfo", headers={"Authorization": f"Bearer {token}"}
        )
        return json.load(urllib.request.urlopen(ask))["name"]

    def log_message(self, *_):
        pass


def manage(*arguments: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "src.manage_apps", *arguments],
        env=os.environ,
        check=True,
        capture_output=True,
    )


@pytest.fixture(scope="module")
def app(site):
    server = ThreadingHTTPServer(("127.0.0.1", 0), PretendApp)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    PretendApp.site, PretendApp.slug = site, f"pretend-{uuid4().hex[:8]}"
    manage("add", PretendApp.slug, "Pretend", address, "arta")
    manage("redirects", PretendApp.slug, f"{address}/back")
    manage("login-url", PretendApp.slug, f"{address}/login")
    yield address
    manage("methods", PretendApp.slug, "password")
    server.shutdown()


@pytest.mark.parametrize("size", [PHONE, COMPUTER], ids=["phone", "computer"])
def test_a_new_person_comes_from_an_app_and_goes_back(
    app, open_page, link, email, size
):
    page = open_page(size)
    page.goto(f"{app}/login")
    expect(page.get_by_text("to continue to Pretend")).to_be_visible()
    page.get_by_role("link", name="Create account").click()
    page.get_by_label("Full name").fill("Ana Souza")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_text("to continue to Pretend")).to_be_visible()

    page.goto(link("confirm-email", email))
    page.get_by_role("button", name="Confirm email").click()
    page.get_by_role("link", name="Continue to Pretend").click()
    expect(page.get_by_text("will receive your name")).to_be_visible()
    page.get_by_role("button", name="Continue", exact=True).click()
    expect(page.get_by_role("heading", name="Hello Ana Souza")).to_be_visible()

    # From the list of apps, without any question
    page.goto("/")
    page.get_by_role("link", name="Pretend").click()
    expect(page.get_by_role("heading", name="Hello Ana Souza")).to_be_visible()

    # And with the password, straight back from the form
    page.goto("/")
    page.get_by_role("button", name="Log out").click()
    page.goto(f"{app}/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Log in").click()
    expect(page.get_by_role("heading", name="Hello Ana Souza")).to_be_visible()


def test_an_email_that_was_not_sent_keeps_the_app(app, open_page, link, email):
    Mailbox.refused.add(email)
    page = open_page()
    page.goto(f"{app}/login")
    page.get_by_role("link", name="Create account").click()
    page.get_by_label("Full name").fill("Ana Souza")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_role("alert")).to_contain_text("could not be sent")
    expect(page.get_by_text("To continue to Pretend")).to_be_visible()

    Mailbox.refused.discard(email)
    page.get_by_role("button", name="Resend").click()
    expect(page.get_by_role("status")).to_contain_text("Email sent")
    page.goto(link("confirm-email", email))
    page.get_by_role("button", name="Confirm email").click()
    page.get_by_role("link", name="Continue to Pretend").click()
    expect(page.get_by_text("will receive your name")).to_be_visible()


def test_saying_no_goes_back(app, open_page, link, email):
    page = open_page()
    sign_up(page, email)
    page.goto(link("confirm-email", email))
    page.get_by_role("button", name="Confirm email").click()
    expect(page.get_by_role("heading", name="Your email is confirmed")).to_be_visible()
    page.goto(f"{app}/login")
    page.get_by_role("button", name="Cancel").click()
    expect(page.get_by_role("heading", name="access_denied")).to_be_visible()


def test_confirming_on_another_device(app, open_page, link, email):
    computer, phone = open_page(COMPUTER), open_page()
    computer.goto(f"{app}/login")
    computer.get_by_role("link", name="Create account").click()
    computer.get_by_label("Full name").fill("Ana Souza")
    computer.get_by_label("Email").fill(email)
    computer.get_by_label("Password", exact=True).fill(PASSWORD)
    computer.get_by_role("button", name="Create account").click()
    expect(computer.get_by_text("to continue to Pretend")).to_be_visible()
    phone.goto(link("confirm-email", email))
    phone.get_by_role("button", name="Confirm email").click()
    expect(phone.get_by_role("link", name="Continue to Pretend")).to_be_visible()
    computer.get_by_role("link", name="I have confirmed my email").click()
    computer.get_by_role("button", name="Continue", exact=True).click()
    expect(computer.get_by_role("heading", name="Hello Ana Souza")).to_be_visible()
