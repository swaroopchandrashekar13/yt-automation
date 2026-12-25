"""Visuals for storyboard beats whose facts carry no visual spec.

Seed packs give every fact a hand-made visual; live research (Claude Code, Codex, Gemini)
usually gives none. For those beats the narration itself is read for what it can show:
quoted speech, two things set side by side, several amounts in one unit, dates and mission
times on a timeline, a cause and its effect, a list, one striking number. Each reading is a
candidate spec. plan_visuals picks one per beat so neighbouring scenes differ in type and the
video shows at least MIN_TYPES kinds of scene, the content quality gate's minimum.
Every spec returned passes graphics.spec_problems, so the renderer can draw it."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from ..media.graphics import THUMBNAIL_HEROES, spec_problems

MIN_TYPES = 4  # ContentQualityAgent rejects a storyboard with fewer scene types
REUSE_PENALTY = 0.06  # per earlier use of a type: spreads the choice across types

STOP = set("""a an the and or but nor so yet of in on at to for with from by into onto over under about around after before
during since until than then that this these those which who whom whose what when where while why how as is are was were be
been being am has have had do does did will would shall should can could may might must not no it its he she they we you i
his her their our your my me him them us there here also only just even still now later earlier ago more less most least very
too all some any each every both either neither other another such own same per out up down off again once if because though
although whether nearly almost roughly approximately exactly above below between among through across against along within
without toward towards upon via inside outside beyond behind like less fewer many much several few""".split())
# a lowercase word right before a number that makes it a label, not an amount ("tank number two", "No. 2", "page 5")
ID_WORDS = set("""number no nos bay pad page chapter part section step room route gate platform flight runway model version type
class grade channel figure table level stage phase episode season volume issue article row seat exit highway interstate lane
track pier dock ward district zone sector unit mission""".split())
CONTRAST_WORDS = set("""one two three first second third old new before after early late earlier later left right north south east
west upper lower inner outer original replacement planned actual expected real small large big little high low short long
cold hot wet dry""".split())
PLURAL_IRREGULAR = {"feet": "foot", "people": "person", "men": "man", "women": "woman", "children": "child", "teeth": "tooth", "mice": "mouse"}
WORD_VALUES = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                             "fifteen sixteen seventeen eighteen nineteen".split())}
WORD_VALUES.update({w: 20 + 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())})
CURRENCY = {"$": "dollars", "£": "pounds", "€": "euros"}
MON_ABBR = ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_MON = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_YR = r"(?:1\d{3}|20\d{2})"
DATE_MDY = re.compile(rf"\b(?P<mon>{_MON})\b\.?\s+(?P<day>[0-3]?\d)(?:st|nd|rd|th)?(?!\d)(?:,?\s+(?P<year>{_YR})\b)?")
DATE_DMY = re.compile(rf"\b(?P<day>[0-3]?\d)(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mon>{_MON})\b\.?(?:,?\s+(?P<year>{_YR})\b)?")
DATE_MY = re.compile(rf"\b(?P<mon>{_MON})\b\.?(?:\s+of)?,?\s+(?P<year>{_YR})\b")
YEAR = re.compile(rf"(?<![\d$£€.,:/-])\b(?P<year>{_YR})(?P<decade>s)?\b(?![.,:]\d|-)")
TEMPORAL_BEFORE = re.compile(r"\b(?:in|by|since|until|till|from|during|of|before|after|around|circa|early|late|mid)\s+(?:the\s+)?$", re.I)
CLOCK_HMS = re.compile(r"\b(?P<h>\d{1,3})\s+hours?,?\s+(?:and\s+)?(?P<m>\d{1,2})\s+minutes?(?:,?\s+(?:and\s+)?(?P<s>\d{1,2})\s+seconds?)?\b")
CLOCK_COLON = re.compile(r"(?<![\d:])(?P<h>\d{1,3}):(?P<m>[0-5]\d)(?::(?P<s>[0-5]\d))?(?![\d:])")
DURATION_BEFORE = re.compile(r"\b(?:lasted|lasting|last|for|took|takes|spent|after|over|within|in)\s+(?:about\s+|around\s+|roughly\s+|nearly\s+"
                             r"|almost\s+|just\s+|only\s+|more than\s+|less than\s+)?$", re.I)
MISSION_AFTER = re.compile(r"^\s+(?:into|after|since)\s+(?:the\s+)?(?:flight|mission|launch|lift-?off|journey|trip|voyage)\b", re.I)
NUM = re.compile(r"(?<![\w.,:/$£€-])(?P<cur>[$£€])?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\d]|[.,:]\d|\w)")
WORD_NUM = re.compile(r"\b(?P<w>(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:-(?:one|two|three|four|five|six|seven|eight|nine))?"
                      r"|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen"
                      r"|eighteen|nineteen)\b", re.I)
ODDS = re.compile(r"(?<![\w.,])(?P<a>\d[\d,]*)\s+(?:in|out of)\s+(?P<b>\d{1,3}(?:,\d{3})+|\d+)(?![\w,.]?\d)")
COMPARATIVE = re.compile(r"\s+(?:more|less|fewer|higher|lower|colder|warmer|hotter|cooler|longer|shorter|faster|slower|bigger|smaller"
                         r"|larger|greater|heavier|lighter|older|younger|earlier|later|above|below|over|under|too|than)\b", re.I)
CHANGE_VERBS = (r"(?:rose|rise|rises|risen|fell|fall|falls|fallen|grew|grow|grows|grown|dropped|drops|increased|increases|decreased"
                r"|decreases|went|goes|jumped|jumps|climbed|climbs|cut|reduced|reduces|raised|raises|changed|changes|shrank|shrinks"
                r"|slipped|soared|plunged|surged|declined|doubled|tripled)")
QUOTE = re.compile(r"[\"“]([^\"“”]{3,}?)[\"”]")
_SPEECH = (r"(?:said|says|told|tells|asked|asks|replied|replies|wrote|writes|recalled|recalls|radioed|radios|reported|reports|called"
           r"|calls|repeated|repeats|added|adds|answered|answers|announced|announces|declared|declares|explained|explains|warned"
           r"|warns|shouted|shouts|insisted|insists)")
_NAME = r"[A-Z][A-Za-z'’.-]*[a-z](?:\s+[A-Z][A-Za-z'’.-]*[a-z])*"  # Jack Swigert, Allan McDonald
CONTRAST = re.compile(r"\b(?:but|however|while|whereas|instead|only|versus|vs|compared|than|rather|yet|although|though|unlike)\b", re.I)
VERSUS = re.compile(r"\b(?P<a>[\w'-]+(?:\s+[\w'-]+)?)\s+(?:vs\.?|versus)\s+(?P<b>[\w'-]+(?:\s+[\w'-]+)?)", re.I)
REPORT_FRAME = re.compile(r"^(?:[\w'’-]+[\s,]+){0,6}?(?:concluded|found|judged|showed|shows|indicated|indicates|suggested|suggests|determined"
                          r"|reported|believed|realized|realised|noticed|discovered|confirmed|argued|estimated|calculated|proved|learned)\s+that\s+", re.I)
COND = re.compile(r"^(?:if|once|when|whenever|after|as soon as)\s+(?P<a>[^,]{6,}?),\s+(?P<b>.{6,})$", re.I)
BECAUSE = re.compile(r"^(?P<b>.{6,}?),?\s+because(?:\s+of)?\s+(?P<a>.{4,})$", re.I)
SO_THAT = re.compile(r"^(?P<a>.{6,}?),\s+(?:so|which (?:caused|meant|led to|made|let)|causing|leading to|resulting in|and then|then|until)\s+(?P<b>.{4,})$", re.I)
LED_TO = re.compile(r"^(?P<a>.{4,}?)\s+(?:led to|resulted in|triggered|set off)\s+(?P<b>.{4,})$", re.I)
NEXT_STEP = re.compile(r"^(?:then|next|finally|after that|afterwards|as a result|eventually|soon after|soon|moments later|seconds later"
                       r"|minutes later|hours later|days later)\b,?\s*", re.I)
LIST_COLON = re.compile(r"^(?P<head>[^:]{3,80}):\s+(?P<items>.+)$")
LIST_VERB = re.compile(r"^(?P<head>.{3,60}?)\s+(?:are|were|include|includes|included|including)\s+(?P<items>.+)$")
# "Four people were killed, according to one account, and ..." is a sentence, not a list of things
NOT_AN_ITEM = re.compile(r"(?:[a-z]\w*ed|according|said|told|found|built|made|held|left|lost|\w+ (?:is|are|was|were|has|have|had))\b")
LEAD_FILLER = re.compile(r"^(?:(?:and|but|yet|also|however|meanwhile|this is|that is|these are|there (?:is|was|are|were))\b[\s,]*)+", re.I)
PARTICLES = {"off", "up", "down", "out", "away", "back"}  # may end a phrase: "lifted off", "blew up"
CUT_WORDS = set("in on at to for with from by into of after before during because when while and but that which who where so than since until as or".split())
_ABBR = set("no nos dr mr mrs ms st mt jr sr vs etc approx gen col lt capt cmdr sgt inc ltd co fig vol ch u.s u.k e.g i.e".split())


# --------------------------------------------------------------------------- reading a beat
@dataclass
class Unit:
    display: str
    key: str  # singular, lowercase: what makes two amounts comparable
    end: int


@dataclass
class Quantity:
    value: float
    unit: Unit | None
    start: int
    end: int
    digits: bool  # written in figures: the numbers a writer wants seen, unlike "three astronauts"
    sub: str = ""
    delta: bool = False  # "15 degrees colder": a difference, so not charted beside levels
    in_range: bool = False  # "between 0.7 and 2.5 seconds": one span, not two amounts


@dataclass
class Moment:
    group: str  # "date" (calendar) or "clock" (elapsed time such as 55:54:53)
    start: int
    end: int
    year: int | None = None
    month: int | None = None
    day: int | None = None
    decade: bool = False
    stated_year: bool = True
    clock: tuple = ()

    def key(self) -> tuple:
        if self.group == "clock":
            h, m, s = self.clock
            return (h * 3600 + m * 60 + (s or 0),)
        return (self.year or 0, self.month or 0, self.day or 0)

    def display(self) -> str:
        if self.group == "clock":
            h, m, s = self.clock
            return f"{h}:{m:02d}" + (f":{s:02d}" if s is not None else "")
        year = f" {self.year}" if self.year and self.stated_year else ""
        if self.month and self.day:
            return f"{self.day} {MON_ABBR[self.month]}{year}"
        if self.month:
            return f"{MON_ABBR[self.month]}{year}"
        return f"{self.year}s" if self.decade else str(self.year)


@dataclass
class Quote:
    text: str
    speaker: str


@dataclass
class Reading:
    text: str
    sents: list[tuple[int, int]] = field(default_factory=list)
    quantities: list[Quantity] = field(default_factory=list)
    moments: list[Moment] = field(default_factory=list)
    quotes: list[Quote] = field(default_factory=list)
    odds: list[tuple[str, int]] = field(default_factory=list)  # ("1 in 300", start)
    protected: list[tuple[int, int]] = field(default_factory=list)  # spans a clause split must not cut (dates, quotes)

    def sent_of(self, pos: int) -> int:
        return next((i for i, (a, b) in enumerate(self.sents) if a <= pos < b), max(0, len(self.sents) - 1))

    def sentence(self, i: int) -> str:
        a, b = self.sents[i]
        return self.text[a:b]


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    """Sentence spans that survive abbreviations ("No. 2") and full stops inside quoted speech."""
    spans, start = [], 0
    for m in re.finditer(r"[.!?]+[\"”’)]*(?=\s+[\"“‘(]?[A-Z0-9])", text):
        word = re.search(r"([\w.]+)\.$", text[start:m.start() + 1])
        if text[m.start()] == "." and word and word[1].lower().rstrip(".") in _ABBR:
            continue
        chunk = text[start:m.end()]
        if chunk.count('"') % 2 or chunk.count("“") > chunk.count("”"):
            continue  # inside a quotation
        spans.append((start, m.end()))
        start = m.end() + len(text[m.end():]) - len(text[m.end():].lstrip())
    if text[start:].strip():
        spans.append((start, len(text.rstrip())))
    return spans


def _singular(w: str) -> str:
    w = w.lower()
    if w in PLURAL_IRREGULAR:
        return PLURAL_IRREGULAR[w]
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("ches", "shes", "xes", "sses", "zes")):
        return w[:-2]
    if w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def _plural(w: str) -> str:
    irregular = {v: k for k, v in PLURAL_IRREGULAR.items()}
    if w in irregular:
        return irregular[w]
    if w.endswith(("ch", "sh", "x", "s", "z")):
        return w + "es"
    if w.endswith("y") and w[-2:-1] not in ("a", "e", "i", "o", "u"):
        return w[:-1] + "ies"
    return w + "s"


def _is_plural(w: str) -> bool:
    return w in PLURAL_IRREGULAR or (w.endswith("s") and not w.endswith(("ss", "'s", "us", "is")))


def _unit_after(text: str, i: int, value: float, plural_only: bool = False) -> Unit | None:
    """The unit written right after a number at text[i]: '-volt', '%', 'degrees Fahrenheit', 'million cases', 'seconds'."""
    rest = text[i:]
    if m := re.match(r"-(?P<u>[a-z]{2,})\b(?!-)", rest):
        u = m["u"]
        if u not in STOP and not u.endswith(("ed", "ing", "ly")):
            return Unit(_plural(u) if value != 1 else u, _singular(u), i + m.end())
        return None
    if m := re.match(r"\s?%|\s+per\s?cent\b", rest):
        return Unit("%", "%", i + m.end())
    if m := re.match(r"\s*(?:°\s*|degrees?\s+)(?P<s>F|C|Fahrenheit|Celsius)\b", rest):
        sym = "°F" if m["s"].startswith("F") else "°C"
        return Unit(sym, sym, i + m.end())
    if m := re.match(r"\s*(?:°|degrees?\b)", rest):
        return Unit("degrees", "degree", i + m.end())
    mult, j = "", i
    if m := re.match(r"\s+(?P<m>million|billion|trillion|thousand)\b", rest):
        mult, j = m["m"], i + m.end()
    if m := re.match(r"\s+(?P<w>[a-z][a-z'-]*[a-z])\b", text[j:]):
        w = m["w"]
        noun = w not in STOP and not w.endswith(("ed", "ing", "ly")) and not re.fullmatch(_MON, w.capitalize())
        if noun and (_is_plural(w) or not (plural_only or mult)):
            return Unit(f"{mult} {w}".strip(), f"{mult} {_singular(w)}".strip(), j + m.end())
    if mult:
        return Unit(mult, mult, j)
    return None


def _prev_word(text: str, i: int) -> str | None:
    """The word just before position i in the same sentence ("Apollo" in "Apollo 13", "No" in "No. 2")."""
    m = re.search(r"([A-Za-z][\w']*)(\.?)\s{1,2}$", text[:i])
    if not m or (m[2] and m[1].lower() not in _ABBR):
        return None
    return m[1]


def _labels_a_thing(word: str | None) -> bool:
    """True when the word before a number makes it part of a name or label (Apollo 13, tank No. 2)."""
    return bool(word) and (word.lower() in ID_WORDS or (word[0].isupper() and word.lower() not in STOP))


def _strip_lead(name: str) -> str:
    tokens = name.split()
    while tokens and tokens[0].lower() in STOP:  # "Then Lovell" -> "Lovell"
        tokens.pop(0)
    return " ".join(tokens)


def _speaker(text: str, qa: int, qb: int, sent_start: int) -> str:
    """Who says a quote: 'Jack Swigert calls home: "..."', '"...," said Lovell', or 'he warned' after one named person."""
    found = [_strip_lead(m[1]) for m in re.finditer(rf"({_NAME})\s+(?:[a-z]+\s+){{0,2}}?{_SPEECH}\b", text[sent_start:qa])]
    if found and found[-1]:  # "Then he said" leaves nothing once "Then" is dropped
        return found[-1]
    if (m := re.match(rf"\s*,?\s*(?:{_SPEECH}\s+({_NAME})|({_NAME})\s+{_SPEECH}\b)", text[qb:])) and _strip_lead(m[1] or m[2]):
        return _strip_lead(m[1] or m[2])
    if re.search(rf"\b(?:he|she)\s+(?:\w+\s+)?{_SPEECH}\b", f"{text[sent_start:qa]} {text[qb:qb + 40]}", re.I):
        names = {n for n in (_strip_lead(x) for x in re.findall(_NAME, text[:sent_start])) if len(n.split()) >= 2}
        if len(names) == 1:  # only when the pronoun can mean just one named person
            return names.pop()
    return ""


def read(text: str) -> Reading:
    """Find the quotes, dates, mission times and amounts in a beat's narration."""
    r = Reading(text=text, sents=_sentence_spans(text))
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)

    def claim(a: int, b: int, protect: bool = True) -> None:
        taken.append((a, b))
        if protect:
            r.protected.append((a, b))

    for m in QUOTE.finditer(text):
        r.protected.append(m.span())
        if len(m[1].split()) >= 4:
            r.quotes.append(Quote(m[1].strip(), _speaker(text, m.start(), m.end(), r.sents[r.sent_of(m.start())][0])))
    for rx in (CLOCK_HMS, CLOCK_COLON):
        for m in rx.finditer(text):
            if not free(*m.span()):
                continue
            claim(*m.span())
            h, mi, s = int(m["h"]), int(m["m"]), int(m["s"]) if m["s"] else None
            if not DURATION_BEFORE.search(text[:m.start()]):
                end = m.end() + (mm.end() if (mm := MISSION_AFTER.match(text[m.end():])) else 0)
                r.moments.append(Moment("clock", m.start(), end, clock=(h, mi, s)))
            if rx is CLOCK_HMS:  # "55 hours, 54 minutes and 53 seconds" is also an amount of hours
                sub = f"and {mi} min" + (f" {s} s" if s is not None else "")
                r.quantities.append(Quantity(h, Unit("hours" if h != 1 else "hour", "hour", m.end()), m.start(), m.end(), True, sub))
    for m in ODDS.finditer(text):  # "1 in 100,000" is a chance, not the amounts 1 and 100,000
        claim(*m.span())
        r.odds.append((f"{m['a']} in {m['b']}", m.start()))
    for rx in (DATE_MDY, DATE_DMY, DATE_MY):
        for m in rx.finditer(text):
            day = int(m["day"]) if "day" in m.groupdict() and m["day"] else None
            if not free(*m.span()) or (day is not None and not 1 <= day <= 31):
                continue
            claim(*m.span())
            mon = 1 + [a.lower() for a in MON_ABBR[1:]].index(m["mon"][:3].lower())
            r.moments.append(Moment("date", m.start(), m.end(), year=int(m["year"]) if m["year"] else None, month=mon, day=day,
                                    stated_year=bool(m["year"])))
    for m in YEAR.finditer(text):
        if not free(*m.span()) or _labels_a_thing(_prev_word(text, m.start())):
            continue
        if not m["decade"] and not TEMPORAL_BEFORE.search(text[:m.start()]) and _unit_after(text, m.end(), 2, plural_only=True):
            continue  # "2000 people": a count, not a year
        claim(*m.span())
        r.moments.append(Moment("date", m.start(), m.end(), year=int(m["year"]), decade=bool(m["decade"])))
    for m in NUM.finditer(text):
        a, b = m.span()
        if not free(a, b) or _labels_a_thing(_prev_word(text, a)) or text[b:b + 2] in ("'s", "’s"):
            continue
        value = float(m["num"].replace(",", ""))
        unit = _unit_after(text, b, value)
        if m["cur"]:
            name = CURRENCY[m["cur"]]
            unit = (Unit(f"{unit.display} {name}", f"{unit.key} {name}", unit.end) if unit and unit.key in ("million", "billion", "trillion", "thousand")
                    else Unit(name, name, b))
        claim(a, unit.end if unit else b, protect=False)
        r.quantities.append(Quantity(value, unit, a, unit.end if unit else b, True))
    for m in WORD_NUM.finditer(text):
        a, b = m.span()
        if not free(a, b) or (_prev_word(text, a) or "").lower() in ID_WORDS:
            continue
        parts = m["w"].lower().split("-")
        value = float(sum(WORD_VALUES[p] for p in parts))
        unit = _unit_after(text, b, value, plural_only=True)
        if unit:  # "two inches" is an amount; "tank number two" and "two of them" are not
            claim(a, unit.end, protect=False)
            r.quantities.append(Quantity(value, unit, a, unit.end, False))
    r.quantities.sort(key=lambda q: q.start)
    for q in r.quantities:
        q.delta = bool(COMPARATIVE.match(text[q.end:]))
    temp = next((q.unit for q in r.quantities if q.unit and q.unit.key in ("°F", "°C")), None)
    for q in r.quantities:  # "36 degrees Fahrenheit ... estimated at 28 degrees": both are °F
        if temp and q.unit and q.unit.key == "degree":
            q.unit = Unit(temp.display, temp.key, q.unit.end)
    for i, q in enumerate(r.quantities[:-1]):
        nxt = r.quantities[i + 1]
        join = re.fullmatch(r"\s*(?:(?P<w>to|and|or)\s+(?:about\s+|around\s+|roughly\s+)?|[-–]\s*)", text[q.end:nxt.start])
        if not join:
            continue
        if q.unit is None and nxt.unit:  # "from 5 to 12 percent": the first number takes the second's unit
            q.unit = Unit(nxt.unit.display, nxt.unit.key, q.end)
        lead = text[max(0, q.start - 40):q.start]
        if join["w"] in ("and", "or"):
            span = bool(re.search(r"\bbetween\s+(?:about\s+|around\s+|roughly\s+)?$", lead, re.I))  # "28 volts and 65 volts" are two amounts
        else:
            span = not re.search(rf"\b{CHANGE_VERBS}\s+(?:\w+\s+)?from\s+(?:about\s+|around\s+|roughly\s+)?$", lead, re.I)
        if span:  # "between 0.7 and 2.5 seconds", "5 to 12 people": one span; "rose from 5 to 12" stays a change
            q.in_range = nxt.in_range = True
    r.moments.sort(key=lambda mo: mo.start)
    r.protected.sort()
    return r


