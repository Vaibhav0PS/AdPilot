"""Which evidence can establish a creative requirement: the pixels, the ad text, or a source record.

Each cue of a creative requirement is classified from general advertising vocabulary in the cue itself, then
in the sentence it was quoted from:

* ``visual``     - something seen in the served frames or still (shot, footage, image, view, close-up, ...);
* ``copy``       - something said in the ad copy, caption, headline or CTA (copy, caption, wording, line, ...);
* ``document``   - a signed or approved record (clearance, sign-off, approval, contract, terms, ...);
* ``mixed_all``  - the cue names both a text and a visual medium ("... wording and visual"): both must hold;
* ``mixed_any``  - the cue names the creative as a whole, or no medium at all: either medium may establish it;
* ``component``  - only a creative component with no content ("the caption", "the delivered ad"), quoted from
  a keep-unchanged statement: satisfied by the delivered ad itself.

No word list here names a brand, product, market, record or scene from any dataset; the module is tested on
synthetic and paraphrased requirements (tests/test_evidence_route.py).
"""
from __future__ import annotations

import re
from typing import Optional

VISUAL_WORDS = (r"shot|shots|footage|frame|frames|image|images|photo|photos|photograph|picture|render|rendering|"
                r"visual|visuals|view|close-?up|scene|scenes|still|on-screen|screen|title card|hero|sequence|"
                r"thumbnail|illustration|graphic|animation|clip|video|artwork|cover|card|display|presentation|"
                r"pose|framing|composition|layout|background|logo")
COPY_WORDS = (r"copy|caption|captions|wording|worded|headline|headlines|tagline|slogan|line|lines|"
              r"sentence|text|phrase|phrasing|body copy|description")
DOC_WORDS = (r"clearance|clearances|sign-?off|signed|approval|approvals|approved record|authori[sz]ation|"
             r"contract|licen[cs]e|permit|terms|agreement|waiver|certificate")
# The creative as a whole, or content that either medium can carry (a message can be on screen or in the caption).
WHOLE_WORDS = (r"creative|creatives|explainer|version|package|concept|story|execution|message|messaging|"
               r"proposition|promise|explanation|claim|statement|offer")
COMPONENT_WORDS = (r"the|a|an|its|their|this|that|delivered|associated|supplied|original|approved|current|same|"
                   r"ad|asset|assets|media|caption|captions|copy|cta|ctas|call to action|button|label|"
                   r"destination|artwork|link|url|and|,")

VISUAL_RE = re.compile(rf"\b(?:{VISUAL_WORDS})\b", re.I)
COPY_RE = re.compile(rf"\b(?:{COPY_WORDS})\b", re.I)
DOC_RE = re.compile(rf"\b(?:{DOC_WORDS})\b", re.I)
WHOLE_RE = re.compile(rf"\b(?:{WHOLE_WORDS})\b", re.I)
_COMPONENT_TOKEN = re.compile(rf"^(?:{COMPONENT_WORDS})$", re.I)
# Sentence-level context, used only when the cue itself names no medium.
SEE_RE = re.compile(r"\b(?:show|shows|showing|shown|visible|visibly|see|seen|appear|appears|display|displays|"
                    r"depict|depicts|picture|pictured|on screen|in the video|in the image|in the frame)\b", re.I)
SAY_RE = re.compile(r"\b(?:say|says|read|reads|state|states|mention|mentions|ask|asks|name|names|word|wording|"
                    r"caption|copy|headline|text)\b", re.I)
UNCHANGED_RE = re.compile(r"\b(?:unchanged|as delivered|as supplied|stay the same|keep (?:the )?(?:copy|caption|cta)|"
                          r"delivered ad|associated asset|same asset)\b", re.I)
_MEDIUM_STRIP = re.compile(rf"\b(?:{VISUAL_WORDS}|{COPY_WORDS}|{WHOLE_WORDS})\b|\b(?:and|or|with|plus)\b", re.I)


