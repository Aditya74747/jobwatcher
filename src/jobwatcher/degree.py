"""Does a job ad accept "a comparable degree"? (owner's order, 2026-12-31)

A job outside software, AI and data is shown too when its own ad takes students or graduates of comparable subjects:
"Studium der BWL, Kommunikation oder eines vergleichbaren Studiengangs", "or a related field", "alle Studienrichtungen".
Titles never say so. quote() gives the words of the ad that do, "" if there are none. Ads that name only subjects far
from IT, business and engineering (medicine, law, teaching, construction) don't count: there "comparable" means another
of those. Read about 150 real ads before changing the words; tests/test_degree.py holds some of them.
"""

from __future__ import annotations

import html
import re
from functools import lru_cache

from .config import fold

_STUDY = re.compile(r"\b(studium\w*|studien\w*|studier\w*|student\w*|studies|study\w*|fachrichtung\w*|\w*hochschul(?!reif|bereich)\w*|universit\w*|immatrikul\w*"
                    r"|eingeschrieben\w*|enrol\w*|degree\w*|bachelor\w*|master\w*|major\w*|graduat\w*|akademisch\w*)\b")
_SAME = r"(vergleichbar|ahnlich|verwandt|artverwandt|gleichwertig)\w*"
_SAME_EN = r"(comparable|similar|related|equivalent|relevant|adjacent)"
# These say it by themselves ...
_CLEAR = re.compile(
    rf"\b{_SAME}\s+(\w+\s+){{0,2}}?(studi\w*|fachrichtung\w*|studienfach\w*|hochschulabschluss\w*)"
    r"|\b(jede|alle|beliebig)\w*\s+(studien(gang|gange|richtung|fach)\w*|fachrichtung\w*)"
    r"|\b(studien(gang|richtung|fach)|fachrichtung)\w*\s+(ist\s+|sind\s+)?(egal|offen|zweitrangig|nicht entscheidend|spielt keine)"
    r"|\b(unabhangig vo[nm]|egal,? (welche|was)\w*)\s+(\w+\s+){0,3}(studi\w*|fachrichtung\w*)"
    rf"|\b{_SAME_EN}\s+(\w+\s+){{0,2}}?(fields? of study|degree\w*|disciplin\w*|course of study|stud(y|ies) program\w*|major\w*|academic\w*)"
    r"|\b(any|all)\s+(\w+\s+)?(fields? of study|majors|degrees?|disciplines|courses? of study|academic backgrounds?)\b")
# ... and these only right after a word about studying ("experience in a similar area" is no degree).
_NEARBY = re.compile(
    rf"\b{_SAME}\s+(\w+\s+){{0,2}}?(fach|facher\w*|fachbereich\w*|fachgebiet\w*|gebiet\w*|abschluss\w*|\w*richtung\w*|disziplin\w*|bereich\w*|\w*qualifikation\w*|schwerpunkt\w*|ausbildung\w*)\b"
    rf"|\b{_SAME_EN}\s+(\w+\s+){{0,2}}?(fields?|subjects?|courses?|programs?|programmes?|areas?|qualifications?)\b"
    rf"|(\b(oder|bzw|und|or|and)\b\.?|/|,)\s*(ein\w*\s+|a\s+|in\s+|something\s+)*({_SAME}|vglb\w*|o\. ?a\.|comparable|similar|related|equivalent)(?!\w)")
# Comparable, but no studies: "oder vergleichbaren Rollen", "Python oder vergleichbare Sprache", "startup or similar environment".
_OTHER_THING = re.compile(
    r"\b((vergleichbar|ahnlich|verwandt|gleichwertig)(e|en|er|em)\s+(\w+\s+)?(rollen?|position\w*|tatigkeit\w*|aufgaben\w*|stellen?|umfeld\w*|branchen?|unternehmen|institution\w*|einrichtung\w*"
    r"|sprachen?|programmiersprachen?|software|tools?|anwendung\w*|technologien?|methoden?|system\w*|plattform\w*)"
    r"|(comparable|similar|related|equivalent)\s+((?!previous|prior|first|relevant|strong|good|basic|initial|solid)\w+\s+)?(roles?|positions?|environments?|projects?|tools?|software|compan(y|ies)|industr(y|ies)|technolog(y|ies)|languages?|platforms?|systems?))\b")
# "stay resilient and relevant", "5 years of relevant experience": only "a relevant field", "relevant degree"... mean studies.
_RELEVANT = re.compile(r"\b(relevant|adjacent)\b(?!\W+(\w+\W+){0,2}?(fields?|degrees?|disciplines?|subjects?|courses?|programs?|programmes?|areas?|qualifications?|stud(y|ies)|majors?|academic))")
_TRAINING = re.compile(r"\b\w*ausbildung\w*|\w*erfahrung\w*|\w*kenntnisse\w*|\bexperience\b")
_CONTEXT = 240

_FAR = re.compile(
    r"medizin\w*|\w+medizin|medical|medicine|pharma\w*|biolog\w*|biology|biochem\w*|biomed\w*|biotech\w*|chem(ie|ist|ical|ikant)\w*|\w+chemie|toxikolog\w*|life sciences"
    r"|jura|rechtswissenschaft\w*|law|lehramt\w*|padagog\w*|\w+padagog\w*|erziehungs\w*|soziale arbeit|sozialarbeit\w*|pflege\w*|nursing|veterinar\w*|tiermedizin"
    r"|agrar\w*|landwirt\w*|forst\w*|lebensmittel\w*|okotropholog\w*|ernahrung\w*|architekt\w*|bauingenieur\w*|bauwesen|bau|baubetrieb\w*|hochbau|tiefbau|civil engineering|stadtplanung|raumplanung"
    r"|geolog\w*|geowissenschaft\w*|theolog\w*|musik\w*|sport\w*|germanistik|anglistik|geschichte\w*|psycholog\w*|psychology|kunst\w*|fine arts|hotel\w*|gastronom\w*"
    r"|maschinenbau\w*|mechanical engineering|verfahrenstechnik\w*|versorgungstechnik\w*|gebaudetechnik\w*|energietechnik\w*|werkstoff\w*|fahrzeugtechnik\w*|aerospace\w*|luft und raumfahrt\w*")
