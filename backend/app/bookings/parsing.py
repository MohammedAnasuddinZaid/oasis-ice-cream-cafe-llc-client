"""Deterministic natural-language parsing for the booking flow.

No model is involved here. Dates, headcounts, language names, yes/no replies and
map links are parsed by rules so business behaviour stays predictable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from backend.app.bookings.i18n import SUPPORTED_LANGUAGES, TIME_SLOTS

_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
    "يناير": 1,
    "فبراير": 2,
    "مارس": 3,
    "أبريل": 4,
    "ابريل": 4,
    "مايو": 5,
    "يونيو": 6,
    "يوليو": 7,
    "أغسطس": 8,
    "اغسطس": 8,
    "سبتمبر": 9,
    "أكتوبر": 10,
    "اكتوبر": 10,
    "نوفمبر": 11,
    "ديسمبر": 12,
}

_WEEKDAYS = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
    "الاثنين": 0,
    "الثلاثاء": 1,
    "الأربعاء": 2,
    "الاربعاء": 2,
    "الخميس": 3,
    "الجمعة": 4,
    "السبت": 5,
    "الأحد": 6,
    "الاحد": 6,
}

_LANGUAGE_ALIASES = {
    "en": ("english", "eng", "انجليزي", "إنجليزي", "الإنجليزية", "अंग्रेज़ी", "ഇംഗ്ലീഷ്", "ஆங்கிலம்", "ইংরেজি", "ingles"),
    "ar": ("arabic", "arabi", "العربية", "عربي", "عربية", "عربى", "अरबी", "അറബിക്", "அரபு", "আরবি"),
    "ur": ("urdu", "اردو", "उर्दू", "ഉർദു", "உருது", "উর্দু"),
    "hi": ("hindi", "हिंदी", "हिन्दी", "ഹിന്ദി", "இந்தி", "হিন্দি"),
    "ml": ("malayalam", "malayali", "മലയാളം", "मलयालम", "மலையாளம்", "মালায়ালাম"),
    "ta": ("tamil", "தமிழ்", "तमिल", "തമിഴ്", "তামিল"),
    "bn": ("bengali", "bangla", "বাংলা", "बांग्ला", "বাংলাদেশি", "ബംഗാളി", "பெங்காலி"),
    "tl": ("tagalog", "filipino", "pilipino", "ᜏᏱ"),
}

_YES_WORDS = (
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "okey", "confirm", "confirmed",
    "correct", "right", "exactly", "go ahead", "please do", "book it", "sounds good",
    "نعم", "أجل", "ايوه", "أيوه", "تمام", "موافق", "صح", "اكيد", "أكيد",
    "ہاں", "جی ہاں", "جی", "ٹھیک", "بالکل", "درست",
    "हाँ", "हां", "जी", "ठीक", "बिल्कुल", "सही",
    "അതെ", "ശരി", "ഉവ്വ്", "കൊള്ളാം",
    "ஆம்", "சரி", "ஆமாம்", "சரியே",
    "হ্যাঁ", "হ্যা", "ঠিক", "অবশ্যই",
    "oo", "opo", "sige", "tama", "ayos", "oo nga",
)

_NO_WORDS = (
    "no", "nope", "nah", "not", "don't", "dont", "do not", "cancel", "stop", "wrong",
    "incorrect", "not right", "not correct", "لا", "ليس", "غير", "مش", "مش صح", "الغاء", "إلغاء",
    "نہیں", "نہی", "غلط", "منسوخ",
    "नहीं", "नही", "गलत", "रद्द",
    "ഇല്ല", "അല്ല", "തെറ്റ്", "റദ്ദാക്കുക",
    "இல்லை", "இல்ல", "தவறு", "ரத்து",
    "না", "নয়", "ভুল", "বাতিল",
    "hindi", "ayaw", "mali", "hindi tama", "kanselahin",
)

_CANCEL_WORDS = (
    "cancel", "cancellation", "cancel booking", "call it off", "don't want it",
    "إلغاء", "الغاء", "ألغ", "الغي", "منسوخ", "منسوخی", "रद्द", "रद्द कर", "റദ്ദാക്ക",
    "റദ്ദാക്കുക", "ரத்து", "ரத்து செய்", "বাতিল", "বাতিল করুন", "kanselahin", "cancel na",
)

_RESCHEDULE_WORDS = (
    "reschedule", "change date", "change the date", "different date", "another date",
    "new date", "change time", "different time", "move it", "postpone",
    "don't want this date", "dont want this date", "not this date", "not this day",
    "تغيير", "تغيير التاريخ", "تاريخ آخر", "تاريخ اخر", "بدل", "مش هذا التاريخ",
    "تبدیل", "تاریخ بدل", "دوسری تاریخ", "یہ تاریخ نہیں",
    "बदल", "तारीख बदल", "दूसरी तारीख", "यह तारीख नहीं",
    "മാറ്റ", "തീയതി മാറ്റ", "മറ്റൊരു തീയതി",
    "மாற்ற", "தேதி மாற்ற", "வேறு தேதி",
    "পরিবর্তন", "তারিখ বদল", "অন্য তারিখ",
    "palitan", "ibang petsa", "baguhin ang petsa",
)

_NEW_BOOKING_WORDS = (
    "new booking", "another booking", "book another", "book again", "another van",
    "new request", "start over", "start again", "book a van", "i want to book",
    "حجز جديد", "احجز مرة أخرى", "فان آخر", "نئی بکنگ", "دوبارہ بک", "नई बुकिंग", "फिर से बुक",
    "പുതിയ ബുക്കിംഗ്", "വീണ്ടും ബുക്ക്", "புதிய புக்கிங்", "மீண்டும் புக்", "নতুন বুকিং", "আবার বুক",
    "bagong booking", "mag-book muli",
)

_QUESTION_STARTS = (
    "what", "where", "when", "why", "how", "who", "which", "do you", "does",
    "can you", "could you", "is there", "are you", "will you", "tell me",
    "price", "cost", "how much", "menu", "flavour", "flavor", "open", "closed",
    "contact", "phone", "email", "address", "deliver", "delivery", "coverage",
    "ما", "ماذا", "أين", "اين", "متى", "كيف", "لماذا", "هل", "كم",
    "کیا", "کہاں", "کب", "کیسے", "کتنا", "قیمت",
    "क्या", "कहाँ", "कब", "कैसे", "कितना", "कीमत",
    "എന്ത", "എവിടെ", "എപ്പോൾ", "എങ്ങനെ", "എത്ര", "വില",
    "என்ன", "எங்கே", "எப்போது", "எப்படி", "எவ்வளவு", "விலை",
    "কী", "কি", "কোথায়", "কখন", "কীভাবে", "কত", "দাম",
    "ano", "saan", "kailan", "paano", "magkano", "meron",
)

_NAME_PREFIXES = (
    r"my name is", r"my name's", r"i am", r"i'm", r"im", r"this is", r"call me",
    r"it's", r"its", r"name is",
    r"اسمي", r"أنا", r"انا", r"معك",
    r"میرا نام", r"میں", r"میرا",
    r"मेरा नाम", r"मैं", r"मैं हूँ",
    r"എന്റെ പേര്", r"ഞാൻ",
    r"என் பெயர்", r"நான்",
    r"আমার নাম", r"আমি",
    r"ang pangalan ko ay", r"ako si", r"pangalan ko",
)

_STOP_NAMES = {
    "yes", "no", "ok", "okay", "hi", "hello", "hey", "sure", "thanks", "thank you",
    "cancel", "book", "booking", "van", "ice", "cream", "help", "please", "maybe",
    "نعم", "لا", "شكرا", "شكراً", "مرحبا", "ہاں", "نہیں", "شکریہ", "हाँ", "नहीं", "धन्यवाद",
}


@dataclass(frozen=True)
class DateResult:
    value: str | None
    reason: str = "ok"


@dataclass(frozen=True)
class LocationInput:
    lat: float | None = None
    lng: float | None = None
    maps_url: str | None = None
    text: str = ""

    @property
    def has_coordinates(self) -> bool:
        return self.lat is not None and self.lng is not None


def normalize_digits(text: str) -> str:
    return (text or "").translate(_AR_DIGITS)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z\u0600-\u06FF\u0900-\u097F\u0B80-\u0BFF\u0980-\u09FF]+", text)


def detect_language(text: str) -> str | None:
    raw = (text or "").strip().lower()
    if not raw:
        return None
    stripped = normalize_digits(raw).strip().strip(".!")
    if stripped in {"1", "2", "3", "4", "5", "6", "7", "8"}:
        return SUPPORTED_LANGUAGES[int(stripped) - 1]
    # Prefer the longest alias so "malayalam" is not shadowed by another token.
    matches: list[tuple[int, str]] = []
    for code, aliases in _LANGUAGE_ALIASES.items():
        for alias in aliases:
            if alias in raw:
                matches.append((len(alias), code))
    return max(matches)[1] if matches else None


def is_greeting(text: str) -> bool:
    raw = (text or "").strip().lower()
    if not raw:
        return False
    greetings = (
        "hi", "hii", "hello", "helo", "hey", "salam", "assalam", "asalam", "salaam",
        "good morning", "good afternoon", "good evening", "namaste", "namaskar",
        "vanakkam", "kumusta", "kamusta", "marhaba", "ahlan", "مرحبا", "السلام",
        "أهلا", "اهلا", "سلام", "السلام عليكم", "ہیلو", "سلام", "नमस्ते", "नमस्कार",
        "നമസ്കാരം", "ഹലോ", "வணக்கம்", "হ্যালো", "নমস্কার", "কেমন আছেন",
    )
    return any(raw == word or raw.startswith(word + " ") for word in greetings)


def is_yes(text: str) -> bool:
    raw = " ".join(normalize_digits(text or "").lower().split())
    if not raw:
        return False
    if raw in _YES_WORDS:
        return True
    tokens = set(_words(raw))
    return bool(
        tokens
        & {
            "yes",
            "yeah",
            "yep",
            "sure",
            "confirm",
            "correct",
            "نعم",
            "ہاں",
            "हाँ",
            "हां",
            "അതെ",
            "ஆம்",
            "হ্যাঁ",
            "oo",
            "opo",
            "sige",
        }
    )


def is_no(text: str) -> bool:
    raw = " ".join(normalize_digits(text or "").lower().split())
    if not raw:
        return False
    if raw in _NO_WORDS:
        return True
    # "no" must stand alone; "not" is often part of a sentence.
    if re.search(r"\b(no|nope|nah)\b", raw):
        return True
    tokens = set(_words(raw))
    return bool(tokens & {"لا", "نہیں", "नहीं", "नही", "ഇല്ല", "இல்லை", "না", "hindi", "ayaw"})


def wants_cancel(text: str) -> bool:
    raw = (text or "").lower()
    return any(word in raw for word in _CANCEL_WORDS)


def wants_reschedule(text: str) -> bool:
    raw = (text or "").lower()
    return any(word in raw for word in _RESCHEDULE_WORDS)


def wants_new_booking(text: str) -> bool:
    raw = (text or "").lower()
    return any(word in raw for word in _NEW_BOOKING_WORDS)


def asks_question(text: str) -> bool:
    raw = (text or "").strip().lower()
    if "?" in raw or "؟" in raw:
        return True
    return any(raw.startswith(word) for word in _QUESTION_STARTS)


def asks_booking_status(text: str) -> bool:
    raw = (text or "").lower()
    phrases = (
        "my booking", "booking status", "is my booking", "where is my driver",
        "driver confirmed", "any update", "status of", "confirmed yet",
        "حجزي", "حجزى", "حالة الحجز", "ميري بکنگ", "بکنگ کی حالت",
        "मेरी बुकिंग", "बुकिंग की स्थिति", "എന്റെ ബുക്കിംഗ്", "ബുക്കിംഗ് സ്റ്റാറ്റസ്",
        "என் புக்கிங்", "புக்கிங் நிலை", "আমার বুকিং", "বুকিংয়ের অবস্থা",
        "booking ko", "status ng booking",
    )
    return any(phrase in raw for phrase in phrases)


_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "सात": 7,
    "आठ": 8, "नौ": 9, "दस": 10, "बीस": 20, "तीस": 30, "चालीस": 40, "पचास": 50,
    "واحد": 1, "اثنان": 2, "ثلاثة": 3, "أربعة": 4, "خمسة": 5, "عشرة": 10, "عشرون": 20,
    "ایک": 1, "دو": 2, "تین": 3, "چار": 4, "پانچ": 5, "دس": 10, "بیس": 20,
    "ഒന്ന്": 1, "രണ്ട്": 2, "മൂന്ന്": 3, "നാല്": 4, "അഞ്ച്": 5, "പത്ത്": 10, "ഇരുപത്": 20,
    "ஒன்று": 1, "இரண்டு": 2, "மூன்று": 3, "நான்கு": 4, "ஐந்து": 5, "பத்து": 10, "இருபது": 20,
    "এক": 1, "দুই": 2, "তিন": 3, "চার": 4, "পাঁচ": 5, "দশ": 10, "বিশ": 20,
    "isa": 1, "dalawa": 2, "tatlo": 3, "apat": 4, "lima": 5, "sampu": 10, "dalawampu": 20,
}


def parse_headcount(text: str) -> int | None:
    raw = normalize_digits(text or "")
    if not raw:
        return None
    # Text that is just a number is almost always the answer to "how many?".
    if re.fullmatch(r"\s*(\d{1,4})\s*", raw):
        value = int(raw.strip())
        return value if 1 <= value <= 1000 else None

    people = (
        r"(?:people|persons?|pax|guests?|adults?|kids?|children|members?|of us|"
        r"لوگ|أشخاص|افراد|شخص|व्यक्ति|लोग|मेहमान|ആളുകൾ|അതിഥികൾ|பேர்|விருந்தினர்|জন|অতিথি|tao|katao)"
    )
    patterns = (
        rf"(?:for|around|about|approximately|approx\.?|nearly|we are|we're|we have|with)\s+(\d{{1,4}})\s*{people}?",
        rf"(\d{{1,4}})\s*{people}",
        r"(\d{1,4})\s*(?:of us|people|pax|guests?)",
    )
    for pattern in patterns:
        match = re.search(pattern, raw, flags=re.IGNORECASE)
        if match:
            value = int(match.group(1))
            if 1 <= value <= 1000:
                return value

    lowered = raw.lower()
    for word, value in _NUMBER_WORDS.items():
        if re.search(rf"\b{re.escape(word)}\b", lowered):
            confirmation_terms = (
                "people",
                "person",
                "guest",
                "pax",
                "us",
                "for",
                "لوگ",
                "افراد",
                "लोग",
                "मेहमान",
                "ആളുകൾ",
                "பேர்",
                "জন",
                "tao",
            )
            if any(term in lowered for term in confirmation_terms):
                return value
    return None


def parse_date(text: str, today: date) -> str | None:
    return parse_date_detail(text, today).value


def parse_date_detail(text: str, today: date) -> DateResult:
    raw = " ".join(normalize_digits(text or "").lower().split())
    if not raw:
        return DateResult(None, "unreadable")

    lowered = raw.lower()
    tomorrow_markers = (
        "tomorrow",
        "غدا",
        "غداً",
        "کل",
        "कल",
        "നാളെ",
        "நாளை",
        "আগামীকাল",
        "bukas",
    )
    if "day after tomorrow" in lowered:
        return _bounded(today + timedelta(days=2), today)
    if any(marker in lowered for marker in tomorrow_markers):
        return _bounded(today + timedelta(days=1), today)
    today_markers = (
        r"\btoday\b",
        "اليوم",
        "آج",
        "आज",
        "ഇന്ന്",
        "இன்று",
        "আজ",
        "ngayon",
    )
    if re.search(r"\btoday\b", lowered) or any(m in lowered for m in today_markers):
        return _bounded(today, today)
    if re.search(r"\bnext week\b", lowered):
        return _bounded(today + timedelta(days=7), today)

    for name, weekday in _WEEKDAYS.items():
        if re.search(rf"\b{re.escape(name)}\b", lowered):
            delta = (weekday - today.weekday()) % 7
            return _bounded(today + timedelta(days=delta or 7), today)

    iso = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", lowered)
    if iso:
        return _make_date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)), today)

    slash = re.search(r"\b(\d{1,2})[/.\-](\d{1,2})(?:[/.\-](\d{2,4}))?\b", lowered)
    if slash:
        first, second = int(slash.group(1)), int(slash.group(2))
        year_group = slash.group(3)
        if year_group:
            year = int(year_group)
            if year < 100:
                year += 2000
            # UAE convention is day/month; flip only when that is the only valid reading.
            if first <= 12 and second > 12:
                return _make_date(year, first, second, today)
            return _make_date(year, second, first, today)
        # No year: prefer day/month.
        if first <= 12 and second > 12:
            day, month = second, first
        else:
            day, month = first, second
        return _make_date(today.year, month, day, today, roll_forward=True)

    # 25 December / December 25 / 25 Dec
    for name, month in _MONTHS.items():
        if re.search(rf"\b{re.escape(name)}\b", lowered):
            day_match = re.search(r"\b(\d{1,2})\b", lowered)
            if day_match:
                return _make_date(today.year, month, int(day_match.group(1)), today, roll_forward=True)
            day_first = re.search(rf"\b(\d{{1,2}})\s+{re.escape(name)}\b", lowered)
            if day_first:
                return _make_date(today.year, month, int(day_first.group(1)), today, roll_forward=True)

    # A bare day of month ("the 25th") is too ambiguous to accept.
    return DateResult(None, "unreadable")


def _make_date(
    year: int, month: int, day: int, today: date, *, roll_forward: bool = False
) -> DateResult:
    try:
        parsed = date(year, month, day)
    except ValueError:
        return DateResult(None, "unreadable")
    if roll_forward and parsed < today:
        try:
            parsed = date(year + 1, month, day)
        except ValueError:
            return DateResult(None, "unreadable")
    return _bounded(parsed, today)


def _bounded(parsed: date, today: date) -> DateResult:
    if parsed < today:
        return DateResult(None, "past")
    if parsed > today + timedelta(days=365):
        return DateResult(None, "too_far")
    return DateResult(parsed.isoformat(), "ok")


_HOUR_BLOCK = {
    10: "10:00-12:00",
    11: "10:00-12:00",
    12: "12:00-14:00",
    13: "12:00-14:00",
    14: "14:00-16:00",
    15: "14:00-16:00",
    16: "16:00-18:00",
    17: "16:00-18:00",
    18: "18:00-20:00",
    19: "18:00-20:00",
    20: "20:00-22:00",
    21: "20:00-22:00",
    22: "20:00-22:00",
}

_TIME_WORDS = {
    "morning": "10:00-12:00",
    "breakfast": "10:00-12:00",
    "midday": "12:00-14:00",
    "noon": "12:00-14:00",
    "lunch": "12:00-14:00",
    "afternoon": "14:00-16:00",
    "late afternoon": "16:00-18:00",
    "evening": "18:00-20:00",
    "tonight": "20:00-22:00",
    "night": "20:00-22:00",
    "صباح": "10:00-12:00",
    "صباحا": "10:00-12:00",
    "ظهر": "12:00-14:00",
    "ظهرا": "12:00-14:00",
    "بعد الظهر": "14:00-16:00",
    "مساء": "18:00-20:00",
    "مساءا": "18:00-20:00",
    "ليل": "20:00-22:00",
    "ليلا": "20:00-22:00",
    "صبح": "10:00-12:00",
    "دوپہر": "12:00-14:00",
    "شام": "18:00-20:00",
    "رات": "20:00-22:00",
    "सुबह": "10:00-12:00",
    "दोपहर": "12:00-14:00",
    "शाम": "18:00-20:00",
    "रात": "20:00-22:00",
    "രാവിലെ": "10:00-12:00",
    "ഉച്ച": "12:00-14:00",
    "വൈകുന്നേരം": "18:00-20:00",
    "രാത്രി": "20:00-22:00",
    "காலை": "10:00-12:00",
    "மதியம்": "12:00-14:00",
    "மாலை": "18:00-20:00",
    "இரவு": "20:00-22:00",
    "সকাল": "10:00-12:00",
    "দুপুর": "12:00-14:00",
    "সন্ধ্যা": "18:00-20:00",
    "রাত": "20:00-22:00",
    "umaga": "10:00-12:00",
    "tanghali": "12:00-14:00",
    "hapon": "14:00-16:00",
    "gabi": "18:00-20:00",
}


def parse_time_slot(text: str) -> str | None:
    raw = " ".join(normalize_digits(text or "").lower().split())
    if not raw:
        return None
    for slot in TIME_SLOTS:
        start, end = slot.split("-")
        if slot in raw or f"{start}-{end}" in raw or f"{start} to {end}" in raw:
            return slot
        start_hour = int(start.split(":")[0])
        end_hour = int(end.split(":")[0])
        if f"{start_hour} to {end_hour}" in raw or f"{start_hour}-{end_hour}" in raw:
            return slot

    for phrase, slot in sorted(_TIME_WORDS.items(), key=lambda item: len(item[0]), reverse=True):
        if phrase in raw:
            return slot

    match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?\b", raw)
    if match:
        hour = int(match.group(1))
        marker = (match.group(3) or "").replace(".", "")
        if marker == "pm" and hour < 12:
            hour += 12
        elif marker == "am" and hour == 12:
            hour = 0
        elif not marker and hour < 10:
            # "7" is ambiguous without am/pm; do not silently book the wrong time.
            return None
        if hour in _HOUR_BLOCK:
            return _HOUR_BLOCK[hour]
    return None


_MAPS_HOSTS = (
    "google.com/maps",
    "maps.google.com",
    "goo.gl/maps",
    "maps.app.goo.gl",
    "google.ae/maps",
    "maps.app.goo.gle",
)


def parse_location_input(text: str) -> LocationInput:
    raw = (text or "").strip()
    url_match = re.search(r"https?://[^\s]+", raw)
    maps_url = url_match.group(0).rstrip(").,") if url_match else None
    if maps_url and not any(host in maps_url.lower() for host in _MAPS_HOSTS):
        maps_url = None

    lat: float | None = None
    lng: float | None = None
    if maps_url:
        at = re.search(r"@(-?\d{1,3}\.\d+),(-?\d{1,3}\.\d+)", maps_url)
        data = re.search(r"!3d(-?\d{1,3}\.\d+)!4d(-?\d{1,3}\.\d+)", maps_url)
        query = re.search(r"[?&](?:q|ll|query|center)=(-?\d{1,3}\.\d+),(-?\d{1,3}\.\d+)", maps_url)
        for match in (at, data, query):
            if match:
                lat, lng = float(match.group(1)), float(match.group(2))
                break
    if lat is None:
        plain = re.search(r"(-?\d{1,3}\.\d{4,})\s*[, ]\s*(-?\d{1,3}\.\d{4,})", raw)
        if plain:
            lat, lng = float(plain.group(1)), float(plain.group(2))

    address = raw
    if maps_url:
        address = raw.replace(maps_url, " ").strip()
    return LocationInput(lat=lat, lng=lng, maps_url=maps_url, text=" ".join(address.split()))


def parse_name(text: str) -> str | None:
    raw = " ".join((text or "").strip().split())
    if not raw:
        return None
    lowered = raw.lower()
    if asks_question(raw) or is_yes(raw) or is_no(raw) or wants_cancel(raw):
        return None
    for prefix in _NAME_PREFIXES:
        lowered = re.sub(rf"^{prefix}\s+", "", lowered, flags=re.IGNORECASE)
    raw = lowered if len(lowered) < len(raw) else raw
    # Translate common punctuation, then keep letters, spaces, apostrophes and hyphens.
    cleaned = re.sub(r"[^\w\s'’\-]", "", raw, flags=re.UNICODE)
    cleaned = " ".join(cleaned.replace("_", " ").split())
    if not cleaned or len(cleaned) < 2 or len(cleaned) > 60:
        return None
    if any(char.isdigit() for char in cleaned):
        return None
    words = cleaned.split()
    if len(words) > 4 or cleaned.lower() in _STOP_NAMES:
        return None
    if not re.search(r"[^\W\d_]", cleaned, flags=re.UNICODE):
        return None
    if any(term in cleaned.lower().split() for term in ("people", "guests", "booking", "van", "address")):
        return None
    return " ".join(word[:1].upper() + word[1:] if word.isascii() else word for word in words)


def clean_address(text: str) -> str | None:
    raw = (text or "").strip()
    location = parse_location_input(raw)
    candidate = location.text or raw
    candidate = " ".join(candidate.split()).strip(" .,-")
    if len(candidate) < 4:
        return None
    if is_yes(candidate) or is_no(candidate) or wants_cancel(candidate):
        return None
    return candidate[:500]