# --------------------------------------------------------------------------- wording helpers
def _cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


def _clean(s: str, cap: bool = True) -> str:
    s = re.sub(r"\s+", " ", s).strip().strip(",;:—– ")
    s = LEAD_FILLER.sub("", s).strip().rstrip(".,;:")
    return _cap(s) if cap else s


def _shorten(s: str, n: int) -> str:
    """At most n characters, cut where a phrase ends rather than mid-phrase when it can."""
    s = s.strip()
    if len(s) <= n:
        return s
    words = s.split()
    best = None
    for i in range(3, len(words)):
        head = " ".join(words[:i])
        if len(head) > n:
            break
        prev = words[i - 1].strip(",;:")
        if words[i].lower().strip(",;:") in CUT_WORDS and (prev not in STOP | CUT_WORDS or prev in PARTICLES):
            best = head
    if best and len(best) >= n * 0.4:
        return best.rstrip(",;:—– ")
    out: list[str] = []
    for w in words:
        if len(" ".join(out + [w])) > n - 1:
            break
        out.append(w)
    while len(out) > 1 and out[-1].strip(",;:") in STOP:
        out.pop()
    return " ".join(out).rstrip(",;:—– ") + "…"


def _fmt(v: float) -> str:
    return f"{int(v):,}" if float(v).is_integer() else f"{v:g}"


