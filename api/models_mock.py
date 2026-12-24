"""Deterministic stand-in for the two model tiers. It is rules, not AI, and the UI says so."""

import json
import re

_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50,
}
_SYNONYMS = {
    "cust": "customer", "client": "customer", "no": "id", "num": "id", "ref": "id",
    "mail": "email", "amt": "amount", "value": "amount", "quantity": "qty", "count": "qty",
}
_ISSUE_RE = re.compile(r"^- (\S+) \[\w+\]: .*\(got: (.*)\)$", re.MULTILINE)


def _tokens(name: str) -> set[str]:
    parts = re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower().replace("_", " ").split()
    return {_SYNONYMS.get(p, p) for p in parts}


def _number(text: str, words: bool) -> float | int | None:
    if match := re.search(r"-?\d+(?:\.\d+)?", text.replace(",", "")):
        return float(match[0]) if "." in match[0] else int(match[0])
    if words:
        found = [_WORDS[w] for w in re.findall(r"[a-z]+", text.lower()) if w in _WORDS]
        if found:
            return sum(found)
    return None


class MockCaller:
    """'mock-small' reads digits and naming styles. 'mock-large' also reads words and synonyms."""

    def complete(self, model: str, messages: list[dict[str, str]]) -> str:
        large = model.endswith("large")
        body = messages[-1]["content"]
        if body.startswith("MAP_KEYS"):
            group = json.loads(body.split("\n", 1)[1])
            mapping = {}
            parent = _tokens(group["at"].replace(".", " "))  # "customer_no" inside customer is "id"
            for old in group["unused"]:
                for new in group["missing"]:
                    plain = old.replace("_", "").lower() == new.replace("_", "").lower()
                    if plain or (large and _tokens(old) - parent == _tokens(new) - parent):
                        mapping[old] = new
            return json.dumps(mapping)
        patch = {}
        for path, got in _ISSUE_RE.findall(body):
            value = _number(got, words=large)
            if value is not None:
                patch[path] = value
        return json.dumps(patch)
