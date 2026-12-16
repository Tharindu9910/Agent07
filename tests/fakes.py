"""In-memory stand-ins for Firestore and outbound HTTP, enough for the services' queries."""
import copy
import uuid
from dataclasses import dataclass, field

from google.api_core.exceptions import AlreadyExists, NotFound
from google.cloud.firestore_v1.transforms import Increment

from providers.base import Message, ModelReply, ToolCall, Usage


class Snapshot:
    def __init__(self, ref, data):
        self.reference = ref
        self.id = ref.id
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return copy.deepcopy(self._data)

    def get(self, name):
        return (self._data or {}).get(name)


class DocumentRef:
    def __init__(self, store, collection, doc_id):
        self._store, self._collection, self.id = store, collection, doc_id

    @property
    def _docs(self):
        return self._store.setdefault(self._collection, {})

    @staticmethod
    def _apply(target, updates):
        for key, value in updates.items():
            if isinstance(value, Increment):
                target[key] = target.get(key, 0) + value.value
            else:
                target[key] = copy.deepcopy(value)

    def get(self):
        return Snapshot(self, copy.deepcopy(self._docs.get(self.id)))

    def set(self, data, merge=False):
        current = self._docs.get(self.id, {}) if merge else {}
        self._apply(current, data)
        self._docs[self.id] = current

    def create(self, data):
        if self.id in self._docs:
            raise AlreadyExists("exists")
        self.set(data)

    def update(self, data):
        if self.id not in self._docs:
            raise NotFound("missing")
        self._apply(self._docs[self.id], data)

    def delete(self):
        self._docs.pop(self.id, None)


class Query:
    def __init__(self, store, collection, filters=(), order=None, after=None, count=None):
        self._store, self._collection = store, collection
        self._filters, self._order, self._after, self._count = list(filters), order, after, count

    def _copy(self, **changes):
        args = dict(filters=self._filters, order=self._order, after=self._after, count=self._count)
        args.update(changes)
        return Query(self._store, self._collection, **args)

    def where(self, name, op, value):
        assert op == "=="
        return self._copy(filters=[*self._filters, (name, value)])

    def order_by(self, name):
        return self._copy(order=name)

    def start_after(self, values):
        return self._copy(after=values)

    def limit(self, count):
        return self._copy(count=count)

    def stream(self):
        docs = self._store.get(self._collection, {})
        rows = [(doc_id, data) for doc_id, data in docs.items()
                if all(data.get(k) == v for k, v in self._filters)]
        if self._order:
            rows.sort(key=lambda row: row[1].get(self._order))
            if self._after:
                rows = [r for r in rows if r[1].get(self._order) > self._after[self._order]]
        if self._count is not None:
            rows = rows[: self._count]
        for doc_id, data in rows:
            ref = DocumentRef(self._store, self._collection, doc_id)
            yield Snapshot(ref, copy.deepcopy(data))

    def get(self):
        return list(self.stream())


class Collection(Query):
    def document(self, doc_id):
        return DocumentRef(self._store, self._collection, doc_id)


class FakeFirestore:
    def __init__(self):
        self.data = {}

    def collection(self, name):
        return Collection(self.data, name)


@dataclass
class FakeResponse:
    status_code: int = 200
    body: object = field(default_factory=dict)
    content: bytes = b""

    @property
    def ok(self):
        return 200 <= self.status_code < 300

    def json(self):
        if isinstance(self.body, (dict, list)):
            return self.body
        raise ValueError("not json")


class FakeHttp:
    """Replaces requests.post. Routes match by URL prefix; every call is recorded."""

    def __init__(self):
        self.routes = {}
        self.calls = []

    def route(self, prefix, status=200, body=None, content=b""):
        self.routes[prefix] = FakeResponse(status, {} if body is None else body, content)

    def __call__(self, url, json=None, data=None, headers=None, timeout=None, **_):
        assert timeout, f"request to {url} has no timeout"
        self.calls.append({"url": url, "json": json, "data": data, "headers": headers or {}, "timeout": timeout})
        for prefix, response in self.routes.items():
            if url.startswith(prefix):
                return response
        return FakeResponse(404, {})

    def to(self, prefix):
        return [c for c in self.calls if c["url"].startswith(prefix)]


def say(text, stop="end"):
    return ModelReply(Message("assistant", text=text, raw=[{"type": "text", "text": text}], provider="fake"), stop,
                      Usage(10, 5, 0, 0))


def use(*calls):
    """A reply asking for tools, given as (name, arguments) pairs."""
    tool_calls = [ToolCall(f"call_{uuid.uuid4().hex[:8]}", name, arguments) for name, arguments in calls]
    return ModelReply(Message("assistant", tool_calls=tool_calls, raw=[{"type": "tool_use"}], provider="fake"),
                      "tool_use", Usage(10, 5, 0, 0))


class FakeModel:
    """Plays back scripted replies (or raises scripted errors) and records what it was sent."""
    name = "fake:model"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, system, tools, messages, timeout):
        self.calls.append({"system": system, "tools": tools, "messages": copy.deepcopy(messages), "timeout": timeout})
        reply = self.replies.pop(0) if self.replies else say("Hello!")
        if isinstance(reply, Exception):
            raise reply
        return reply
