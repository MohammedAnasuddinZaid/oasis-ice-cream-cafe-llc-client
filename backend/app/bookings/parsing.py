"""Deterministic natural-language parsing for the booking flow.

No model is involved here. Dates, headcounts, language names, yes/no replies and
map links are parsed by rules so business behaviour stays predictable.
"""

from __future__ import annotations

import difflib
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

# Words that signal "I want to alter what we already agreed", not a fresh answer.
_CHANGE_WORDS = (
    "change", "update", "edit", "modify", "correct", "fix", "instead",
    "actually", "on second thought", "second thought", "rather", "make it",
    "make that", "move it", "move to", "shift", "swap", "switch", "different",
    "another", "not right", "wrong", "mistake", "wait", "sorry", "rethink",
    "reschedule", "postpone", "let's do", "lets do", "can we do", "could we do",
    "how about",
    # Arabic / Urdu / Hindi / Malayalam / Tamil / Bengali / Tagalog
    "تغيير", "غير", "بدل", "تعديل", "خطأ", "غلط",
    "تبدیل", "بدلیں", "غلطی",
    "बदल", "बदलो", "बदलें", "गलत", "सुधार",
    "മാറ്റ", "തിരുത്ത", "മാറ്റൂ",
    "மாற்ற", "திருத்த", "மாற்று",
    "পরিবর্তন", "বদল", "ভুল", "সংশোধন",
    "palitan", "baguhin", "mali", "ayusin",
)

# A request to speak to a real person. Kept to unambiguous phrases so ordinary
# questions ("can someone come early?") are not misread as an escalation.
_HUMAN_PHRASES = (
    "real person", "real human", "actual person", "human being", "a human",
    "speak to a human", "talk to a human", "speak to a person", "talk to a person",
    "speak to someone", "talk to someone", "speak with someone", "talk with someone",
    "customer service", "customer support", "speak to your team", "talk to your team",
    "speak to the team", "talk to the team", "speak to a manager", "talk to a manager",
    "someone real",
    "شخص حقيقي", "موظف", "مندوب", "خدمة العملاء",
    "اصل آدمی", "انسان سے بات", "نمائندہ",
    "असली इंसान", "इंसान से बात", "प्रतिनिधि",
    "യഥാർത്ഥ മനുഷ്യൻ", "മനുഷ്യനോട് സംസാര",
    "உண்மையான மனிதர்", "மனிதரிடம் பேச",
    "আসল মানুষ", "মানুষের সাথে কথা",
    "tunay na tao", "kausapin ang tao",
)

# Which part of the booking a sentence is talking about (checked in this order).
_FIELD_WORDS = {
    "name": ("name", "call me", "اسم", "نام", "नाम", "പേര", "பெயர்", "নাম", "pangalan"),
    "location": (
        "location", "address", "place", "venue", "villa", "house", "area", "pin",
        "map", "موقع", "عنوان", "پتہ", "पता", "വിലാസ", "முகவரி", "ঠিকানা", "lugar",
    ),
    "headcount": (
        "guest", "guests", "people", "person", "pax", "headcount", "how many",
        "عدد", "ضيوف", "اشخاص", "لوگ", "مہمان", "लोग", "അതിഥ", "ஆள்",
        "விருந்தினர்", "অতিথি", "tao",
    ),
    "date": ("date", "day", "تاريخ", "تاریخ", "തീയതി", "தேதி", "তারিখ", "petsa"),
    "time": ("time", "slot", "hour", "وقت", "समय", "സമയ", "நேர", "সময়", "oras"),
}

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

