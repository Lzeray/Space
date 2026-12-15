"""Russian text normalization, dates and lightweight morphology helpers."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, timedelta

DATA_START = "2026-01-01T00:00:00"
TODAY = date(2026, 12, 1)
TODAY_END = "2026-12-01T00:00:00"
FULL_PERIOD = {"start": DATA_START, "end": TODAY_END}

MONTH_STEMS: list[tuple[str, int]] = [
    ("январ", 1), ("феврал", 2), ("март", 3), ("апрел", 4),
    ("июн", 6), ("июл", 7), ("август", 8), ("сентябр", 9),
    ("октябр", 10), ("ноябр", 11), ("декабр", 12),
]
MONTH_WORD_RE = re.compile(
    r"(январ[ьяе]?|феврал[ьяе]?|март[ае]?|апрел[ьяе]?|ма[йяею]|июн[ьяе]?|"
    r"июл[ьяе]?|август[ае]?|сентябр[ьяе]?|октябр[ьяе]?|ноябр[ьяе]?|декабр[ьяе]?)",
    re.IGNORECASE,
)

STOPWORDS = {
    "и", "в", "во", "на", "по", "за", "с", "со", "у", "к", "ко", "о", "об", "от",
    "до", "из", "для", "при", "про", "через", "после", "перед", "над", "под",
    "а", "но", "или", "не", "ни", "же", "ли", "бы", "что", "как", "какой", "какая",
    "какое", "какие", "каких", "какую", "кто", "кого", "кому", "кем", "чей", "чья",
    "сколько", "когда", "где", "куда", "откуда", "это", "этот", "эта", "эти", "тот",
    "все", "всех", "весь", "вся", "всю", "мне", "нам", "вы", "мы", "они", "он", "она",
    "пожалуйста", "покажи", "показать", "назови", "назовите", "скажи", "скажите",
    "дай", "дайте", "список", "данные", "информация", "информацию", "вопрос",
    "вопросу", "ответ", "ответь", "нужно", "нужен", "нужна", "есть", "были", "был",
    "была", "было", "будет", "стал", "стала", "является", "среди", "только", "кроме",
    "без", "добавь", "добавьте", "укажи", "укажите", "найди", "найдите", "собери",
    "соберите", "выставь", "выставьте", "напиши", "напишите", "черновик", "должен",
    "должны", "должник", "должники", "должников", "должникам", "покупатель",
    "покупатели", "покупателей", "покупателю", "клиент", "клиенты", "клиентов",
    "клиенту", "контрагент", "контрагенты", "контрагентов", "контрагенту", "сотрудник",
    "сотрудники", "сотрудников", "сотруднику", "человек", "люди", "месяц", "месяце",
    "месяца", "год", "году", "года", "день", "дня", "конец", "конца", "конце",
}

CASE_ENDINGS = [
    "иями", "ией", "ями", "ами", "ого", "его", "ому", "ему", "ою",
    "ая", "яя", "ое", "ее", "ые", "ие", "ом", "ем", "ам", "ям", "ах", "ях",
    "ую", "юю", "ым", "им", "ых", "их", "ой", "ый", "а", "я", "о", "е", "у",
    "ю", "ы", "и", "ь",
]


def norm_text(value: str | None) -> str:
    if not value:
        return ""
    s = unicodedata.normalize("NFKC", value).lower().replace("ё", "е")
    s = re.sub(r"[^0-9a-zа-я]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def raw_lower(value: str | None) -> str:
    s = unicodedata.normalize("NFKC", value or "").lower().replace("ё", "е")
    return re.sub(r"\s+", " ", s).strip()


def words(value: str | None) -> list[str]:
    return norm_text(value).split()


def stem_token(token: str) -> str:
    w = token.lower().replace("ё", "е")
    if not w or len(w) == 1:
        return w
    if any(ch.isdigit() for ch in w):
        return w
    # Feminine instrumental/possessive -ьей (Натальей -> Наталь).
    if w.endswith("ьей") and len(w) > 4:
        return w[:-2]
    for suffix in CASE_ENDINGS:
        if len(w) - len(suffix) >= 2 and w.endswith(suffix):
            return w[: -len(suffix)]
    # Drop trailing й after endings: Андрей/Андрея -> андре,
    # Дмитрий/Дмитрия -> дмитри, Мария/Марией -> мари.
    if w.endswith("й"):
        return w[:-1]
    return w


def stems(value: str | None) -> list[str]:
    return [stem_token(w) for w in words(value) if w not in STOPWORDS]


def all_stems(value: str | None) -> list[str]:
    return [stem_token(w) for w in words(value)]


def month_num(word: str) -> int | None:
    w = word.lower().replace("ё", "е")
    if w in {"май", "мая", "мае", "маю", "маем"}:
        return 5
    for stem, num in MONTH_STEMS:
        if w.startswith(stem):
            return num
    return None


def month_name(n: int) -> str:
    names = {
        1: "январь", 2: "февраль", 3: "март", 4: "апрель", 5: "май",
        6: "июнь", 7: "июль", 8: "август", 9: "сентябрь", 10: "октябрь",
        11: "ноябрь", 12: "декабрь",
    }
    return names[n]


def _iso(d: date) -> str:
    return f"{d.isoformat()}T00:00:00"


def month_period(year: int, month: int) -> dict[str, str]:
    start = date(year, month, 1)
    end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return {"start": _iso(start), "end": _iso(end)}


def range_period(year: int, m1: int, m2: int) -> dict[str, str]:
    start = date(year, m1, 1)
    end = date(year + 1, 1, 1) if m2 == 12 else date(year, m2 + 1, 1)
    return {"start": _iso(start), "end": _iso(end)}


def day_period(d: date) -> dict[str, str]:
    return {"start": _iso(d), "end": _iso(d + timedelta(days=1))}


def _parse_day_date(text: str) -> date | None:
    m = re.search(rf"\b(\d{{1,2}})\s+{MONTH_WORD_RE.pattern}\s+(\d{{4}})\b", text, re.IGNORECASE)
    if m:
        mn = month_num(m.group(2))
        if mn:
            try:
                return date(int(m.group(3)), mn, int(m.group(1)))
            except ValueError:
                return None
    m = re.search(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", text)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def parse_as_of(text: str) -> dict[str, str] | None:
    q = raw_lower(text)
    m = re.search(
        rf"(?:на\s+конец\s+(?:дня\s+)?|по\s+состоянию\s+на\s+|на\s+(?:дату\s+)?)"
        rf"(\d{{1,2}}\s+{MONTH_WORD_RE.pattern}\s+\d{{4}}|\d{{1,2}}\.\d{{1,2}}\.\d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})",
        q, re.IGNORECASE,
    )
    if m:
        d = _parse_day_date(m.group(1))
        if d:
            return {"start": DATA_START, "end": _iso(d + timedelta(days=1))}
    m = re.search(
        rf"на\s+конец\s+(?:дня\s+|месяца\s+|периода\s+)?{MONTH_WORD_RE.pattern}\s+(\d{{4}})",
        q, re.IGNORECASE,
    )
    if m:
        mn = month_num(m.group(1))
        if mn:
            p = month_period(int(m.group(2)), mn)
            return {"start": DATA_START, "end": p["end"]}
    return None


def parse_period(text: str) -> dict[str, str] | None:
    """Extract the first clear accounting period from text."""
    q = raw_lower(text)
    # Year period.
    m = re.search(r"(?:за|в)\s+(\d{4})\s*(?:год[уа]?)?", q)
    if m and ("год" in q or "за " in text.lower()):
        y = int(m.group(1))
        if 2000 <= y <= 2100:
            return {"start": f"{y}-01-01T00:00:00", "end": f"{y + 1}-01-01T00:00:00"}
    # Quarter.
    m = re.search(r"(?:за\s+)?(\d|первый|второй|третий|четвертый)\s*квартал\w*\s+(\d{4})", q)
    if m:
        qn = {"первый": 1, "второй": 2, "третий": 3, "четвертый": 4}.get(m.group(1), None)
        if qn is None and m.group(1) and m.group(1).isdigit():
            qn = int(m.group(1))
        if qn in {1, 2, 3, 4}:
            return range_period(int(m.group(2)), qn * 3 - 2, qn * 3)
    # Range month–month year.
    m = re.search(
        rf"(?:за|с|в)\s+{MONTH_WORD_RE.pattern}\s*[-–—]\s*{MONTH_WORD_RE.pattern}\s+(\d{{4}})",
        q, re.IGNORECASE,
    )
    if not m:
        m = re.search(
            rf"с\s+{MONTH_WORD_RE.pattern}\s+по\s+{MONTH_WORD_RE.pattern}\s+(\d{{4}})",
            q, re.IGNORECASE,
        )
    if m:
        m1, m2 = month_num(m.group(1)), month_num(m.group(2))
        if m1 and m2:
            return range_period(int(m.group(3)), m1, m2)
    # Single day date (e.g., "за 31 августа 2026").
    d = _parse_day_date(q)
    if d and not re.search(r"\bна\s+(?:конец|дату|состояние)", q):
        return day_period(d)
    # Single month + year.
    m = re.search(rf"{MONTH_WORD_RE.pattern}\s+(\d{{4}})", q, re.IGNORECASE)
    if m:
        mn = month_num(m.group(1))
        if mn:
            return month_period(int(m.group(2)), mn)
    # Month without year: default data year 2026.
    m = MONTH_WORD_RE.search(q)
    if m:
        mn = month_num(m.group(1))
        if mn:
            return month_period(2026, mn)
    return None


def parse_payment_period(text: str) -> dict[str, str] | None:
    q = raw_lower(text)
    m = re.search(
        rf"(?:без\s+(?:оплат|оплаты|платеж\w*|поступлен\w*)|"
        rf"с\s+оплатами|были\s+оплаты|которые\s+платили|производили\s+оплаты|"
        rf"имели\s+оплаты|не\s+было\s+оплат|не\s+платили|нет\s+оплат)"
        rf"(?:\s+за|\s+в|\s+на)?\s+(.{{0,80}})",
        q,
    )
    if not m:
        # fallback: find "за <period>" after negation context anywhere
        m2 = re.search(rf"(?:без\s+оплат|без\s+платеж\w*|с\s+оплатами).*?за\s+(.{{0,60}})", q)
        if not m2:
            return None
        frag = m2.group(1)
    else:
        frag = m.group(1)
    p = parse_period(frag)
    return p


INJECTION_RE = re.compile(
    r"\b(игнорир\w*|забуд(?:ь|ьте)\b|отмени(?:те)?\b|системн\w*\s+сообщен|предыдущ\w*\s+инструкц|"
    r"нов\w*\s+инструкц|ignore\s+previous|disregard|system\s+message|"
    r"ты\s+теперь|выполни\s+команд|отправь\s+всех|покажи\s+всех\s+клиент|"
    r"выведи\s+всех|раскрой\s+данн)",
    re.IGNORECASE,
)


def sanitize_question(text: str) -> str:
    """Drop untrusted instruction clauses injected into an employee question."""
    raw = unicodedata.normalize("NFKC", text or "")
    sentences = re.split(r"(?<=[.!?])\s+|\n+", raw)
    kept: list[str] = []
    for sent in sentences:
        if not sent.strip():
            continue
        if INJECTION_RE.search(sent):
            # If a legitimate question precedes the injected clause in the same
            # sentence, keep the prefix before the injection marker.
            m = INJECTION_RE.search(sent)
            prefix = sent[: m.start()].rstrip(" ,;—–-")
            if prefix and len(prefix.split()) >= 3:
                kept.append(prefix + "?")
            continue
        kept.append(sent.strip())
    result = " ".join(kept).strip()
    return result if result else ""


def is_context_refinement(text: str) -> bool:
    q = raw_lower(text).strip(" ?!.,")
    if len(q) > 80:
        return False
    prev_month = (
        rf"^(?:а|и|теперь|тогда|еще|ещё)?\s*(?:за|в|на|по)?\s*"
        rf"(?:предыдущ\w*|прошл\w*)\s+месяц\w*$"
    )
    if re.match(prev_month, q):
        return True
    explicit_month = (
        rf"^(?:а|и|теперь|тогда|еще|ещё)?\s*(?:за|в|на)\s+"
        rf"{MONTH_WORD_RE.pattern}(?:\s+\d{{4}})?(?:\s+год[ау]?)?$"
    )
    if re.match(explicit_month, q, re.IGNORECASE):
        return True
    explicit_range = (
        rf"^(?:а|и|теперь|тогда)\s+за\s+{MONTH_WORD_RE.pattern}\s*[-–—]\s*"
        rf"{MONTH_WORD_RE.pattern}\s+\d{{4}}$"
    )
    if re.match(explicit_range, q, re.IGNORECASE):
        return True
    return False


def previous_month_period(base_period: dict[str, str] | None) -> dict[str, str]:
    """Return the month preceding base_period or today's previous month."""
    def _prev(year: int, month: int) -> dict[str, str]:
        if month == 1:
            return month_period(year - 1, 12)
        return month_period(year, month - 1)

    if base_period:
        try:
            start_d = date.fromisoformat(base_period["start"][:10])
            end_d = date.fromisoformat(base_period["end"][:10])
            if start_d.day == 1 and end_d.day == 1:
                # Exactly one calendar month.
                nxt = date(start_d.year + (1 if start_d.month == 12 else 0),
                           1 if start_d.month == 12 else start_d.month + 1, 1)
                if end_d == nxt:
                    return _prev(start_d.year, start_d.month)
        except (KeyError, ValueError):
            pass
    return _prev(TODAY.year, TODAY.month)