def source_quote(cue: str, quotes: list[str]) -> str:
    """The quoted sentence a cue was taken from (first quote containing it, else all quotes joined)."""
    low = cue.lower()
    for q in quotes:
        if low and low in q.lower():
            return q
    return " ".join(quotes)


def topic(cue: str) -> str:
    """The cue with medium words removed ("X wording and visual" -> "X"); the cue itself if nothing is left."""
    t = re.sub(r"\s+", " ", _MEDIUM_STRIP.sub(" ", cue)).strip(" ,;:-")
    return t or cue


def is_component(cue: str) -> bool:
    tokens = [t for t in re.split(r"[\s,]+", cue.strip()) if t]
    return bool(tokens) and all(_COMPONENT_TOKEN.match(t) for t in tokens)


def _tokens(text: str) -> list[str]:
    """Whitespace tokens without surrounding punctuation; hyphenated compounds stay one token ("four-line")."""
    return [t.strip(".,;:!?()[]\"'\u201c\u201d\u2018\u2019").lower() for t in text.split() if t.strip(".,;:!?()[]\"'\u201c\u201d")]


def _cls(token: str) -> Optional[str]:
    for name, rx in (("document", DOC_RE), ("copy", COPY_RE), ("visual", VISUAL_RE), ("whole", WHOLE_RE)):
        if rx.fullmatch(token):
            return name
    if token == "asset":
        return "visual"
    return None


def classify(cue: str, quote: str = "") -> tuple[str, str]:
    """(kind, cue to check). See the module docstring for the kinds.

    The head noun (last token) decides first; other medium words count only when joined to it by a
    conjunction ("X wording and visual"). Without a medium in the cue, the quoted sentence decides.
    """
    c = cue.strip()
    if is_component(c):
        if UNCHANGED_RE.search(quote or ""):
            return "component", c
        # "the caption" as the subject of a content clause: check the clause against the ad text.
        return ("copy", quote.strip() or c) if COPY_RE.search(c) else ("visual", quote.strip() or c)
    toks = _tokens(c)
    if any(t in ("title", "card") for t in toks[-2:]) and toks[-1] == "card":
        return "visual", c
    head = _cls(toks[-1]) if toks else None
    others = {_cls(t) for t in toks[:-1]} - {None}
    joined = bool(re.search(r"\b(?:and|plus|with)\b|,", c, re.I))
    if head == "document":
        return "document", c
    if head == "copy":
        return ("mixed_all", topic(c)) if joined and others & {"visual", "whole"} else ("copy", c)
    if head == "visual":
        return ("mixed_all", topic(c)) if joined and "copy" in others else ("visual", c)
    if head == "whole":
        if joined and "copy" in others:
            return "mixed_all", topic(c)
        # "show the X promise" / "X visible in the video": the sentence asks for it on screen.
        return ("visual", c) if SEE_RE.search(quote or "") else ("mixed_any", c)
    # Head noun names no medium: whole-token medium words elsewhere in the cue, then the sentence.
    if others == {"copy"}:
        return "copy", c
    if others == {"visual"}:
        return "visual", c
    if others & {"copy"} and others & {"visual", "whole"}:
        return "mixed_any", c
    q = quote or ""
    qtoks = {_cls(t) for t in _tokens(q)} - {None}
    see, say = bool(SEE_RE.search(q)), bool(SAY_RE.search(q))
    if see or ("visual" in qtoks and "copy" not in qtoks):
        return "visual", c          # the sentence asks for something to be seen
    if "copy" in qtoks or say:
        return "copy", c
    return "mixed_any", c


def combine(polarity: str, results: list[Optional[bool]], mode: str) -> Optional[bool]:
    """Combine per-medium results. ``mode`` 'all': every part must hold; 'any': one medium suffices for must_show
    (results are already polarity-adjusted: True means the requirement holds for that medium)."""
    if mode == "all" or polarity == "must_not_show":
        if any(r is False for r in results):
            return False
        return None if any(r is None for r in results) else True
    if any(r is True for r in results):
        return True
    return None if any(r is None for r in results) else False