_NEAR = re.compile(
    r"\w*informatik\w*|informatics|computer\w*|software\w*|data|daten\w*|it|mathemat\w*|statisti\w*|(?!land|forst)\w*wirtschaft\w*|wiwi|bwl|vwl|betriebswirt\w*|business|economics?|management|finance|finanz\w*|accounting|controlling"
    r"|ingenieurw\w*|engineering|techni\w*|technolog\w*|mint|stem|physik\w*|physics|elektrotechnik\w*|electrical|mechatronik\w*|marketing|kommunikation\w*|communications?|medien\w*|media|digital\w*|e commerce|logistik\w*|logistics|supply chain|design"
    r"|sozialwissenschaft\w*|social sciences")

# Work nobody studies for: such a page isn't worth a request.
_BY_HAND = re.compile(
    r"\b(verkauf|verkaufer\w*|filial\w*|kasse|kassen\w*|kassier\w*|lager\w*|kommissionier\w*|aushilf\w*|servicekraft|service crew|kellner\w*|kuche\w*|koch|reinigung\w*|fahrer\w*|kurier\w*|lieferant\w*|empfang\w*|rezeption\w*"
    r"|\w*pflege(fach|hilf|kraft|dienst)\w*|krippe\w*|kita\w*|kinder\w*|erzieh\w*|nachhilfe\w*|babysit\w*|promot(er|or)\w*|hostess\w*|ferienjob\w*|minijob\w*|nebenjob\w*|ernte\w*|umzug\w*|barista|baker\w*|warehouse\w*|store|cashier)\b")


def worth_reading(title: str) -> bool:
    return not _BY_HAND.search(fold(title))


def plain(text: str) -> str:
    """The words of a page or a feed's description."""
    text = re.sub(r"\\u00([0-9a-fA-F]{2})", lambda m: chr(int(m[1], 16)), text)       # JSON inside a script
    for _ in range(2):
        text = re.sub(r"<[^>]{0,2000}>", " ", html.unescape(text))
    return re.sub(r"(\\[nrt]|\s)+", " ", text).strip()


@lru_cache(maxsize=4096)
def _letter(ch: str) -> str:
    """One folded letter for one letter, so that places in the folded text are places in the text."""
    return (fold(ch) or " ")[0] if not ch.isspace() else " "


def _subjects(words: re.Pattern[str], text: str) -> bool:
    return any(words.fullmatch(w) for w in _tokens(text))


def _tokens(text: str) -> list[str]:
    one = re.findall(r"[a-z0-9]+", text)
    return one + [" ".join(pair) for pair in zip(one, one[1:], strict=False)]


def misread(sentence: str) -> bool:
    """True if the ad's sentence compares something else than studies: roles, tools, an apprenticeship or experience.
    Also asked about the sentences saved earlier; one that is cut off at its start ("…") may have named the studies there."""
    folded = fold(sentence)
    if (other := list(_OTHER_THING.finditer(folded))) and not re.search(rf"\b({_SAME}|{_SAME_EN})\b", folded[other[-1].end():] + folded[:other[-1].start()]):
        return True
    words = list(re.finditer(rf"\b({_SAME}|{_SAME_EN})\b|\b(any|all|jede\w*|alle\w*|beliebig\w*|egal|vglb\w*|o\. ?a)\b", folded))
    if words and all(_RELEVANT.match(folded, m.start()) for m in words):
        return True
    return not sentence.startswith("…") and bool(_TRAINING.search(folded)) and not _STUDY.search(folded)


def quote(text: str) -> str:
    """The words with which the ad accepts a comparable degree, "" if it doesn't (or only one far from IT and business)."""
    text = plain(text)
    folded = "".join(_letter(ch) for ch in text)
    for found in sorted((m for words in (_CLEAR, _NEARBY) for m in words.finditer(folded)), key=lambda m: m.start()):
        before = folded[max(0, found.start() - _CONTEXT):found.start()]
        if found.re is _NEARBY and not _STUDY.search(before):
            continue
        # The subjects stand in the same sentence. "z. B." and "(m/w/d)" don't end one.
        start = max((m.end() for m in re.finditer(r"[!?:•*]\s|(?<=[a-z]{3})\.\s", before)), default=0)
        end = found.end() + re.match(r"\w*( \w+){0,2}", folded[found.end():]).end()
        around = before[start:] + folded[found.start():end]
        if misread(around):
            continue
        if not _STUDY.search(around):
            around = before + folded[found.start():end]
        if _subjects(_FAR, around) and not _subjects(_NEAR, around):
            continue
        first = found.start() - len(before) + start      # where the sentence begins
        begin = max(found.start() - 150, first)
        said = text[begin:end].strip(" ,;.-–•*/)")
        said = said if begin == first else "… " + said.split(" ", 1)[-1]
        if not misread(said):      # asked about what is saved too, so that Store.forget_degrees never forgets it again
            return said
    return ""
