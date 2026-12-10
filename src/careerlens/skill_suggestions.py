"""Find catalog terms in a vacancy description."""

import re
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class SkillMatch:
    skill_id: int
    name: str
    mention: str
    context: str


def suggest_skills(description: str, catalog: Iterable[tuple[int, str, list[str]]]) -> list[SkillMatch]:
    terms = {}
    for skill_id, name, aliases in catalog:
        terms.setdefault(" ".join(name.lower().split()), (skill_id, name))
        for alias in aliases:
            terms[" ".join(alias.lower().split())] = (skill_id, name)
    if not terms:
        return []

    patterns = []
    for term in sorted(terms, key=len, reverse=True):
        # An isolated lowercase r or the English verb go is weak evidence.
        if term in {"r", "go"}:
            patterns.append(f"(?-i:{term.capitalize()})")
        else:
            patterns.append(r"[^\S\r\n]+".join(re.escape(word) for word in term.split()))
    pattern = re.compile(r"(?<![\w+#])(?:" + "|".join(patterns) + r")(?![\w+#])", re.IGNORECASE)

    matches = {}
    for match in pattern.finditer(description):
        mention = match.group()
        term = terms.get(" ".join(mention.lower().split()))
        if term is None:
            continue
        skill_id, name = term
        if skill_id in matches:
            continue
        start, end = match.span()
        before = description[max(0, start - 60):start].rsplit("\n", 1)[-1]
        after = description[end:end + 60].split("\n", 1)[0]
        context = " ".join((before + mention + after).split())
        matches[skill_id] = SkillMatch(skill_id, name, mention, context)
    return list(matches.values())
