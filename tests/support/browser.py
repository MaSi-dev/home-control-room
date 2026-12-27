"""Talk to the API like the web app in a browser."""

from fastapi.testclient import TestClient

ORIGIN = "https://home.example"


def password_of(username):
    return f"invented {username} word"


class Browser:
    """Keeps cookies, and sends the CSRF token and `Origin` like our web app."""

    def __init__(self, app, address="192.0.2.1"):
        # Without an address, it is like a connection through the Unix socket of the proxy.
        client = (address, 50000) if address else None
        self.client = TestClient(app, base_url=ORIGIN, client=client, raise_server_exceptions=False)
        self.csrf_token = None

    def request(self, method, path, *, headers=None, **options):
        sent = {"Origin": ORIGIN} if method != "GET" else {}
        if self.csrf_token:
            sent["X-CSRF-Token"] = self.csrf_token
        sent |= headers or {}
        sent = {name: value for name, value in sent.items() if value is not None}
        answer = self.client.request(method, path, headers=sent, **options)
        if answer.status_code == 200 and "csrf_token" in answer.text:
            self.csrf_token = answer.json()["csrf_token"]
        return answer

    def get(self, path, **options):
        return self.request("GET", path, **options)

    def post(self, path, json=None, **options):
        return self.request("POST", path, json=json, **options)

    def put(self, path, json=None, **options):
        return self.request("PUT", path, json=json, **options)

    def patch(self, path, json=None, **options):
        return self.request("PATCH", path, json=json, **options)

    def delete(self, path, **options):
        return self.request("DELETE", path, **options)

    def try_login(self, username, password=None):
        body = {"username": username, "password": password or password_of(username)}
        return self.post("/api/session", body)

    def log_in(self, username, password=None):
        answer = self.try_login(username, password)
        assert answer.status_code == 200, answer.text
        return self


def problem(answer):
    """Return the status and the code of an error."""
    return answer.status_code, answer.json()["error"]["code"]