def _amount(v: float, unit: str) -> str:
    return f"{_fmt(v)}{unit}" if unit in ("%", "°F", "°C") else f"{_fmt(v)} {unit}"


def _number(v: float) -> int | float:
    return int(v) if float(v).is_integer() else v


def _clauses(r: Reading, si: int) -> list[tuple[int, int]]:
    """Clause spans of sentence si, split at , ; : and dashes outside dates and quotes."""
    s0, s1 = r.sents[si]
    spans, pos = [], s0
    for m in re.finditer(r"\s*[,;:]\s+|\s+[—–]\s+|—", r.text[s0:s1]):
        a, b = s0 + m.start(), s0 + m.end()
        if any(x <= a < y for x, y in r.protected):
            continue
        spans.append((pos, a))
        pos = b
    spans.append((pos, s1))
    return [(a, b) for a, b in spans if r.text[a:b].strip()]


def _clause_at(r: Reading, pos: int) -> tuple[list[tuple[int, int]], int]:
    cl = _clauses(r, r.sent_of(pos))
    return cl, next((k for k, (a, b) in enumerate(cl) if a <= pos < b), 0)


def _qty_label(r: Reading, q: Quantity, limit: int, whole: bool = True) -> str:
    """What an amount is about: its sentence if short enough, else its clause."""
    if whole and len(s := _clean(r.sentence(r.sent_of(q.start)))) <= limit:
        return s
    cl, k = _clause_at(r, q.start)
    s = _clean(r.text[cl[k][0]:cl[k][1]])
    if len(s.split()) <= 3 and k > 0:  # "...power: 28 volts DC": the clause before says what the number is
        s = _clean(r.text[cl[k - 1][0]:cl[k - 1][1]])
    return _shorten(s, limit)


