"""One voice for everything a human will read: emails, LinkedIn notes, answers, letters.

Why this module exists (Dec 2026 audit of 1,668 saved drafts): outreach read
like a template because the prompts *were* a template. Every email had to open
with the same identity sentence ("I am a Carnegie Mellon master's student in AI
+ Information Security, graduating May 2027"), pitch the same hard-coded
project, and end with a CTA copied verbatim, so five people at one company got
near-identical notes ending "Would you send two or three lines on what the team
actually screens for". Drafts also praised "your posts" that the research
never cited.

The fix is a looser, more human brief plus a deterministic checker:

* ``STUDENT_VOICE`` — how a real grad student writes cold notes (shared by all
  writing prompts).
* ``HONESTY_RULES`` — no invented hooks, no inflated claims.
* ``lint_message`` — catches the tells we keep seeing, so a draft that trips
  them gets one targeted rewrite instead of shipping.
* ``scrub_text`` — mechanical cleanup the model keeps getting wrong anyway
  (dashes, curly quotes, stock openers).
"""

from __future__ import annotations

import re
from typing import Iterable

STUDENT_VOICE = """\
VOICE: write like a real grad student typing a note between classes, not like a cover letter or marketing copy.
- Short. Most sentences under 20 words. Plain words. Contractions are fine (I'm, I've, it's).
- Lead with the reason you're writing to THIS person. Mention CMU once, naturally, wherever it fits. Do not open with a résumé sentence ("I am a master's student in X graduating Y").
- Pick ONE piece of your own work that matches what this person or team does, and give one concrete detail (what you built, a number, a dataset, a result). Not the same project for everyone by default: choose by fit.
- One small, specific ask. Say it the way a person would, in your own words. No pressure, no "I'd be grateful".
- Vary the shape. Not every note needs hook, then credential, then ask.
- Do not explain how your work relates to the role ("close to that work", "similar to what your team does", "maps to"). State what you did; the reader connects it.
- Do not comment on the person's tenure, career path, promotions or how long they have been somewhere.
- No flattery, no hype, no exclamation marks, no emoji, no rhetorical questions, no "not X but Y" constructions, no lists of three adjectives.
- Never use em dashes or en dashes. Use a period or a comma instead.
- Subject lines: 3 to 7 words, sentence case, specific. No "@", no "Quick question", no company name in ALL CAPS, no colons.
"""

HONESTY_RULES = """\
HONESTY: everything must be true and checkable.
- Only mention something the person wrote, posted, said or built if research.public_signals includes it with a source. Otherwise refer to their team, their role, or the posting itself. Never say "your posts", "your talk" or "your work on X" without a cited signal.
- Only claim experience that appears in the candidate context. Do not upgrade "co-built" to "built", "contributed to" to "led", or invent numbers.
- Do not claim to have used the company's product, met anyone, or applied already unless the context says so.
"""

