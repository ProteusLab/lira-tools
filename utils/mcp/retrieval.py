"""Bounded, session-local MCP continuations and exact JSON result resources."""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import secrets
from typing import Any

MIN_RESPONSE_BUDGET = 2048
MAX_CURSORS = 128
MAX_RESULTS = 16
MAX_RESULT_BYTES = 64 * 1024 * 1024
MAX_CURSOR_REQUEST_BYTES = 128 * 1024


def mcp_result_bytes(payload: dict[str, Any]) -> int:
    """Conservative JSON size of both MCP representations, excluding JSON-RPC.

    The SDK serializes compact UTF-8 JSON. Default json.dumps also counts
    whitespace and ASCII escapes, so this estimate cannot undercount that body.
    Paged responses have no top-level resource_link content to account for.
    """
    return len(
        json.dumps(
            {
                "content": [{"type": "text", "text": json.dumps(payload)}],
                "structuredContent": payload,
                "isError": False,
                "resultType": "complete",
            }
        ).encode("utf-8")
    )


@dataclass(frozen=True)
class Continuation:
    method: str
    architecture: str
    digest: str
    arguments: dict[str, Any]
    offset: int
    max_bytes: int


class RetrievalError(ValueError):
    def __init__(self, location: str, message: str):
        super().__init__(message)
        self.location = location


class RetrievalStore:
    """LRU retention is bounded independently of architecture artifacts.

    Tokens are opaque and process-local. Releasing an architecture expires
    its continuations/resources. Evicted tokens report an explicit error;
    callers can restart their original query.
    """

    def __init__(self):
        self.cursors: OrderedDict[str, Continuation] = OrderedDict()
        self.results: OrderedDict[str, tuple[str, str]] = OrderedDict()
        self.result_bytes = 0

    def clear(self):
        self.cursors.clear()
        self.results.clear()
        self.result_bytes = 0

    def release(self, architecture: str):
        for token, entry in list(self.cursors.items()):
            if entry.architecture == architecture:
                del self.cursors[token]
        for token, (owner, text) in list(self.results.items()):
            if owner == architecture:
                self.result_bytes -= len(text.encode("utf-8"))
                del self.results[token]

    def cursor(self, entry: Continuation) -> str:
        encoded = json.dumps(entry.arguments, sort_keys=True)
        if len(encoded.encode("utf-8")) > MAX_CURSOR_REQUEST_BYTES:
            raise RetrievalError(
                "cursor",
                "Query is too large to retain; use fewer exact refs or smaller filters",
            )
        for token, old in list(self.cursors.items()):
            if old == entry:
                self.cursors.move_to_end(token)
                return token
        token = secrets.token_urlsafe(24)
        self.cursors[token] = deepcopy(entry)
        while len(self.cursors) > MAX_CURSORS:
            self.cursors.popitem(last=False)
        return token

    def resume(
        self, token: str, method: str, architecture: str, digest: str
    ) -> Continuation:
        if not isinstance(token, str) or token not in self.cursors:
            raise RetrievalError(
                "cursor", "Unknown or expired cursor; restart the original request"
            )
        entry = self.cursors[token]
        if (entry.method, entry.architecture, entry.digest) != (
            method,
            architecture,
            digest,
        ):
            raise RetrievalError(
                "cursor", "Cursor belongs to a different tool or architecture"
            )
        self.cursors.move_to_end(token)
        return deepcopy(entry)

    def retain_result(self, architecture: str, payload: dict[str, Any]) -> str:
        text = json.dumps(payload)
        size = len(text.encode("utf-8"))
        if size > MAX_RESULT_BYTES:
            raise RetrievalError(
                "response",
                "Exact result exceeds the resource retention limit; request a smaller page",
            )
        token = hashlib.sha256((architecture + "\n" + text).encode()).hexdigest()
        if token in self.results:
            self.results.move_to_end(token)
        else:
            self.results[token] = architecture, text
            self.result_bytes += size
        while len(self.results) > MAX_RESULTS or self.result_bytes > MAX_RESULT_BYTES:
            _, (_, discarded) = self.results.popitem(last=False)
            self.result_bytes -= len(discarded.encode("utf-8"))
        return f"adl://results/{token}/result.json"

    def result_text(self, token: str) -> str:
        if token not in self.results:
            raise RetrievalError(
                "resource",
                "Unknown or expired result resource; repeat the original request",
            )
        self.results.move_to_end(token)
        return self.results[token][1]