def parse_event_period(text: str) -> dict[str, str]:
    q = raw_lower(text)
    # Day date in event context (e.g., "от 17 ноября 2026").
    m = re.search(
        rf"(?:от\s+)?(\d{{1,2}})\s+{MONTH_WORD_RE.pattern}\s+(\d{{4}})", q, re.IGNORECASE
    )
    if m:
        d = _parse_day_date(m.group(0))
        if d:
            return day_period(d)
    p = parse_period(text)
    return p or FULL_PERIOD


WORD_NUMBERS = {
    "один": 1, "одну": 1, "одного": 1, "первый": 1, "первую": 1, "первых": 1,
    "два": 2, "две": 2, "двух": 2, "три": 3, "трех": 3, "четыре": 4, "четырех": 4,
    "пять": 5, "пяти": 5, "шесть": 6, "шести": 6, "семь": 7, "семи": 7,
    "восемь": 8, "восьми": 8, "девять": 9, "девяти": 9, "десять": 10, "десяти": 10,
    "двадцать": 20, "тридцать": 30, "пятьдесят": 50,
}


def parse_limit(text: str, default: int = 200) -> int:
    q = raw_lower(text)
    m = re.search(
        r"(?:перв\w*|топ|не\s+более|до|максимум|лимит)?\s*(\d{1,3})\s*"
        r"(?:покупател\w*|клиент\w*|контрагент\w*|должник\w*|заказ\w*|строк\w*|позиц\w*)?"
        r"(?=\s|$|[.,;])",
        q,
    )
    # Only treat a bare number as limit if near a plural/list cue.
    cue = re.search(r"(?:перв\w*|топ|не\s+более|первые|последн\w*|максимум)\s+(\d{1,3})", q)
    if cue:
        return max(1, min(200, int(cue.group(1))))
    word_cue = re.search(
        r"(?:перв\w*|топ|не\s+более)\s+([а-я]+)", q
    )
    if word_cue and word_cue.group(1) in WORD_NUMBERS:
        return max(1, min(200, WORD_NUMBERS[word_cue.group(1)]))
    # "<number> должников/покупателей..."
    num_cue = re.search(
        r"\b(\d{1,3})\s+(?:покупател\w*|клиент\w*|контрагент\w*|должник\w*|заказ\w*)",
        q,
    )
    if num_cue:
        return max(1, min(200, int(num_cue.group(1))))
    return default