def _segment(r: Reading, q: Quantity) -> str:
    """An amount and the words after it, up to the next amount or the clause end ('75 units in June')."""
    cl, k = _clause_at(r, q.start)
    end = min([cl[k][1]] + [o.start for o in r.quantities if o.start > q.start])
    words = r.text[q.start:end].split()
    while len(words) > 1 and words[-1].strip(",;:.") in STOP | CUT_WORDS:  # lowercase only: "May" the month stays
        words.pop()
    return _shorten(_clean(" ".join(words)), 70)


def _event_label(r: Reading, mo: Moment, limit: int) -> str:
    """What happened at a date: its clause without the date ('On April 17, 1970, Apollo 13 splashed down' -> 'Apollo 13 splashed down')."""
    cl, k = _clause_at(r, mo.start)
    a, b = cl[k]
    s = r.text[a:b]
    lo, hi = mo.start - a, min(mo.end, b) - a
    if p := re.search(r"\b(?:on|in|at|by|since|until|from|during|of|around|about|circa|before|after)\s+(?:the\s+)?(?:early\s+|late\s+|mid-?)?$", s[:lo], re.I):
        lo = p.start()
    s = _clean(re.sub(r"\s+([,.;:])", r"\1", s[:lo] + " " + s[hi:]), cap=False)
    words = len(s.split())
    if words == 0 and k + 1 < len(cl):  # the date was a clause of its own ("The next day, January 28, 1986, the Shuttle lifted off")
        s = _clean(r.text[cl[k + 1][0]:cl[k + 1][1]])
    elif words < 2 and k > 0:  # "This is Apollo 13, launched on April 11, 1970" -> "Apollo 13 launched"
        s = f"{_clean(r.text[cl[k - 1][0]:cl[k - 1][1]])} {s}".strip()
    elif words < 2 and k + 1 < len(cl):
        s = _clean(r.text[cl[k + 1][0]:cl[k + 1][1]])
    return _shorten(_clean(s), limit)


