"""HTTPS fixture client. Credentials stay in ignored private state; errors never print bodies."""
import http.cookiejar
import json
import ssl
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, HTTPCookieProcessor, ProxyHandler, Request, build_opener


class Client:
    def __init__(self, base, bearer=None):
        self.base, self.bearer = base.rstrip("/"), bearer
        self.jar = http.cookiejar.CookieJar()
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(self.jar),
                                  HTTPSHandler(context=ssl.create_default_context()))

    def call(self, path, method="GET", body=None, headers=None, expected=(200,)):
        extra = {"Content-Type": "application/json", **(headers or {})}
        if self.bearer:
            extra["Authorization"] = "Bearer " + self.bearer
        elif method not in ("GET", "HEAD"):
            token = self.call("/api/identity/csrf")
            extra[token["headerName"]] = token["token"]
            extra["Origin"] = self.base
        request = Request(self.base + path, method=method, headers=extra,
                          data=json.dumps(body).encode() if body is not None else None)
        try:
            response = self.opener.open(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            if response.status not in expected:
                try:code=json.loads(response.read(4096)).get('code','')
                except (ValueError,AttributeError):code=''
                raise RuntimeError(f"{method} {path.split('?')[0]} returned HTTP {response.status} {code}; body withheld")
            content = response.read()
            return json.loads(content) if content else None


def native_login(base, handle, password):
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()))
    request = Request(base + "/api/identity/mobile-sessions", method="POST",
                      data=json.dumps({"login": handle, "password": password}).encode(),
                      headers={"Content-Type": "application/json"})
    with opener.open(request, timeout=10) as response:
        return json.load(response)["accessToken"]