# Phrases that mark text as machine-written or template-written. Lowercase.
BANNED_PHRASES: tuple[str, ...] = (
    "i hope this email finds you well",
    "i hope this message finds you well",
    "i hope you're doing well",
    "i hope you are doing well",
    "i wanted to reach out",
    "i am reaching out",
    "i'm reaching out",
    "i am writing to",
    "i'm writing to express",
    "i came across",
    "caught my eye",
    "stood out to me",
    "really resonated",
    "resonates with me",
    "made the role click",
    "made the opening feel concrete",
    "feel concrete",
    "maps to",
    "close to that work",
    "close to what this role",
    "close to what the role",
    "sounds close to",
    "is close to that",
    "similar to what your team",
    "similar to what this role",
    "relevant to what your team",
    "for a long time",
    "would love to",
    "love to connect",
    "keen to",
    "aligns perfectly",
    "aligns with my",
    "perfect fit",
    "great fit",
    "i'm excited",
    "i am excited",
    "i'm thrilled",
    "i am thrilled",
    "passionate about",
    "deeply passionate",
    "i would love to",
    "i'd love to",
    "i'd be grateful",
    "i would be grateful",
    "at your earliest convenience",
    "please don't hesitate",
    "please do not hesitate",
    "looking forward to hearing from you",
    "thank you for your time and consideration",
    "pick your brain",
    "touch base",
    "circle back",
    "leverage",
    "delve",
    "furthermore",
    "moreover",
    "additionally,",
    "notably,",
    "it's worth noting",
    "robust",
    "cutting-edge",
    "cutting edge",
    "state-of-the-art",
    "innovative",
    "synergy",
    "landscape",
    "game-changer",
    "game changer",
    "fast-paced",
    "dynamic team",
    "unique opportunity",
    "testament to",
    "in today's",
    "holistic",
    "seamless",
    "seamlessly",
    "spearheaded",
    "utilize",
    "tapestry",
    "embark",
    "navigate the",
    "pivotal",
    "showcase",
    "foster",
    "empower",
    "elevate",
    "transformative",
    "serves as a",
    "stands as a",
    "that said,",
    "with that in mind",
    "on top of that",
    "championed",
    "orchestrated",
    "actionable insights",
    "move the needle",
    "north star",
    "track record",
    "results-driven",
    "results-oriented",
    "best practices",
    "deeply",
    "i'm confident that",
    "i am confident that",
    "great question",
    "i hope this helps",
    "two or three lines on what the team actually screens for",
    "i am not asking you to refer me",
    "i am not asking you for a meeting",
)

_UNSOURCED_SIGNAL_RE = re.compile(
    r"\byour (recent )?(posts?|reposts?|talks?|blog|article|tweets?|thread|podcast|paper)\b", re.I
)
_RESUME_OPENER_RE = re.compile(
    r"^(hi|hello|dear)\b[^\n]*\n+\s*i(?:'m| am) (a|an) [^.]*\b(student|candidate|graduate)\b",
    re.I,
)
_BRIDGE_RE = re.compile(
    r"\b(is|are|sounds|seems|feels)\s+(very\s+|pretty\s+|really\s+)?(close|similar|related|relevant|directly relevant)\s+to\s+(that|this|what|the|your)\b",
    re.I,
)
_NOT_X_BUT_Y_RE = re.compile(r"\bnot (just|only|merely)\b[^.]{0,80}\bbut\b", re.I)
_DASH_RE = re.compile(r"\s*[—–]\s*")


def word_count(text: str) -> int:
    return len(re.findall(r"\b[\w'’-]+\b", text or ""))