def _weak_label(s: str) -> bool:
    """A label that says nothing without its sentence: one word, or a pronoun for a subject."""
    w = s.lower().split()
    return len(w) < 2 or w[0] in ("that", "this", "it", "they", "he", "she", "which", "there", "these", "those") or (len(w) == 2 and w[1] == "time")


# --------------------------------------------------------------------------- candidate visuals
class Chronology:
    """Every dated moment in the script, so a beat with one date can show where it falls among the others."""

    def __init__(self, readings: list[Reading]):
        self.readings = readings
        self.events: dict[str, dict[tuple, tuple[int, Moment]]] = {"date": {}, "clock": {}}
        last_year = None
        self._dated = [mo for r in readings for mo in r.moments if mo.group == "date" and mo.year and mo.month and mo.day]
        for i, r in enumerate(readings):
            for mo in r.moments:
                if mo.group == "date":
                    if mo.year:
                        last_year = mo.year
                    elif year := self._year_of(mo, last_year):  # "31 Aug" after "1854" earlier in the script
                        mo.year = year
                    else:
                        continue
                self.events[mo.group].setdefault(mo.key(), (i, mo))

    def _year_of(self, mo: Moment, last_year: int | None) -> int | None:
        """The year of a date given without one, or None when the script leaves it open. A wrong guess puts
        an event on the wrong side of the others (Columbia's "February 1" after a mention of October 2002)."""
        same = {d.year for d in self._dated if (d.month, d.day) == (mo.month, mo.day)}
        if len(same) == 1:
            return same.pop()
        years = {d.year for d in self._dated}
        return last_year if not years or years == {last_year} else None

    def timeline(self, i: int) -> tuple[float, dict] | None:
        r = self.readings[i]
        for mo in r.moments:
            evs = sorted(self.events[mo.group].items())
            keys = [k for k, _ in evs]
            if len(evs) < 2 or mo.key() not in keys:
                continue
            at = keys.index(mo.key())
            n = min(len(evs), 4 if all(len(m.display()) <= 8 for _, (_, m) in evs) else 3)  # long dates need wider columns
            start = max(0, min(at - 1, len(evs) - n))
            limit = {2: 70, 3: 48}.get(n, 36)
            events = [{"date": m.display(), "label": _event_label(self.readings[j], m, limit)} for _, (j, m) in evs[start:start + n]]
            if any(_weak_label(e["label"]) for e in events):
                continue  # "That started", "Eastern time": nothing a viewer could make sense of
            own = len({m.key() for m in r.moments if m.group == mo.group})
            return (0.85 if own >= 2 else 0.76), {"type": "timeline", "events": events, "highlight": at - start}
        return None


