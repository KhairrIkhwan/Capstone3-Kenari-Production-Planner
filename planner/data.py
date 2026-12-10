import csv
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .messages import historical_profile

ROOT = Path(__file__).resolve().parents[1]


def load_profile():
    def read(file):
        with (ROOT / "history" / file).open(newline="", encoding="utf-8") as source:
            return list(csv.DictReader(source))
    return historical_profile(read)


class FactoryError(RuntimeError):
    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


class Factory:
    def __init__(self, url=None):
        self.url = (url or os.getenv("SIM_URL", "http://127.0.0.1:8090")).rstrip("/")
        self.token = os.getenv("SIM_TOKEN", "")

    def request(self, path, body=None, revision=None, timeout=4, idempotency=None):
        headers = {"Content-Type": "application/json", "X-Simulator-Token": self.token}
        if idempotency:
            headers["Idempotency-Key"] = idempotency
        if revision:
            headers["If-Match"] = revision
        req = Request(self.url + path, json.dumps(body).encode() if body is not None else None, headers)
        try:
            with urlopen(req, timeout=timeout) as res:
                return json.load(res)
        except HTTPError as error:
            try:
                message = json.load(error).get("error", "The simulator rejected the request")
            except (ValueError, AttributeError):
                message = "The simulator rejected the request"
            raise FactoryError(message, error.code) from None
        except (URLError, TimeoutError, ValueError, OSError):
            raise FactoryError("The simulator is temporarily unavailable") from None

    def submit(self, plan, revision=None, dry=False, idempotency=None):
        return self.request("/plan?dry_run=1" if dry else "/plan?replace=1", plan, revision, idempotency=idempotency)