def lint_message(
    *,
    body: str,
    subject: str | None = None,
    channel: str = "email",
    max_words: int | None = None,
    max_chars: int | None = None,
    cited_signals: bool = False,
    sibling_bodies: Iterable[str] = (),
    ignore_phrases: Iterable[str] = (),
) -> list[str]:
    """Return human-readable problems; empty list means ship it."""
    problems: list[str] = []
    text = body or ""
    lowered = text.lower()

    hits = [p for p in BANNED_PHRASES if p in lowered]
    if subject:
        hits += [p for p in BANNED_PHRASES if p in subject.lower() and p not in hits]
    if hits:
        problems.append("Remove stock/AI phrases: " + ", ".join(f'"{h}"' for h in hits[:8]))
    if "—" in text or "–" in text or (subject and ("—" in subject or "–" in subject)):
        problems.append("No em or en dashes; use a period or comma.")
    if "!" in text:
        problems.append("No exclamation marks.")
    if _BRIDGE_RE.search(text):
        problems.append(
            "Cut the sentence explaining how your work relates to the role; state what you did and stop."
        )
    if _NOT_X_BUT_Y_RE.search(text):
        problems.append('Drop the "not just X but Y" construction.')
    if not cited_signals and _UNSOURCED_SIGNAL_RE.search(text):
        problems.append(
            'Mentions their posts/talks/papers but research cites none: refer to their team or the role instead.'
        )
    if channel == "email" and _RESUME_OPENER_RE.search(text):
        problems.append(
            "Opens with a résumé sentence (\"I'm a ... student\"). Start with why you're writing to them."
        )
    if subject:
        if "@" in subject:
            problems.append('Subject: no "@".')
        if re.search(r"\b[A-Z]{4,}\b", subject) and not re.search(r"\b(AI|ML|LLM|NLP|CMU|AWS|GPU)\b", subject):
            problems.append("Subject: no ALL-CAPS company names.")
        if len(subject.split()) > 9:
            problems.append("Subject: keep it to 3-7 words.")
        if subject.lower().startswith("quick question"):
            problems.append('Subject: do not start with "Quick question".')
    if max_words:
        n = word_count(_strip_signature(text))
        if n > max_words:
            problems.append(f"Too long: {n} words, keep it under {max_words}.")
    if max_chars and len(text) > max_chars:
        problems.append(f"Too long: {len(text)} characters, keep it under {max_chars}.")
    ignore = tuple(ignore_phrases)
    for other in sibling_bodies:
        shared = sibling_overlap(text, other, ignore=ignore)
        if shared:
            problems.append(
                f'Repeats a sentence used for a colleague at the same company ("{shared[:70]}…"). Rephrase.'
            )
            break
    return problems


def _message_parts(text: str) -> tuple[str, str, str]:
    """(opening sentence, closing ask, full body) without greeting or signature."""
    body = _strip_signature(text or "")
    lines = [ln for ln in body.splitlines() if ln.strip()]
    if lines:
        # Drop the greeting ("Hi Sam,"), keeping any text that shares its line.
        lines[0] = re.sub(r"^\s*(hi|hello|dear|hey)\b[^,\n]{0,40},\s*", "", lines[0], flags=re.I)
        lines = [ln for ln in lines if ln.strip()]
    body = " ".join(lines)
    sentences = [s.strip() for s in re.split(r"(?<=[.?!])\s+", body) if s.strip()]
    opening = sentences[0] if sentences else ""
    ask = next((s for s in reversed(sentences) if s.endswith("?")), sentences[-1] if sentences else "")
    return opening, ask, body


def _mask_phrases(text: str, phrases: Iterable[str]) -> str:
    """Replace each phrase (role title, company) with one placeholder word."""
    for phrase in sorted({p for p in phrases if p and len(p.split()) >= 2}, key=len, reverse=True):
        words = re.findall(r"[A-Za-z0-9']+", phrase)
        if len(words) < 2:
            continue
        pattern = r"\b" + r"\W+".join(re.escape(w) for w in words) + r"\b"
        text = re.sub(pattern, "therole", text, flags=re.I)
    return text


BODY_REPEAT_WORDS = 20


def sibling_overlap(text: str, other: str, *, ignore: Iterable[str] = ()) -> str | None:
    """What makes two notes to colleagues look templated, or None.

    Notes about the same project will share facts, which is fine. What reads as
    a template is the same opening, the same ask, or a long copied passage.
    ``ignore``: phrases every note for this role must contain (the role title,
    the company), so "I applied to the Research Engineer, Cybersecurity RL
    role" is not a copied opening.
    """
    ignore = tuple(ignore)
    if ignore:
        text, other = _mask_phrases(text, ignore), _mask_phrases(other, ignore)
    open_a, ask_a, body_a = _message_parts(text)
    open_b, ask_b, body_b = _message_parts(other)
    return (
        _shared_long_phrase(open_a, open_b, min_words=8)
        or _shared_long_phrase(ask_a, ask_b, min_words=8)
        # One sentence describing the same project ("I built the Python evaluation
        # pipeline and benchmarked it on AgentDojo, RedCode, and HarmBench", 14
        # words) is a fact; 20 identical words in a row is a pasted paragraph.
        or _shared_long_phrase(body_a, body_b, min_words=BODY_REPEAT_WORDS)
    )