def _quote(r: Reading) -> dict | None:
    if not r.quotes:
        return None
    q = max(r.quotes, key=lambda q: len(q.text))
    return {"type": "quote", "text": _shorten(q.text, 170), "attribution": q.speaker}


def _parallel_compare(r: Reading) -> dict | None:
    """Two sentences built the same way ('Tank number one emptied normally. Tank number two only dropped to 92 percent.')."""
    sents = [_clean(r.sentence(i)) for i in range(len(r.sents))]
    for s1, s2 in zip(sents, sents[1:]):
        w1, w2 = s1.split(), s2.split()
        shortest = min(len(w1), len(w2))
        i = next((k for k in range(min(shortest, 5)) if w1[k].lower() != w2[k].lower()), None)
        if i is None or i == 0 or i >= shortest - 1:
            continue
        shared = [w.lower() for w in w1[:i]]
        if not (any(w not in STOP for w in shared) or (w1[i].lower() in CONTRAST_WORDS and w2[i].lower() in CONTRAST_WORDS)):
            continue
        j = i + 1
        if j < shortest - 1 and w1[j].lower() == w2[j].lower() and w1[j].lower() not in STOP:
            j += 1
        t1, t2 = " ".join(w1[:j]).strip(",;:"), " ".join(w2[:j]).strip(",;:")
        if max(len(t1), len(t2)) <= 26:
            return {"type": "compare", "left": {"title": t1, "lines": [_shorten(_cap(" ".join(w1[j:])), 100)]},
                    "right": {"title": t2, "lines": [_shorten(_cap(" ".join(w2[j:])), 100)]}}
    return None


def _versus(r: Reading) -> dict | None:
    m = VERSUS.search(r.text)
    if not m:
        return None
    a = [w for w in m["a"].split() if w.lower() not in STOP]
    b = [w for w in m["b"].split() if w.lower() not in STOP]
    if not a or not b:
        return None
    return {"type": "compare", "left": {"title": _cap(" ".join(a)), "lines": []}, "right": {"title": _cap(" ".join(b)), "lines": []}}