_CALL_ME_IDIOMS = (
    r"call\s+me", r"they\s+call\s+me", r"you\s+can\s+call\s+me", r"you\s+may\s+call\s+me",
    r"you\s+could\s+call\s+me", r"you\s+should\s+call\s+me", r"you\s+will\s+call\s+me",
    r"people\s+call\s+me", r"everyone\s+call\s+me", r"anyone\s+call\s+me",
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


def wants_change(text: str) -> bool:
    """True when the customer is asking to alter something already discussed."""
    raw = (text or "").lower()
    return any(word in raw for word in _CHANGE_WORDS)


# "Thanks", "ok, perfect", "bye" and their multilingual equivalents are social
# glue, not booking data. They must never be read as an address or a change.
_ACK_STRONG = {
    # English / conversational
    "thanks", "thank", "thankyou", "thanku", "thx", "ty", "cheers", "bye", "goodbye",
    "perfect", "great", "awesome", "amazing", "wonderful", "brilliant", "excellent",
    "fantastic", "lovely", "super", "appreciate", "appreciated", "welcome",
    "ok", "okay", "okey", "alright", "fine",
    # Arabic
    "شكرا", "شكراً", "مشكور", "مشكورة", "العافية", "يعطيك", "جزاك", "خير", "تمام",
    "مع", "السلامة", "باي", "وداعا", "تحياتي",
    # Urdu
    "شکریہ", "شکریا", "شکر", "ٹھیک", "خدا", "حافظ", "الوداع", "محبت",
    # Hindi
    "धन्यवाद", "शुक्रिया", "ठीक", "अलविदा", "मिलते", "फिर",
    # Malayalam
    "നന്ദി", "ശരി", "കാണാം", "ബൈ", "വീണ്ടും",
    # Tamil
    "நன்றி", "சரி", "பார்க்கலாம்", "பை", "மீண்டும்",
    # Bengali
    "ধন্যবাদ", "শুক্রিয়া", "ঠিক", "বিদায়", "আবার", "দেখা",
    # Tagalog
    "salamat", "sige", "ayos", "paalam", "ingat", "mabuti",
}

_ACK_FILLER = {
    "a", "all", "and", "aw", "aww", "be", "bless", "bro", "care", "cool", "d", "day",
    "dear", "evening", "for", "friend", "god", "good", "guys", "had", "has", "have",
    "hope", "inshallah", "alhamdulillah", "mashallah", "is", "it", "kind", "later", "ll",
    "lot", "lots", "love", "m", "madam", "maam", "mate", "morning", "much", "my", "nice",
    "night", "no", "nope", "of", "oh", "ohh", "ooh", "ah", "ahh", "re", "regards", "right",
    "s", "see", "sir", "so", "soon", "sound", "sounds", "sure", "sweet", "t", "take",
    "team", "that", "the", "then", "this", "to", "too", "u", "ve", "very", "was",
    "weekend", "well", "with", "you", "your", "yeah", "yep", "yes",
    "یہ", "بہت", "لك", "لكم", "جزيلا", "جدا", "کا", "کی",
}


def is_social_acknowledgement(text: str) -> bool:
    """True for a short thank-you/goodbye/acknowledgement with no booking data.

    Deliberately conservative: any digit, question mark or a word outside the
    small acknowledgement vocabulary keeps the message in the normal flow.
    """
    raw = " ".join((text or "").strip().lower().split())
    if not raw or re.search(r"\d", raw):
        return False
    if "?" in raw or "؟" in raw:
        return False
    # Split on whitespace, then strip only surrounding punctuation. A \w+ split
    # would break Indic scripts at their combining marks ("धन्यवाद").
    tokens = [
        token.strip(".,!;:\"'()[]{}…،؟।")
        for token in raw.split()
    ]
    tokens = [token for token in tokens if token]
    if not tokens or len(tokens) > 8:
        return False
    if not any(token in _ACK_STRONG for token in tokens):
        return False
    return all(token in _ACK_STRONG or token in _ACK_FILLER for token in tokens)


# Asking us to send/send-again the request is a real status action, not an
# unanswered question for the AI fallback.
_RESEND_PHRASES = (
    "send the request again", "send request again", "send it again", "send again",
    "resend", "re-send", "send the request", "send my request", "send the booking again",
    "send booking again", "send the details again", "send details again", "forward it again",
    "forward the request", "repeat the request", "share it again", "send confirmation again",
    "request again", "send the message again", "send to the driver again",
    "أرسل الطلب مرة أخرى", "أعد إرسال", "ارسل الطلب مرة اخرى", "ابعث الطلب مرة أخرى",
    "دوبارہ بھیج", "دوبارہ ارسال", "دوبارہ بھیجو",
    "फिर से भेज", "दोबारा भेज", "फिर भेज",
    "വീണ്ടും അയക്ക", "വീണ്ടും അയയ്ക്ക",
    "மீண்டும் அனுப்ப", "மறுபடியும் அனுப்ப",
    "আবার পাঠ", "পুনরায় পাঠ",
    "ipadala muli", "muling ipadala", "ipadala ulit",
)


def wants_resend(text: str) -> bool:
    """True when the customer asks us to send the request again."""
    raw = (text or "").lower()
    return any(phrase in raw for phrase in _RESEND_PHRASES)


def wants_human(text: str) -> bool:
    """True when the customer asks for a real person, in any supported language."""
    raw = (text or "").lower()
    if any(phrase in raw for phrase in _HUMAN_PHRASES):
        return True
    # "can I speak to an agent / a manager?" — needs the request verb so ordinary
    # uses of "staff" or "manager" don't trigger an escalation.
    return bool(
        re.search(
            r"\b(?:speak|talk|chat|connect|call)\b[^.?!]*\b"
            r"(?:human|agent|representative|manager|person|someone|staff)\b",
            raw,
        )
    )


def change_target(text: str) -> str | None:
    """Which booking field a correction is about, if the wording names one."""
    raw = (text or "").lower()
    for field, words in _FIELD_WORDS.items():
        if any(word in raw for word in words):
            return field
    return None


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
    raw = " ".join(normalize_digits(text or "").split())
    if not raw:
        return None

    # A bare number is almost always the answer to "how many?".
    if re.fullmatch(r"\d{1,4}", raw):
        value = int(raw)
        return value if 1 <= value <= 1000 else None

    people = (
        r"(?:people|persons?|pax|guests?|adults?|kids?|children|members?|of us|"
        r"لوگ|أشخاص|افراد|شخص|व्यक्ति|लोग|मेहमान|ആളുകൾ|അതിഥികൾ|பேர்|விருந்தினர்|জন|অতিথি|tao|katao)"
    )
    people_present = bool(re.search(people, raw, flags=re.IGNORECASE))

    def _valid_number(match: re.Match[str]) -> int | None:
        # "8pm", "8:30" and "25 December 2026" are not headcounts.
        value = int(match.group(1))
        tail = raw[match.end() : match.end() + 5].lower()
        if re.match(r"\s*(?:am|pm|a\.m|p\.m|:)", tail):
            return None
        return value if 1 <= value <= 1000 else None

    if people_present:
        for match in re.finditer(r"\b(\d{1,4})\b", raw):
            count = _valid_number(match)
            if count is not None:
                return count

    # "we'll be 40", "party of 12", "make it 30", "can we do 7", "40 now".
    loose = re.search(
        r"(?:we(?:'ll| will| are| have)?(?:\s+(?:be|have|get))?|there (?:will be|are)|"
        r"party of|group of|make it|make that|it'?s|its|"
        r"can we do|could we do|shall we do|let'?s do|we'?ll do|we will do|"
        r"around|about|approximately|approx\.?)\s+"
        r"(\d{1,4})\b(?!\s*(?:am|pm|a\.m|p\.m|:))",
        raw,
        flags=re.IGNORECASE,
    )
    if loose:
        value = int(loose.group(1))
        if 1 <= value <= 1000:
            return value

    # "7 instead", "12 then" — a replacement count with no keyword in front.
    instead = re.search(r"\b(\d{1,4})\b\s+(?:instead|then)\b", raw, flags=re.IGNORECASE)
    if instead:
        value = int(instead.group(1))
        if 1 <= value <= 1000:
            return value

    total = re.search(r"\b(\d{1,4})\s*(?:now|in total|total)\b", raw, flags=re.IGNORECASE)
    if total:
        value = int(total.group(1))
        if 1 <= value <= 1000:
            return value

    lowered = raw.lower()
    for word, value in _NUMBER_WORDS.items():
        if re.search(rf"\b{re.escape(word)}\b", lowered):
            if people_present or re.search(
                r"(?:we(?:'ll| will| are| have)?(?:\s+(?:be|have|get))?|make it|make that|party of|group of)\s+"
                + re.escape(word)
                + r"\b",
                lowered,
            ):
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

    # 25 December / December 25 / 25 Dec (and tolerant of a small typo).
    month_num: int | None = None
    for name, month_value in _MONTHS.items():
        if re.search(rf"\b{re.escape(name)}\b", lowered):
            month_num = month_value
            break
    if month_num is None:
        month_num = _fuzzy_month(lowered)
    if month_num is not None:
        day_match = re.search(r"\b(\d{1,2})\b", lowered)
        if day_match:
            year_match = re.search(r"\b(19\d{2}|20\d{2})\b", lowered)
            year = int(year_match.group(1)) if year_match else today.year
            return _make_date(
                year, month_num, int(day_match.group(1)), today, roll_forward=year_match is None
            )

    # A bare day of month ("the 25th") is too ambiguous to accept.
    return DateResult(None, "unreadable")


def _fuzzy_month(text: str) -> int | None:
    """Recover common month typos such as "decmeber" without a model."""
    for token in re.findall(r"[a-z]{5,}", text):
        match = difflib.get_close_matches(
            token,
            [name for name in _MONTHS if name.isascii() and len(name) >= 5],
            n=1,
            cutoff=0.82,
        )
        if match:
            return _MONTHS[match[0]]
    return None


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


def _is_quantity_context(raw: str, start: int, end: int) -> bool:
    """True when a number is grammatically a guest count, not a clock time."""
    after = raw[end : end + 16]
    if re.match(
        r"\s*(?:people|guests?|persons?|pax|of us|members?|adults?|kids?|children)\b",
        after,
    ):
        return True
    before = raw[:start]
    return bool(
        re.search(
            r"(?:make it|make that|party of|group of|we'?ll be|we will be|"
            r"there (?:will be|are))\s*$",
            before,
        )
    )


def parse_time_slot(text: str) -> str | None:
    raw = " ".join(normalize_digits(text or "").lower().split())
    if not raw:
        return None
    # Numbered window-menu selection: "5" means window 5 (evening, 18:00-20:00).
    menu_match = re.fullmatch(r"([1-6])", raw)
    if menu_match:
        return TIME_SLOTS[int(menu_match.group(1)) - 1]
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
        # "20 guests" and "make it 20" are guest counts, never a 20:00 booking —
        # but an explicit clock marker ("make it 8pm") always means a real time.
        if not match.group(3) and _is_quantity_context(raw, match.start(), match.end()):
            return None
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


def parse_clock_label(text: str) -> str | None:
    """Return the exact clock the customer said, for display next to the window.

    The booking itself still uses fixed dispatch windows, but showing "9:00 pm"
    next to the night window proves the request was heard rather than rounded
    silently. Only explicit clock forms (am/pm or HH:MM) qualify.
    """
    raw = " ".join(normalize_digits(text or "").lower().split())
    if not raw:
        return None
    match = re.search(r"\b(\d{1,2})(?::([0-5]\d))?\s*(am|pm)\b", raw)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        if not 1 <= hour <= 12:
            return None
        return f"{hour}:{minute:02d} {match.group(3)}"
    match = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", raw)
    if match:
        return f"{int(match.group(1)):02d}:{match.group(2)}"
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


_NAME_LEAD_INS = (
    r"you\s+can", r"you\s+may", r"you\s+could", r"you\s+should",
    r"please", r"just", r"ok(?:ay)?", r"well", r"so", r"and",
    r"hi", r"hello", r"hey", r"actually", r"oh", r"by\s+the\s+way",
)

# "call me" style idioms may sit behind an unrelated leading word
# ("humm call me sad" -> the name is "Sad"), so the idiom may be preceded by one
# word and still be stripped.
_NAME_PREFIX_RE = re.compile(
    r"^(?:(?:" + "|".join(_NAME_LEAD_INS) + r")\b[\s,]*)*"
    r"(?:(?:[a-z][a-z0-9'’\-]*[\s,]+)?(?:"
    + "|".join(
        _CALL_ME_IDIOMS
        + _NAME_PREFIXES
        + (
            r"change\s+my\s+name\s+to",
            r"change\s+name\s+to",
            r"rename\s+me",
        )
    )
    + r"))?\b[\s,]*",
    re.IGNORECASE,
)


def parse_name(text: str) -> str | None:
    raw = " ".join((text or "").strip().split())
    if not raw:
        return None
    if asks_question(raw) or is_yes(raw) or is_no(raw) or wants_cancel(raw):
        return None
    # Strip conversational lead-ins ("you can", "please") and name phrases
    # ("call me", "my name is", "change my name to") so the answer is just the name.
    stripped = _NAME_PREFIX_RE.sub("", raw, count=1).strip()
    for prefix in _NAME_PREFIXES:
        stripped = re.sub(rf"^{prefix}\b[\s,]*", "", stripped, flags=re.IGNORECASE).strip()
    stripped = re.sub(r"\s+(?:here|speaking)\s*[.!]*$", "", stripped, flags=re.IGNORECASE)
    stripped = re.sub(r"\s+please\s*[.!]*$", "", stripped, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"[^\w\s'’\-]", "", stripped, flags=re.UNICODE)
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
    if set(word.lower() for word in words) & {
        "people", "guests", "booking", "van", "address", "location", "name",
    }:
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