def scrub_text(text: str) -> str:
    """Mechanical cleanup applied to every human-facing draft."""
    if not text:
        return text
    out = text.replace("\r\n", "\n")
    out = out.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    out = out.replace("…", "...")

    # Numeric ranges keep a plain hyphen ("2022–2024" -> "2022-2024").
    out = re.sub(r"(?<=\d)\s*[—–]\s*(?=\d)", "-", out)

    def _dash(match: re.Match[str]) -> str:
        return ", "

    out = _DASH_RE.sub(_dash, out)
    out = re.sub(r",\s*,", ",", out)
    out = re.sub(
        r"(?im)^\s*i hope (this|you)[^.\n]*[.!]\s*",
        "",
        out,
    )
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def scrub_subject(subject: str | None) -> str | None:
    if subject is None:
        return None
    out = scrub_text(subject).replace(" @ ", " at ").replace("@", "at")
    return out.strip().rstrip(".")


_SIGNOFF_RE = re.compile(
    r"(?im)^\s*(thanks|thank you|many thanks|best|best regards|regards|cheers|sincerely)\s*[,.!]?\s*$"
)


def _strip_signature(text: str) -> str:
    """Drop the sign-off and signature block so limits and comparisons see the message only."""
    match = _SIGNOFF_RE.search(text or "")
    if match:
        return text[: match.start()].rstrip()
    return text


def _sentences(text: str) -> list[str]:
    return [s.strip().lower() for s in re.split(r"(?<=[.?])\s+", text or "") if s.strip()]


def _shared_long_phrase(a: str, b: str, min_words: int = 9) -> str | None:
    """Return a ≥min_words word run that appears in both texts (template reuse)."""
    if not a or not b:
        return None
    words_b = re.findall(r"[a-z0-9']+", b.lower())
    grams_b = {" ".join(words_b[i : i + min_words]) for i in range(max(0, len(words_b) - min_words + 1))}
    words_a = re.findall(r"[a-z0-9']+", a.lower())
    for i in range(max(0, len(words_a) - min_words + 1)):
        gram = " ".join(words_a[i : i + min_words])
        if gram in grams_b and not gram.startswith(("hi ", "hello ", "dear ", "best ", "thanks ")):
            return gram
    return None


def fit_linkedin_note(text: str, limit: int = 200) -> str:
    """Bring a LinkedIn connection note under the free-account limit without a model call.

    Drafts kept landing at 202-245 characters (the repair pass rarely trims enough),
    which left most notes flagged. Drops parentheticals first, then middle sentences,
    always keeping the opener and the closing question. Leaves it alone if still long.
    """
    note = re.sub(r"\s+", " ", text or "").strip()
    if len(note) <= limit:
        return note
    trimmed = re.sub(r"\s*\([^)]{0,140}\)", "", note)
    trimmed = re.sub(r"\s+([.,?!;:])", r"\1", trimmed).strip()
    if len(trimmed) <= limit:
        return trimmed
    sentences = re.split(r"(?<=[.!?])\s+", trimmed)
    if len(sentences) >= 3:
        first, middle, last = sentences[0], sentences[1:-1], sentences[-1]

        def _shorter(sentence: str) -> str | None:
            # "I co-built X and ran evals on A and B." -> "I co-built X."
            cut = max(sentence.rfind(" and "), sentence.rfind(", "))
            if cut <= 20:
                return None
            return sentence[:cut].rstrip(" ,;:") + "."

        while middle and len(" ".join([first, *middle, last])) > limit:
            longest = max(range(len(middle)), key=lambda i: len(middle[i]))
            shorter = _shorter(middle[longest])
            if shorter:
                middle[longest] = shorter
            else:
                middle.pop(longest)
        candidate = " ".join([first, *middle, last])
        if len(candidate) <= limit:
            return candidate
    return trimmed