def _amounts(r: Reading) -> list[tuple[float, dict]]:
    """Bars or a comparison for amounts in the same unit."""
    groups: dict[str, list[Quantity]] = {}
    for q in r.quantities:
        if q.unit and not q.delta and not q.in_range and not any(o.value == q.value for o in groups.get(q.unit.key, [])):
            groups.setdefault(q.unit.key, []).append(q)
    out = []
    contrast = bool(CONTRAST.search(r.text))
    for qs in groups.values():
        if len(qs) < 2:
            continue
        qs = qs[:4]
        unit = next((q.unit.display for q in qs if q.value != 1), qs[0].unit.display)
        sents = Counter(r.sent_of(q.start) for q in qs)
        labels = [_qty_label(r, q, 70, whole=sents[r.sent_of(q.start)] == 1) for q in qs]
        if len(set(labels)) < len(labels):  # "75 units in June and 120 units in July": one clause, so label each amount by its own words
            labels = [_segment(r, q) for q in qs]
        distinct = len(set(labels)) == len(labels)
        if distinct:
            bars = {"type": "bars", "unit": unit, "items": [{"label": lab, "value": _number(q.value)} for lab, q in zip(labels, qs)]}
            out.append((0.85 if len(qs) >= 3 else 0.68 if contrast else 0.74, bars))
        if len(qs) != 2:
            continue
        q1, q2 = qs
        if (re.search(r"\bfrom\s+(?:about\s+|around\s+|roughly\s+)?$", r.text[max(0, q1.start - 25):q1.start], re.I)
                and re.fullmatch(r"\s*(?:\S+\s+){0,3}?to\s+(?:about\s+|around\s+)?", r.text[q1.end:q2.start], re.I)):
            out.append((0.82, {"type": "compare", "left": {"title": "Before", "lines": [_amount(q1.value, unit)]},
                               "right": {"title": "After", "lines": [_amount(q2.value, unit)]}}))
            continue
        titles = [_amount(q.value, q.unit.display) for q in qs]
        if max(map(len, titles)) <= 24:
            lines = [[_qty_label(r, q, 100, whole=sents[r.sent_of(q.start)] == 1)] if distinct else [] for q in qs]
            out.append((0.8 if contrast else 0.62, {"type": "compare", "left": {"title": titles[0], "lines": lines[0]},
                                                    "right": {"title": titles[1], "lines": lines[1]}}))
    return out


def _odds(r: Reading) -> dict | None:
    """Two chances set against each other ('1 in 100,000' claimed, '1 in 300' estimated)."""
    if len(r.odds) < 2 or r.odds[0][0] == r.odds[1][0]:
        return None
    (t1, p1), (t2, p2) = r.odds[:2]
    s1, s2 = r.sent_of(p1), r.sent_of(p2)
    lines = [[_shorten(_clean(r.sentence(s1)), 100)], [_shorten(_clean(r.sentence(s2)), 100)]] if s1 != s2 else [[], []]
    return {"type": "compare", "left": {"title": t1, "lines": lines[0]}, "right": {"title": t2, "lines": lines[1]}}


def _big_stat(r: Reading) -> tuple[float, dict] | None:
    shown = [q for q in r.quantities if not q.in_range]
    if not shown:
        return None
    q = min(shown, key=lambda q: (0 if q.unit and q.digits else 1 if q.unit else 2, q.delta, q.start))
    spec = {"type": "big_stat", "value": _number(q.value), "label": _qty_label(r, q, 100)}
    if q.unit:
        spec["unit"] = q.unit.display
    if q.sub:
        spec["sub"] = q.sub
    return (0.66 if q.unit and q.digits else 0.6 if q.unit else 0.45), spec


def _flow(r: Reading) -> tuple[float, dict] | None:
    """Cause and effect or a sequence, in the order things happened."""
    steps: list[str] = []
    for i in range(len(r.sents)):
        s = _clean(REPORT_FRAME.sub("", _clean(r.sentence(i))))
        pair = None
        if m := COND.match(s) or SO_THAT.match(s) or LED_TO.match(s):
            pair = [m["a"], m["b"]]
        elif m := BECAUSE.match(s):
            pair = [m["a"], m["b"]]
        linked = bool(NEXT_STEP.match(s)) and i > 0
        if pair and (not steps or linked):
            steps += pair
        elif linked:
            steps = steps or [_clean(REPORT_FRAME.sub("", _clean(r.sentence(i - 1))))]
            steps.append(NEXT_STEP.sub("", s))
        elif steps:
            break
    steps = [_clean(s) for s in steps][:4]
    if len(steps) < 2 or any(len(s.split()) < 2 for s in steps):
        return None
    limit = {2: 90, 3: 70}.get(len(steps), 50)
    return (0.8 if len(steps) >= 3 else 0.7), {"type": "flow", "steps": [_shorten(s, limit) for s in steps]}


def _split_items(items: str) -> list[str]:
    parts = [p for p in re.split(r",\s+(?:and\s+|or\s+)?", items.rstrip(". ")) if p]
    if len(parts) >= 2 and (m := re.search(r"^(.+)\s+(?:and|or)\s+(.+)$", parts[-1])):
        parts[-1:] = [m[1], m[2]]
    return parts


def _list_reveal(r: Reading) -> dict | None:
    """A list of three or more short items ('On board are A, B and C.') as a headline and bullets."""
    for i in range(len(r.sents)):
        s = _clean(r.sentence(i))
        for rx in (LIST_COLON, LIST_VERB):
            m = rx.match(s)
            if not m:
                continue
            items = _split_items(m["items"])
            if 3 <= len(items) <= 5 and all(1 <= len(x.split()) <= 9 and not NOT_AN_ITEM.match(x) for x in items):
                return {"type": "text_reveal", "headline": _shorten(_clean(m["head"]), 60), "lines": [_clean(x) for x in items[:4]]}
    return None