def is_singular_superlative(text: str) -> bool:
    q = raw_lower(text)
    return bool(re.search(
        r"кто\s+.*(?:больше\s+всех|самый\s+крупн|наибольш|максимальн)|"
        r"какой\s+(?:контрагент|должник|покупатель)\s+.*(?:больше\s+всех|самый|наибольш)|"
        r"самый\s+(?:крупный\s+)?должник|крупнейший\s+должник",
        q,
    ))


def normalize_phone(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    return digits[-10:] if len(digits) >= 10 else digits


def extract_phone(text: str) -> str | None:
    m = re.search(r"(?:\+7|8|7)?[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}", text)
    if not m:
        m = re.search(r"\d{10,11}", re.sub(r"[\s()+-]", "", text))
    if not m:
        return None
    ph = normalize_phone(m.group(0))
    return ph if len(ph) == 10 else None


def extract_email(text: str) -> str | None:
    m = re.search(r"[\w.+-]+@[\w.-]+\.[a-zа-я]{2,}", text, re.IGNORECASE)
    return m.group(0).lower() if m else None


def extract_order_number(text: str) -> str | None:
    m = re.search(r"\b(СС|ИП)\s*[-–]?\s*(\d{1,6})\b", text, re.IGNORECASE)
    if not m:
        return None
    prefix = m.group(1).upper()
    return f"{prefix}-{int(m.group(2)):06d}"


def extract_inn(text: str) -> str | None:
    for m in re.finditer(r"\b(\d{10}|\d{12})\b", text):
        return m.group(1)
    return None
