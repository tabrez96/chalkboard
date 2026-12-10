import re
from collections.abc import Iterable

from chalkboard.ai.base import GENERATE_MAX_TOKENS, Health, Vector

TEACHER_PLACEHOLDER = "Teacher"
SHARED_PLACEHOLDER = "Student"  # a name part two students share
ALWAYS_KEPT = {
    "student",
    "teacher",
}  # the placeholders' own words are never names on their own


def placeholder(index: int) -> str:
    # 0 -> "Student A" … 25 -> "Student Z", 26 -> "Student 27"
    return f"Student {chr(65 + index)}" if index < 26 else f"Student {index + 1}"


def _key(parts: list[str]) -> str:
    # lower(), not casefold(): spellings the regex tells apart (Weiß, Weiss) stay apart.
    return " ".join(parts).lower()


class Redactor:
    """Replaces student and teacher names with placeholders, and back again."""

    def __init__(
        self,
        students: list[str],
        teacher: str | None = None,
        keep: Iterable[str] = (),
    ):
        keep = list(keep)
        people = [(teacher, TEACHER_PLACEHOLDER)] if teacher else []
        people += [(name, placeholder(i)) for i, name in enumerate(students)]
        self._full_names = {
            placeholder(i): " ".join(name.split()) for i, name in enumerate(students)
        }
        self._teacher = " ".join(teacher.split()) if teacher else None

        full: dict[str, tuple[list[str], str]] = {}
        parts_of: dict[str, tuple[list[str], str]] = {}
        for name, mark in people:
            parts = name.split()
            if not parts:
                continue
            full.setdefault(_key(parts), (parts, mark))
            for part in parts:
                if len(part) < 2 or part.lower() in ALWAYS_KEPT:
                    continue
                known = parts_of.get(_key([part]))
                if known is None:
                    parts_of[_key([part])] = ([part], mark)
                elif known[1] != mark:
                    parts_of[_key([part])] = (known[0], SHARED_PLACEHOLDER)

        terms: dict[str, tuple[list[str], str | None]] = {**parts_of, **full}
        # A full name always wins over a part. Kept names (the subjects') match as a
        # whole and are left as written, unless they are a person's name: privacy wins.
        for name in keep:
            parts = name.split()
            if parts and _key(parts) not in terms:
                terms[_key(parts)] = (parts, None)
        ordered = sorted(
            terms.values(), key=lambda t: len(" ".join(t[0])), reverse=True
        )
        # One capture group per spelling: the group that matched gives the placeholder.
        self._marks = [mark for _, mark in ordered]
        alternatives = [
            "(" + r"\s+".join(re.escape(p) for p in parts) + ")" for parts, _ in ordered
        ]
        self._pattern = (
            re.compile(
                r"(?<!\w)(?:" + "|".join(alternatives) + r")(?!\w)", re.IGNORECASE
            )
            if alternatives
            else None
        )

        restores = {mark: name for mark, name in self._full_names.items() if name}
        if self._teacher:
            restores[TEACHER_PLACEHOLDER] = self._teacher
        self._restores = restores
        marks = sorted(restores, key=len, reverse=True)
        self._restore_pattern = (
            re.compile(
                r"(?<!\w)(?:" + "|".join(re.escape(m) for m in marks) + r")(?!\w)"
            )
            if marks
            else None
        )

    def redact(self, text: str) -> str:
        return self.redact_spelled(text)[0]

    def redact_spelled(self, text: str) -> tuple[str, dict[str, set[str]]]:
        """Redacts text and returns, per placeholder, the spellings it replaced."""
        spellings: dict[str, set[str]] = {}
        if self._pattern is None:
            return text, spellings

        def swap(m: re.Match) -> str:
            mark = self._marks[m.lastindex - 1]
            if mark is None:
                return m.group(0)
            spellings.setdefault(mark, set()).add(" ".join(m.group(0).split()))
            return mark

        return self._pattern.sub(swap, text), spellings

    def restore_spelled(self, text: str, spellings: dict[str, set[str]]) -> str:
        """Puts back only the placeholders this request used: the exact text they replaced."""
        back: dict[str, str] = {}
        for mark, seen in spellings.items():
            if mark == SHARED_PLACEHOLDER:
                continue
            if len({s.lower() for s in seen}) == 1:
                back[mark] = min(seen)
            elif mark in self._restores:
                back[mark] = self._restores[mark]
        if not back:
            return text
        marks = sorted(back, key=len, reverse=True)
        pattern = re.compile(
            r"(?<!\w)(?:" + "|".join(re.escape(m) for m in marks) + r")(?!\w)"
        )
        return pattern.sub(lambda m: back[m.group(0)], text)

    def restore(self, text: str) -> str:
        if self._restore_pattern is None:
            return text
        return self._restore_pattern.sub(lambda m: self._restores[m.group(0)], text)


def _restore_all(value, fix):
    if isinstance(value, str):
        return fix(value)
    if isinstance(value, list):
        return [_restore_all(v, fix) for v in value]
    if isinstance(value, dict):
        return {k: _restore_all(v, fix) for k, v in value.items()}
    return value


class RedactingClient:
    """The only way the app reaches a model: names are replaced before every request."""

    def __init__(self, inner, redactor: Redactor):
        self._inner = inner  # the real model client; private on purpose
        self.redactor = redactor

    def generate(
        self, prompt: str, schema: dict, max_tokens: int = GENERATE_MAX_TOKENS
    ) -> dict:
        prompt, spellings = self.redactor.redact_spelled(prompt)
        result = self._inner.generate(prompt, schema, max_tokens=max_tokens)
        return _restore_all(
            result, lambda t: self.redactor.restore_spelled(t, spellings)
        )

    def chat(self, messages: list[dict[str, str]]) -> str:
        clean = [{**m, "content": self.redactor.redact(m["content"])} for m in messages]
        return self.redactor.restore(self._inner.chat(clean))

    def embed(self, texts: list[str]) -> list[Vector]:
        return self._inner.embed([self.redactor.redact(t) for t in texts])

    def health(self) -> Health:
        return self._inner.health()  # sends no text

    def limit_time(self, seconds: float) -> None:
        # Fakes in tests have no time limit; only the real client needs one.
        limit = getattr(self._inner, "limit_time", None)
        if limit is not None:
            limit(seconds)

    def close(self) -> None:
        self._inner.close()