def _statement(r: Reading, section: str) -> tuple[float, dict] | None:
    """One sentence (or its first clause) as a full-screen title card."""
    if not r.sents:
        return (0.2, {"type": "title", "title": section, "subtitle": ""}) if section.strip() else None
    first = _clean(r.sentence(0))
    if len(first) <= 110:  # the title card fits four lines, so a sentence is shown whole rather than cut
        return (0.34 if len(r.sents) == 1 else 0.22), {"type": "title", "title": first, "subtitle": ""}

    def undated_words(a: int, b: int) -> int:
        return len("".join(" " if any(mo.start <= k < mo.end for mo in r.moments) else ch for k, ch in enumerate(r.text[a:b], a)).split())

    heads = [_clean(r.text[a:b]) for a, b in _clauses(r, 0) if undated_words(a, b) >= 3]  # skip a bare "In December 1982"
    head = heads[0] if heads else ""
    return 0.2, {"type": "title", "title": section.strip() or (head if 3 <= len(head.split()) and len(head) <= 110 else _shorten(first, 110)), "subtitle": ""}


def _reveal(r: Reading, section: str) -> tuple[float, dict] | None:
    """The narration's sentences as bullet lines under a headline."""
    sents = [_clean(r.sentence(i)) for i in range(len(r.sents))]
    if not sents:
        return None
    if len(sents) >= 2 and len(sents[0]) <= 60:
        headline, lines = sents[0], sents[1:4]
    elif len(sents) >= 2:
        headline, lines = section, sents[:3]
    else:
        headline, lines = section, sents  # one sentence stays whole: its clauses make no sense as bullets ("At its peak")
    return (0.3 if len(sents) >= 2 else 0.26), {"type": "text_reveal", "headline": headline or _shorten(sents[0], 50),
                                                "lines": [_shorten(x, 190 if len(lines) == 1 else 110) for x in lines]}


def candidates(r: Reading, section: str, chrono: Chronology | None = None, index: int = 0) -> list[tuple[float, dict]]:
    """Every visual the beat supports, best first, one per scene type: (priority, spec)."""
    found: list[tuple[float, dict] | None] = []
    if q := _quote(r):
        found.append((0.9, q))
    if c := _parallel_compare(r):
        found.append((0.84, c))
    if c := _odds(r):
        found.append((0.82, c))
    if v := _versus(r):
        found.append((0.7, v))
    found += _amounts(r)
    if chrono:
        found.append(chrono.timeline(index))
    if lst := _list_reveal(r):
        found.append((0.75, lst))
    found += [_flow(r), _big_stat(r), _statement(r, section), _reveal(r, section)]
    best: dict[str, tuple[float, dict]] = {}
    for item in found:
        if item and not spec_problems(item[1]) and item[0] > best.get(item[1]["type"], (-1.0, None))[0]:
            best[item[1]["type"]] = item
    return sorted(best.values(), key=lambda c: -c[0])


def infer_visual(text: str, section_title: str) -> dict:
    """The best visual for one beat on its own (a storyboard uses plan_visuals, which also looks at the beats around it)."""
    r = read(text)
    found = candidates(r, section_title, Chronology([r]), 0)
    return found[0][1] if found else {"type": "title", "title": section_title or text[:70] or "…", "subtitle": ""}


# --------------------------------------------------------------------------- the whole storyboard
def plan_visuals(scenes: list[dict]) -> list[dict]:
    """One visual per scene. Each scene is {"text", "section", "visual"}: a visual that is given
    (chapter cards, specs from the script or the research) is kept; None is inferred from the
    text. Inferred visuals never repeat the type of the scene before them, and when the given
    ones allow it the storyboard ends up with MIN_TYPES scene types and a thumbnail hero."""
    readings = [read(sc.get("text") or "") for sc in scenes]
    chrono = Chronology(readings)
    options: list[list[tuple[float, dict]] | None] = []
    for i, sc in enumerate(scenes):
        if sc.get("visual"):
            options.append(None)
            continue
        opts = candidates(readings[i], sc.get("section") or "", chrono, i)
        options.append(opts or [(0.0, {"type": "title", "title": sc.get("section") or "…", "subtitle": ""})])
    chosen: list[dict] = []
    uses: Counter = Counter()
    for sc, opts in zip(scenes, options):
        if opts is None:
            spec = sc["visual"]
        else:
            prev = chosen[-1]["type"] if chosen else None
            ranked = sorted(opts, key=lambda c: c[0] - REUSE_PENALTY * uses[c[1]["type"]], reverse=True)
            spec = next((s for _, s in ranked if s["type"] != prev), ranked[0][1])
        chosen.append(spec)
        uses[spec["type"]] += 1
    while len({c["type"] for c in chosen}) < MIN_TYPES and _swap(chosen, options, want=None):
        pass
    if not any(c["type"] in THUMBNAIL_HEROES for c in chosen):
        _swap(chosen, options, want=set(THUMBNAIL_HEROES))
    return chosen


def _swap(chosen: list[dict], options: list, want: set | None) -> bool:
    """Swap one inferred scene to another of its candidates, losing the least priority: to a type
    the storyboard lacks (want=None), or to one of the wanted types. Never makes neighbours match."""
    counts = Counter(c["type"] for c in chosen)
    n_types = len(counts)
    best = None
    for i, opts in enumerate(options):
        if not opts:
            continue
        cur_type = chosen[i]["type"]
        if counts[cur_type] < 2 and (want is None or n_types <= MIN_TYPES):
            continue  # swapping the only scene of a type would not add variety
        cur = next((p for p, s in opts if s is chosen[i]), 0.0)
        for p, spec in opts:
            t = spec["type"]
            if (t in counts if want is None else t not in want) or t == cur_type:
                continue
            if (i > 0 and chosen[i - 1]["type"] == t) or (i + 1 < len(chosen) and chosen[i + 1]["type"] == t):
                continue
            if best is None or cur - p < best[0]:
                best = (cur - p, i, spec)
    if best is None:
        return False
    chosen[best[1]] = best[2]
    return True
