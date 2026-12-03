"""Warm, multilingual copy for the Oasis van-booking conversation.

Every customer-facing sentence the assistant owns lives here so the tone stays
consistent and translations can be reviewed in one place. Business facts,
availability and booking state are never translated into a promise: they are
always filled from the database or an explicit human action.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

SUPPORTED_LANGUAGES = ("en", "ar", "ur", "hi", "ml", "ta", "bn", "tl")

# Native names are shown in the language picker.
LANGUAGE_NAMES = {
    "en": "English",
    "ar": "العربية",
    "ur": "اردو",
    "hi": "हिंदी",
    "ml": "മലയാളം",
    "ta": "தமிழ்",
    "bn": "বাংলা",
    "tl": "Tagalog",
}

LANGUAGE_MENU = "\n".join(
    f"{index}. {LANGUAGE_NAMES[code]}" for index, code in enumerate(SUPPORTED_LANGUAGES, start=1)
)

TIME_SLOTS = (
    "10:00-12:00",
    "12:00-14:00",
    "14:00-16:00",
    "16:00-18:00",
    "18:00-20:00",
    "20:00-22:00",
)

SLOT_KEYS = {
    "10:00-12:00": "morning",
    "12:00-14:00": "midday",
    "14:00-16:00": "afternoon",
    "16:00-18:00": "late_afternoon",
    "18:00-20:00": "evening",
    "20:00-22:00": "night",
}


@dataclass(frozen=True)
class Language:
    code: str
    native: str
    english: str = ""


MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "language_prompt": (
            "Hi there! 🍦 So happy you're here. Before we chat properly, which language "
            "would you like to use?\n\n{menu}\n\nJust reply with the name or number — whatever feels easy."
        ),
        "language_set": "Lovely — we'll chat in {language}. 💛",
        "greeting": "Hello! 🍦 It's so nice to hear from you. How can I help today?",
        "greeting_return": (
            "Welcome back, {name}! 🍦 Lovely to see you again. Shall we book another van, "
            "or is there something I can help with?"
        ),
        "ask_name": "Before we get to the sweet part — what should I call you?",
        "name_thanks": "Thank you, {name}. It's really nice to meet you. 😊",
        "ask_location": (
            "Where is the celebration happening? You can share a WhatsApp location pin 📍, "
            "paste a Google Maps link, or simply type the address (villa/house number and area)."
        ),
        "ask_location_again": (
            "No problem at all. Could you share the location again — a WhatsApp pin, a Google Maps "
            "link, or the address with the villa/house number and area?"
        ),
        "location_outside_uae": (
            "Thank you for sharing that. I have to be honest with you — this pin looks like it's "
            "outside the UAE, and our vans only serve the UAE at the moment. I'd rather tell you "
            "straight away than take a booking we can't keep. If you have a UAE address, share it "
            "and I'll check it for you."
        ),
        "location_needs_review": (
            "I've got the location. I can't confirm that exact area from here, so rather than guess, "
            "I'll flag it for our team to check personally. They'll confirm before anything is promised. "
            "Does that sound okay?"
        ),
        "location_serviceable": "That's in our service area ({area}) — wonderful!",
        "confirm_location": (
            "Just to be sure I've got it right — we'll bring the van to: {address}. "
            "Does that look right?"
        ),
        "location_corrected": "Thank you for correcting me. Let's try that again — where exactly should the van come?",
        "ask_headcount": "How many lovely people are we scooping for?",
        "headcount_invalid": "I didn't quite catch the number. Roughly how many guests are you expecting?",
        "ask_date": (
            "Which date is the celebration? You can say something like “this Friday”, "
            "“25 December” or “12/12/2026”."
        ),
        "date_invalid": (
            "I couldn't read that date clearly. Could you say it another way — for example "
            "“this Friday”, “25 December” or “12/12/2026”?"
        ),
        "ask_time": (
            "What time suits you? We have these windows:\n{slots}\n\nYou can say “evening” or a time like “7pm”."
        ),
        "time_invalid": "I didn't catch a time there. Which window works best — morning, afternoon, evening or night?",
        "review_header": "Here's what I have so far:",
        "review_footer": "Shall I send this request to our drivers?",
        "confirm_yes_hint": "Yes / No",
        "summary_name": "Name",
        "summary_location": "Location",
        "summary_headcount": "Guests",
        "summary_date": "Date",
        "summary_time": "Time",
        "change_what": (
            "Of course — tell me what you'd like to change (date, time, guests or location), "
            "or say “cancel” if you'd rather stop."
        ),
        "submitted_pending": (
            "Your request is in, {name}! 🍦 I've sent it to our drivers now. As soon as one says yes, "
            "I'll message you right here. If nobody is free, I'll be honest with you and offer another time — "
            "no guessing, promise."
        ),
        "submitted_no_driver": (
            "Your request is saved, {name}, but I have to be honest: none of our drivers are free for "
            "{date} at {time} just yet. I've flagged it for our team to look at personally. They'll try to "
            "find another van or a time that works — would a different date or time suit you better?"
        ),
        "driver_confirmed": (
            "Wonderful news, {name}! 🍦 Our driver {driver} is confirmed for {date}, {time}. "
            "The van will come to {address}. We'll keep you posted here, and an ice-cream van will be "
            "assigned a day before your event."
        ),
        "driver_reschedule": (
            "I'm really sorry, {name} — our driver can't make {date} at {time}. I've flagged it for our "
            "team and we'll find another van or a time that works. Would you like to try a different date or time?"
        ),
        "no_driver_yet": (
            "I'm still checking with our drivers for {date} at {time}, {name}. I don't want to guess — "
            "our team is on it and I'll message you the moment I know."
        ),
        "availability_offer": (
            "Some good news, {name}! A driver is available for {date} at {time}. "
            "Shall I go ahead and confirm your booking?"
        ),
        "availability_confirmed": (
            "Perfect — I've confirmed it. Our driver {driver} will be with you on {date} at {time}. 🍦"
        ),
        "cancelled": (
            "Done, {name} — I've cancelled {ref}. No stress at all. If you'd like to book "
            "another day, I'm right here. 🍦"
        ),
        "cancel_confirm": "Just to be sure — shall I cancel {ref} for {date} at {time}?",
        "cancel_hint": "Yes, please cancel / No, keep it",
        "ask_reschedule_date": "Of course. Which new date would you like for {ref}?",
        "ask_reschedule_time": "And which time window would you like on {date}?",
        "reschedule_done": (
            "All updated, {name}! {ref} is now {date} at {time}. I'll check with our drivers again and "
            "message you as soon as it's confirmed."
        ),
        "booking_not_found": "I couldn't find an active booking under this chat. Shall we start a new one?",
        "fallback_unknown": (
            "I don't want to guess about that one. I've noted your question for our team — they'll get back "
            "to you. In the meantime, I'm right here for your booking."
        ),
        "fallback_handoff": (
            "I've let our team know you'd like a human to help. They'll pick this up as soon as they can."
        ),
        "not_understood": "I'm sorry, I didn't quite catch that. {hint}",
        "ask_anything_else": "Is there anything else I can help with?",
        "thanks": "Thank you, {name}. 🍦",
        "contact_team": "Our team is on it — they'll be in touch here as soon as they can.",
        "new_booking": "I'd love to help with another van. Let's start fresh — which date is the celebration?",
        "outside_uae_short": (
            "That location is outside the UAE, so I can't book a van there. If you have a "
            "UAE address, I'll gladly check it."
        ),
        "language_changed": "No problem — we'll continue in {language}. 💛",
        "status_pending": (
            "Your request {ref} is with our drivers for {date} at {time}. I'll message you as "
            "soon as someone accepts."
        ),
        "status_confirmed": "Good news — {ref} is confirmed with {driver} for {date} at {time}. 🍦",
        "status_cancelled": "{ref} is cancelled. If you'd like to book again, just say the word.",
        "status_awaiting": (
            "I've asked you about {date} at {time} for {ref}. Just reply yes if you'd like me "
            "to confirm it."
        ),
        "slot_morning": "morning (10:00–12:00)",
        "slot_midday": "midday (12:00–14:00)",
        "slot_afternoon": "afternoon (14:00–16:00)",
        "slot_late_afternoon": "late afternoon (16:00–18:00)",
        "slot_evening": "evening (18:00–20:00)",
        "slot_night": "night (20:00–22:00)",
    },
    "ar": {
        "language_prompt": (
            "مرحباً بك! 🍦 يسعدنا وجودك. قبل أن نبدأ، بأي لغة تفضل أن نتحدث؟\n\n{menu}\n\n"
            "اكتب اسم اللغة أو رقمها، كما يريحك."
        ),
        "language_set": "رائع — سنتحدث بالعربية. 💛",
        "greeting": "مرحباً! 🍦 سعيد جداً بسماعك. كيف أقدر أساعدك اليوم؟",
        "greeting_return": (
            "أهلاً بعودتك، {name}! 🍦 يسعدنا رؤيتك مرة أخرى. نحجز لك فان جديد، أم هناك شيء "
            "أقدر أساعدك فيه؟"
        ),
        "ask_name": "قبل أن نبدأ بالجزء الحلو — بماذا تحب أن أناديك؟",
        "name_thanks": "شكراً لك، {name}. تشرفنا بمعرفتك. 😊",
        "ask_location": (
            "أين سيقام الاحتفال؟ يمكنك إرسال موقع واتساب 📍، أو لصق رابط خرائط جوجل، "
            "أو كتابة العنوان ببساطة (رقم الفيلا/المنزل والمنطقة)."
        ),
        "ask_location_again": (
            "لا مشكلة أبداً. ممكن ترسل الموقع مرة أخرى — موقع واتساب، رابط خرائط جوجل، "
            "أو العنوان مع رقم الفيلا/المنزل والمنطقة؟"
        ),
        "location_outside_uae": (
            "شكراً لمشاركتك. لازم أكون صريحاً معك — يبدو أن هذا الموقع خارج الإمارات، "
            "وفاناتنا تخدم الإمارات فقط حالياً. أفضل أخبرك بصراحة من أن آخذ حجزاً لا نستطيع الوفاء به. "
            "إذا عندك عنوان داخل الإمارات، أرسله وأنا أتحقق منه."
        ),
        "location_needs_review": (
            "وصلني الموقع. ما أقدر أؤكد تلك المنطقة بالضبط من هنا، وبدل التخمين سأرفعها لفريقنا "
            "ليتحققوا منها شخصياً. سيؤكدون قبل أن نعد بشيء. هل هذا مناسب؟"
        ),
        "location_serviceable": "هذه المنطقة ضمن خدمتنا ({area}) — رائع!",
        "confirm_location": "فقط للتأكد — سنوصل الفان إلى: {address}. هل هذا صحيح؟",
        "location_corrected": "شكراً لتصحيحك. لنحاول مرة أخرى — أين بالضبط تريد الفان؟",
        "ask_headcount": "لكم شخصاً جميلاً نقدم الآيس كريم؟",
        "headcount_invalid": "لم أفهم العدد تماماً. تقريباً كم ضيف تتوقع؟",
        "ask_date": "ما تاريخ الاحتفال؟ يمكنك القول مثل “هذا الجمعة” أو “25 ديسمبر” أو “12/12/2026”.",
        "date_invalid": (
            "لم أستطع قراءة التاريخ بوضوح. ممكن تقوله بطريقة أخرى — مثلاً “هذا الجمعة” أو "
            "“25 ديسمبر” أو “12/12/2026”؟"
        ),
        "ask_time": "أي وقت يناسبك؟ عندنا هذه الفترات:\n{slots}\n\nيمكنك القول “مساءً” أو وقت مثل “7 مساءً”.",
        "time_invalid": "لم ألتقط الوقت. أي فترة تناسبك — صباحاً، بعد الظهر، مساءً أم ليلاً؟",
        "review_header": "هذا ما لدي حتى الآن:",
        "review_footer": "هل أرسل هذا الطلب إلى سائقينا؟",
        "confirm_yes_hint": "نعم / لا",
        "summary_name": "الاسم",
        "summary_location": "الموقع",
        "summary_headcount": "الضيوف",
        "summary_date": "التاريخ",
        "summary_time": "الوقت",
        "change_what": (
            "بكل سرور — أخبرني ما تريد تغييره (التاريخ، الوقت، عدد الضيوف أو الموقع)، "
            "أو قل “إلغاء” إذا فضلت التوقف."
        ),
        "submitted_pending": (
            "تم استلام طلبك، {name}! 🍦 أرسلته إلى سائقينا الآن. بمجرد أن يوافق أحدهم سأراسلك هنا. "
            "وإذا لم يكن أحد متفرغاً، سأكون صريحاً معك وأقترح وقتاً آخر — بدون تخمين، أعدك."
        ),
        "submitted_no_driver": (
            "تم حفظ طلبك، {name}، لكن يجب أن أكون صريحاً: لا يوجد سائق متفرغ لـ {date} في {time} حالياً. "
            "رفعت الأمر لفريقنا ليتحققوا شخصياً. سيحاولون إيجاد فان آخر أو وقت مناسب — هل تاريخ أو وقت آخر يناسبك؟"
        ),
        "driver_confirmed": (
            "خبر رائع، {name}! 🍦 تم تأكيد السائق {driver} ليوم {date} في {time}. "
            "سيصل الفان إلى {address}. سنبقيك على اطلاع هنا، وسيتم تعيين فان الآيس كريم قبل يوم من مناسبتك."
        ),
        "driver_reschedule": (
            "أعتذر بصدق، {name} — السائق لا يستطيع الحضور في {date} في {time}. رفعت الأمر لفريقنا "
            "وسنجد فاناً آخر أو وقتاً مناسباً. هل تود تجربة تاريخ أو وقت مختلف؟"
        ),
        "no_driver_yet": (
            "ما زلت أتحقق مع سائقينا ليوم {date} في {time}، {name}. لا أريد التخمين — "
            "فريقنا يعمل على الأمر وسأراسلك فور معرفتي."
        ),
        "availability_offer": "خبر جميل، {name}! يوجد سائق متاح ليوم {date} في {time}. هل أؤكد حجزك؟",
        "availability_confirmed": "تمام — تم التأكيد. السائق {driver} سيكون معك يوم {date} في {time}. 🍦",
        "cancelled": "تم، {name} — ألغيت {ref}. لا ضغط أبداً. إذا أردت الحجز ليوم آخر، أنا هنا. 🍦",
        "cancel_confirm": "فقط للتأكد — هل ألغي {ref} ليوم {date} في {time}؟",
        "cancel_hint": "نعم، ألغِه / لا، أبقِه",
        "ask_reschedule_date": "بكل تأكيد. ما التاريخ الجديد الذي تريده لـ {ref}؟",
        "ask_reschedule_time": "وأي فترة وقت تناسبك يوم {date}؟",
        "reschedule_done": (
            "تم التحديث، {name}! {ref} أصبح {date} في {time}. سأتحقق مع سائقينا مرة "
            "أخرى وأراسلك فور التأكيد."
        ),
        "booking_not_found": "لم أجد حجزاً نشطاً في هذه المحادثة. هل نبدأ حجزاً جديداً؟",
        "fallback_unknown": "لا أريد التخمين في ذلك. سجلت سؤالك لفريقنا وسيعودون إليك. في هذه الأثناء، أنا هنا لحجزك.",
        "fallback_handoff": "أخبرت فريقنا أنك تريد مساعدة من شخص. سيتابعون الأمر في أقرب وقت.",
        "not_understood": "أعتذر، لم أفهم ذلك تماماً. {hint}",
        "ask_anything_else": "هل هناك شيء آخر أقدر أساعدك فيه؟",
        "thanks": "شكراً لك، {name}. 🍦",
        "contact_team": "فريقنا يتولى الأمر — سيتواصلون معك هنا في أقرب وقت.",
        "new_booking": "يسعدني مساعدتك بحجز فان آخر. لنبدأ من جديد — ما تاريخ الاحتفال؟",
        "outside_uae_short": (
            "هذا الموقع خارج الإمارات، لذلك لا أستطيع حجز فان هناك. إذا عندك عنوان داخل "
            "الإمارات، سأتحقق منه بسرور."
        ),
        "language_changed": "لا مشكلة — سنكمل بالعربية. 💛",
        "status_pending": "طلبك {ref} مع سائقينا ليوم {date} في {time}. سأراسلك بمجرد أن يقبله أحدهم.",
        "status_confirmed": "خبر جيد — {ref} مؤكد مع {driver} ليوم {date} في {time}. 🍦",
        "status_cancelled": "{ref} ملغي. إذا أردت الحجز مرة أخرى، فقط قل الكلمة.",
        "status_awaiting": "سألتك عن {date} في {time} لـ {ref}. فقط أجب بنعم إذا أردت التأكيد.",
        "slot_morning": "صباحاً (10:00–12:00)",
        "slot_midday": "ظهراً (12:00–14:00)",
        "slot_afternoon": "بعد الظهر (14:00–16:00)",
        "slot_late_afternoon": "آخر النهار (16:00–18:00)",
        "slot_evening": "مساءً (18:00–20:00)",
        "slot_night": "ليلاً (20:00–22:00)",
    },
    "ur": {
        "language_prompt": (
            "خوش آمدید! 🍦 آپ کا آنا بہت اچھا لگا۔ بات شروع کرنے سے پہلے، آپ کس زبان میں "
            "بات کرنا پسند کریں گے؟\n\n{menu}\n\nزبان کا نام یا نمبر لکھ دیجیے — جو آسان ہو۔"
        ),
        "language_set": "بہت خوب — ہم اردو میں بات کریں گے۔ 💛",
        "greeting": "سلام! 🍦 آپ کی آواز سن کر بہت خوشی ہوئی۔ آج کیسے مدد کر سکتا ہوں؟",
        "greeting_return": (
            "خوش آمدید، {name}! 🍦 آپ کو دوبارہ دیکھ کر خوشی ہوئی۔ نئی وین بک کریں یا "
            "کیوئی اور مدد چاہیے؟"
        ),
        "ask_name": "میٹھی بات سے پہلے — میں آپ کو کیا کہوں؟",
        "name_thanks": "شکریہ، {name}۔ آپ سے مل کر بہت اچھا لگا۔ 😊",
        "ask_location": (
            "تقریب کہاں ہو رہی ہے؟ آپ واٹس ایپ لوکیشن پن 📍 بھیج سکتے ہیں، "
            "گوگل میپس لنک پیسٹ کر سکتے ہیں، یا سیدھا پتہ لکھ سکتے ہیں (ولا/گھر نمبر اور علاقہ)۔"
        ),
        "ask_location_again": (
            "کوئی مسئلہ نہیں۔ دوبارہ لوکیشن بھیج دیجیے — واٹس ایپ پن، گوگل میپس لنک، "
            "یا ولا/گھر نمبر اور علاقے کے ساتھ پتہ۔"
        ),
        "location_outside_uae": (
            "شیئر کرنے کا شکریہ۔ مجھے سچ بتانا ہے — یہ پن متحدہ عرب امارات سے باہر لگتا ہے، "
            "اور ہماری وینیں فی الحال صرف امارات میں خدمت کرتی ہیں۔ بہتر ہے میں سچ کہوں بجائے ایسی بکنگ لوں "
            "جو پوری نہ ہو سکے۔ اگر آپ کا امارات میں پتہ ہو تو بھیجیں، میں چیک کر لوں۔"
        ),
        "location_needs_review": (
            "لوکیشن مل گئی۔ میں یہاں سے اس علاقے کی تصدیق نہیں کر سکتا، اس لیے اندازے کے بجائے "
            "ہماری ٹیم کو خود چیک کرنے کے لیے بھیج رہا ہوں۔ وہ کسی وعدے سے پہلے تصدیق کریں گے۔ ٹھیک ہے؟"
        ),
        "location_serviceable": "یہ ہمارے سروس علاقے ({area}) میں ہے — بہت خوب!",
        "confirm_location": "صرف تصدیق کے لیے — ہم وین یہاں بھیجیں گے: {address}۔ کیا یہ درست ہے؟",
        "location_corrected": "تصحیح کا شکریہ۔ دوبارہ کوشش کریں — وین بالکل کہاں آنا چاہیے؟",
        "ask_headcount": "ہم کتنے پیارے لوگوں کے لیے آئس کریم لائیں؟",
        "headcount_invalid": "تعداد ٹھیک سے سمجھ نہیں آئی۔ تقریباً کتنے مہمان ہوں گے؟",
        "ask_date": "تقریب کی تاریخ کیا ہے؟ آپ کہہ سکتے ہیں “اس جمعہ”، “25 دسمبر” یا “12/12/2026”۔",
        "date_invalid": "تاریخ واضح نہیں پڑھ سکا۔ کسی اور طرح بتائیں — مثلاً “اس جمعہ”، “25 دسمبر” یا “12/12/2026”؟",
        "ask_time": (
            "کون سا وقت آپ کے لیے ٹھیک ہے؟ ہمارے یہ اوقات ہیں:\n{slots}\n\nآپ “شام” یا “7 بجے” بھی کہہ سکتے ہیں۔"
        ),
        "time_invalid": "وقت سمجھ نہیں آیا۔ کون سا حصہ بہتر ہے — صبح، دوپہر، شام یا رات؟",
        "review_header": "اب تک یہ ہے:",
        "review_footer": "کیا میں یہ درخواست ہمارے ڈرائیوروں کو بھیج دوں؟",
        "confirm_yes_hint": "ہاں / نہیں",
        "summary_name": "نام",
        "summary_location": "مقام",
        "summary_headcount": "مہمان",
        "summary_date": "تاریخ",
        "summary_time": "وقت",
        "change_what": "بالکل — بتائیں کیا بدلنا ہے (تاریخ، وقت، مہمان یا مقام)، یا “منسوخ” کہیں اگر رکنا چاہیں۔",
        "submitted_pending": (
            "آپ کی درخواست محفوظ ہو گئی، {name}! 🍦 میں نے ابھی ڈرائیوروں کو بھیج دی ہے۔ "
            "جیسے ہی کوئی ہاں کہے گا، میں یہیں پیغام بھیجوں گا۔ اگر کوئی فارغ نہ ہو، تو میں سچ بتاؤں گا "
            "اور دوسرا وقت پیش کروں گا — کوئی اندازہ نہیں، وعدہ۔"
        ),
        "submitted_no_driver": (
            "آپ کی درخواست محفوظ ہے، {name}، لیکن سچ بتانا ضروری ہے: {date} کو {time} پر کوئی ڈرائیور "
            "فارغ نہیں ہے۔ میں نے ہماری ٹیم کے لیے نشان لگا دیا ہے۔ وہ دوسری وین یا مناسب وقت ڈھونڈیں گے — "
            "کیا کوئی اور تاریخ یا وقت بہتر ہے؟"
        ),
        "driver_confirmed": (
            "خوشخبری، {name}! 🍦 ہمارے ڈرائیور {driver} نے {date} کو {time} پر تصدیق کر دی ہے۔ "
            "وین {address} پہنچے گی۔ ہم یہیں آپ کو آگاہ رکھیں گے، اور تقریب سے ایک دن پہلے "
            "آئس کریم وین مقرر ہو جائے گی۔"
        ),
        "driver_reschedule": (
            "معذرت، {name} — ہمارا ڈرائیور {date} کو {time} پر نہیں آ سکتا۔ میں نے ہماری ٹیم کو بتا دیا ہے "
            "اور ہم دوسری وین یا مناسب وقت ڈھونڈیں گے۔ کیا آپ مختلف تاریخ یا وقت آزمانا چاہیں گے؟"
        ),
        "no_driver_yet": (
            "میں ابھی {date} کو {time} کے لیے ڈرائیوروں سے پوچھ رہا ہوں، {name}۔ اندازہ نہیں "
            "لگاؤں گا — ٹیم کام کر رہی ہے اور معلوم ہوتے ہی پیغام بھیجوں گا۔"
        ),
        "availability_offer": (
            "خوشخبری، {name}! {date} کو {time} پر ایک ڈرائیور دستیاب ہے۔ کیا میں آپ کی "
            "بکنگ کی تصدیق کر دوں؟"
        ),
        "availability_confirmed": "بالکل — تصدیق ہو گئی۔ ڈرائیور {driver} {date} کو {time} پر آپ کے پاس ہوگا۔ 🍦",
        "cancelled": (
            "ہو گیا، {name} — میں نے {ref} منسوخ کر دی۔ کوئی پریشانی نہیں۔ کسی اور دن بک "
            "کرنا ہو تو میں یہیں ہوں۔ 🍦"
        ),
        "cancel_confirm": "صرف تصدیق کے لیے — کیا میں {ref} کو {date} کو {time} پر منسوخ کر دوں؟",
        "cancel_hint": "ہاں، منسوخ کریں / نہیں، رکھیں",
        "ask_reschedule_date": "بالکل۔ {ref} کے لیے نئی تاریخ کیا ہو؟",
        "ask_reschedule_time": "اور {date} کو کون سا وقت چاہیے؟",
        "reschedule_done": (
            "سب اپ ڈیٹ ہو گیا، {name}! {ref} اب {date} کو {time} پر ہے۔ میں دوبارہ ڈرائیوروں "
            "سے چیک کروں گا اور تصدیق ہوتے ہی پیغام بھیجوں گا۔"
        ),
        "booking_not_found": "اس چیٹ میں کوئی فعال بکنگ نہیں ملی۔ کیا نئی بکنگ شروع کریں؟",
        "fallback_unknown": (
            "اس بارے میں اندازہ نہیں لگاؤں گا۔ میں نے آپ کا سوال ٹیم کے لیے نوٹ کر لیا "
            "ہے — وہ جواب دیں گے۔ اس دوران میں آپ کی بکنگ کے لیے حاضر ہوں۔"
        ),
        "fallback_handoff": "میں نے ٹیم کو بتا دیا ہے کہ آپ انسان سے بات کرنا چاہتے ہیں۔ وہ جلد ہی دیکھیں گے۔",
        "not_understood": "معذرت، بات پوری نہیں سمجھی۔ {hint}",
        "ask_anything_else": "کوئی اور مدد چاہیے؟",
        "thanks": "شکریہ، {name}۔ 🍦",
        "contact_team": "ہماری ٹیم کام کر رہی ہے — جلد ہی یہیں رابطہ کرے گی۔",
        "new_booking": "خوشی سے دوسری وین بک کرواتا ہوں۔ نئی شروعات — تقریب کی تاریخ کیا ہے؟",
        "outside_uae_short": (
            "یہ مقام امارات سے باہر ہے، اس لیے وہاں وین بک نہیں کر سکتا۔ اگر امارات میں "
            "پتہ ہو تو خوشی سے چیک کروں گا۔"
        ),
        "language_changed": "کوئی مسئلہ نہیں — ہم اردو میں جاری رکھیں گے۔ 💛",
        "status_pending": (
            "آپ کی درخواست {ref} {date} کو {time} کے لیے ڈرائیوروں کے پاس ہے۔ قبول ہوتے "
            "ہی پیغام بھیجوں گا۔"
        ),
        "status_confirmed": "خوشخبری — {ref} {driver} کے ساتھ {date} کو {time} پر تصدیق شدہ ہے۔ 🍦",
        "status_cancelled": "{ref} منسوخ ہے۔ دوبارہ بک کرنا ہو تو بس کہیں۔",
        "status_awaiting": "میں نے {ref} کے لیے {date} کو {time} کے بارے میں پوچھا ہے۔ تصدیق کے لیے ہاں لکھیں۔",
        "slot_morning": "صبح (10:00–12:00)",
        "slot_midday": "دوپہر (12:00–14:00)",
        "slot_afternoon": "بعد دوپہر (14:00–16:00)",
        "slot_late_afternoon": "دیر دوپہر (16:00–18:00)",
        "slot_evening": "شام (18:00–20:00)",
        "slot_night": "رات (20:00–22:00)",
    },
    "hi": {
        "language_prompt": (
            "नमस्ते! 🍦 आपका आना बहुत अच्छा लगा। बात शुरू करने से पहले, आप किस भाषा में "
            "बात करना चाहेंगे?\n\n{menu}\n\nभाषा का नाम या नंबर लिख दीजिए — जो आसान हो।"
        ),
        "language_set": "बहुत बढ़िया — हम हिंदी में बात करेंगे। 💛",
        "greeting": "नमस्ते! 🍦 आपकी आवाज़ सुनकर बहुत अच्छा लगा। आज कैसे मदद कर सकता हूँ?",
        "greeting_return": "वापसी पर स्वागत है, {name}! 🍦 आपको फिर देखकर खुशी हुई। नई वैन बुक करें या कुछ और मदद चाहिए?",
        "ask_name": "मीठी बात से पहले — मैं आपको क्या कहूँ?",
        "name_thanks": "धन्यवाद, {name}। आपसे मिलकर बहुत अच्छा लगा। 😊",
        "ask_location": (
            "समारोह कहाँ हो रहा है? आप व्हाट्सऐप लोकेशन पिन 📍 भेज सकते हैं, "
            "गूगल मैप्स लिंक पेस्ट कर सकते हैं, या सीधे पता लिख सकते हैं (विला/घर नंबर और इलाका)।"
        ),
        "ask_location_again": (
            "कोई बात नहीं। फिर से लोकेशन भेज दीजिए — व्हाट्सऐप पिन, गूगल मैप्स लिंक, "
            "या विला/घर नंबर और इलाके के साथ पता।"
        ),
        "location_outside_uae": (
            "साझा करने के लिए धन्यवाद। मुझे सच बताना है — यह पिन यूएई के बाहर लगता है, "
            "और हमारी वैन फिलहाल सिर्फ यूएई में सेवा देती हैं। बेहतर है कि मैं सच कहूँ, ऐसी बुकिंग लेने से "
            "जो पूरी न हो सके। अगर आपका यूएई में पता है, तो भेजिए, मैं जाँच कर लूँगा।"
        ),
        "location_needs_review": (
            "लोकेशन मिल गई। मैं यहाँ से उस इलाके की पुष्टि नहीं कर सकता, इसलिए अंदाज़े के बजाय "
            "हमारी टीम को खुद जाँचने के लिए भेज रहा हूँ। किसी वादे से पहले वे पुष्टि करेंगे। ठीक है?"
        ),
        "location_serviceable": "यह हमारे सेवा क्षेत्र ({area}) में है — बहुत बढ़िया!",
        "confirm_location": "बस पुष्टि के लिए — हम वैन यहाँ भेजेंगे: {address}। क्या यह सही है?",
        "location_corrected": "सुधार के लिए धन्यवाद। फिर कोशिश करें — वैन ठीक कहाँ आनी चाहिए?",
        "ask_headcount": "हम कितने प्यारे लोगों के लिए आइसक्रीम लाएँ?",
        "headcount_invalid": "संख्या ठीक से समझ नहीं आई। लगभग कितने मेहमान होंगे?",
        "ask_date": "समारोह की तारीख क्या है? आप कह सकते हैं “इस शुक्रवार”, “25 दिसंबर” या “12/12/2026”।",
        "date_invalid": "तारीख साफ़ नहीं पढ़ सका। किसी और तरह बताइए — जैसे “इस शुक्रवार”, “25 दिसंबर” या “12/12/2026”?",
        "ask_time": "कौन सा समय ठीक है? हमारे ये समय हैं:\n{slots}\n\nआप “शाम” या “7 बजे” भी कह सकते हैं।",
        "time_invalid": "समय समझ नहीं आया। कौन सा हिस्सा बेहतर है — सुबह, दोपहर, शाम या रात?",
        "review_header": "अब तक यह है:",
        "review_footer": "क्या मैं यह अनुरोध हमारे ड्राइवरों को भेज दूँ?",
        "confirm_yes_hint": "हाँ / नहीं",
        "summary_name": "नाम",
        "summary_location": "स्थान",
        "summary_headcount": "मेहमान",
        "summary_date": "तारीख",
        "summary_time": "समय",
        "change_what": "बिल्कुल — बताइए क्या बदलना है (तारीख, समय, मेहमान या स्थान), या “रद्द” कहिए अगर रुकना हो।",
        "submitted_pending": (
            "आपका अनुरोध दर्ज हो गया, {name}! 🍦 मैंने अभी ड्राइवरों को भेज दिया है। "
            "जैसे ही कोई हाँ कहेगा, मैं यहीं संदेश भेजूँगा। अगर कोई खाली नहीं हुआ, तो मैं सच बताऊँगा "
            "और दूसरा समय दूँगा — कोई अंदाज़ा नहीं, वादा।"
        ),
        "submitted_no_driver": (
            "आपका अनुरोध सुरक्षित है, {name}, लेकिन सच बताना ज़रूरी है: {date} को {time} पर कोई ड्राइवर "
            "खाली नहीं है। मैंने हमारी टीम के लिए चिह्न लगा दिया है। वे दूसरी वैन या सही समय ढूँढेंगे — "
            "क्या कोई और तारीख या समय बेहतर है?"
        ),
        "driver_confirmed": (
            "खुशखबरी, {name}! 🍦 हमारे ड्राइवर {driver} ने {date} को {time} पर पुष्टि कर दी है। "
            "वैन {address} पहुँचेगी। हम यहीं आपको जानकारी देते रहेंगे, और कार्यक्रम से एक दिन पहले आइसक्रीम वैन तय हो जाएगी।"
        ),
        "driver_reschedule": (
            "माफ़ कीजिए, {name} — हमारा ड्राइवर {date} को {time} पर नहीं आ सकता। मैंने हमारी टीम को बता दिया है "
            "और हम दूसरी वैन या सही समय ढूँढेंगे। क्या आप अलग तारीख या समय आज़माना चाहेंगे?"
        ),
        "no_driver_yet": (
            "मैं अभी {date} को {time} के लिए ड्राइवरों से पूछ रहा हूँ, {name}। अंदाज़ा नहीं "
            "लगाऊँगा — टीम काम कर रही है और पता चलते ही संदेश भेजूँगा।"
        ),
        "availability_offer": "खुशखबरी, {name}! {date} को {time} पर एक ड्राइवर उपलब्ध है। क्या मैं आपकी बुकिंग पक्की कर दूँ?",
        "availability_confirmed": "बिल्कुल — पुष्टि हो गई। ड्राइवर {driver} {date} को {time} पर आपके पास होगा। 🍦",
        "cancelled": "हो गया, {name} — मैंने {ref} रद्द कर दिया। कोई परेशानी नहीं। किसी और दिन बुक करना हो तो मैं यहीं हूँ। 🍦",
        "cancel_confirm": "बस पुष्टि के लिए — क्या मैं {ref} को {date} को {time} पर रद्द कर दूँ?",
        "cancel_hint": "हाँ, रद्द करें / नहीं, रखें",
        "ask_reschedule_date": "बिल्कुल। {ref} के लिए नई तारीख क्या हो?",
        "ask_reschedule_time": "और {date} को कौन सा समय चाहिए?",
        "reschedule_done": (
            "सब अपडेट हो गया, {name}! {ref} अब {date} को {time} पर है। मैं फिर ड्राइवरों "
            "से जाँच करूँगा और पुष्टि होते ही संदेश भेजूँगा।"
        ),
        "booking_not_found": "इस चैट में कोई सक्रिय बुकिंग नहीं मिली। क्या नई बुकिंग शुरू करें?",
        "fallback_unknown": (
            "उस बारे में अंदाज़ा नहीं लगाऊँगा। मैंने आपका सवाल टीम के लिए नोट कर लिया "
            "है — वे जवाब देंगे। तब तक मैं आपकी बुकिंग के लिए यहीं हूँ।"
        ),
        "fallback_handoff": "मैंने टीम को बता दिया है कि आप इंसान से बात करना चाहते हैं। वे जल्दी देखेंगे।",
        "not_understood": "माफ़ कीजिए, बात पूरी समझ नहीं आई। {hint}",
        "ask_anything_else": "कुछ और मदद चाहिए?",
        "thanks": "धन्यवाद, {name}। 🍦",
        "contact_team": "हमारी टीम काम कर रही है — जल्दी यहीं संपर्क करेगी।",
        "new_booking": "खुशी से दूसरी वैन बुक कराऊँगा। नई शुरुआत — समारोह की तारीख क्या है?",
        "outside_uae_short": "यह जगह यूएई के बाहर है, इसलिए वहाँ वैन बुक नहीं कर सकता। अगर यूएई में पता है तो खुशी से जाँच करूँगा।",
        "language_changed": "कोई बात नहीं — हम हिंदी में जारी रखेंगे। 💛",
        "status_pending": "आपका अनुरोध {ref} {date} को {time} के लिए ड्राइवरों के पास है। स्वीकार होते ही संदेश भेजूँगा।",
        "status_confirmed": "खुशखबरी — {ref} {driver} के साथ {date} को {time} पर पक्का है। 🍦",
        "status_cancelled": "{ref} रद्द है। दोबारा बुक करना हो तो बस कहिए।",
        "status_awaiting": "मैंने {ref} के लिए {date} को {time} के बारे में पूछा है। पक्का करने के लिए हाँ लिखिए।",
        "slot_morning": "सुबह (10:00–12:00)",
        "slot_midday": "दोपहर (12:00–14:00)",
        "slot_afternoon": "दोपहर बाद (14:00–16:00)",
        "slot_late_afternoon": "देर दोपहर (16:00–18:00)",
        "slot_evening": "शाम (18:00–20:00)",
        "slot_night": "रात (20:00–22:00)",
    },
    "ml": {
        "language_prompt": (
            "നമസ്കാരം! 🍦 നിങ്ങൾ വന്നതിൽ വളരെ സന്തോഷം. സംസാരം തുടങ്ങുന്നതിന് മുമ്പ്, "
            "ഏത് ഭാഷയിൽ സംസാരിക്കാൻ ആഗ്രഹിക്കുന്നു?\n\n{menu}\n\nഭാഷയുടെ പേരോ നമ്പറോ അയച്ചാൽ മതി — എളുപ്പമുള്ളത്."
        ),
        "language_set": "കൊള്ളാം — നമുക്ക് മലയാളത്തിൽ സംസാരിക്കാം. 💛",
        "greeting": "ഹലോ! 🍦 നിങ്ങളുടെ വിശേഷം കേട്ടതിൽ സന്തോഷം. ഇന്ന് എങ്ങനെ സഹായിക്കാം?",
        "greeting_return": (
            "തിരികെ വന്നതിൽ സ്വാഗതം, {name}! 🍦 വീണ്ടും കണ്ടതിൽ സന്തോഷം. പുതിയ വാൻ "
            "ബുക്ക് ചെയ്യണോ, അതല്ലെങ്കിൽ മറ്റെന്തെങ്കിലും സഹായം വേണോ?"
        ),
        "ask_name": "മധുരമായ കാര്യത്തിലേക്ക് കടക്കുന്നതിന് മുമ്പ് — ഞാൻ നിങ്ങളെ എന്ത് വിളിക്കണം?",
        "name_thanks": "നന്ദി, {name}. നിങ്ങളെ പരിചയപ്പെട്ടതിൽ വളരെ സന്തോഷം. 😊",
        "ask_location": (
            "ആഘോഷം എവിടെ നടക്കുന്നു? വാട്ട്സ്ആപ്പ് ലൊക്കേഷൻ പിൻ 📍 അയക്കാം, "
            "ഗൂഗിൾ മാപ്സ് ലിങ്ക് പേസ്റ്റ് ചെയ്യാം, അല്ലെങ്കിൽ വില്ല/വീട്ടു നമ്പറും പ്രദേശവും ടൈപ്പ് ചെയ്യാം."
        ),
        "ask_location_again": (
            "കുഴപ്പമില്ല. ലൊക്കേഷൻ വീണ്ടും അയക്കാമോ — വാട്ട്സ്ആപ്പ് പിൻ, ഗൂഗിൾ മാപ്സ് ലിങ്ക്, "
            "അല്ലെങ്കിൽ വില്ല/വീട്ടു നമ്പറും പ്രദേശവും സഹിതം വിലാസം?"
        ),
        "location_outside_uae": (
            "പങ്കുവെച്ചതിന് നന്ദി. സത്യം പറയണം — ഈ പിൻ യുഎഇക്ക് പുറത്താണെന്ന് തോന്നുന്നു, "
            "ഞങ്ങളുടെ വാനുകൾ ഇപ്പോൾ യുഎഇയിൽ മാത്രമാണ് സേവനം നൽകുന്നത്. നിറവേറ്റാൻ കഴിയാത്ത ബുക്കിംഗ് "
            "എടുക്കുന്നതിനേക്കാൾ നേരിട്ട് പറയുന്നതാണ് നല്ലത്. യുഎഇയിലെ വിലാസമുണ്ടെങ്കിൽ അയക്കൂ, ഞാൻ പരിശോധിക്കാം."
        ),
        "location_needs_review": (
            "ലൊക്കേഷൻ കിട്ടി. ഈ സ്ഥലത്തുനിന്ന് ആ പ്രദേശം ഉറപ്പിക്കാൻ കഴിയില്ല, അതിനാൽ ഊഹിക്കുന്നതിന് പകരം "
            "ഞങ്ങളുടെ ടീമിന് നേരിട്ട് പരിശോധിക്കാൻ അയക്കുന്നു. എന്തെങ്കിലും വാഗ്ദാനം ചെയ്യുന്നതിന് മുമ്പ് അവർ ഉറപ്പിക്കും. ശരിയാണോ?"
        ),
        "location_serviceable": "ഇത് ഞങ്ങളുടെ സേവന പ്രദേശത്താണ് ({area}) — കൊള്ളാം!",
        "confirm_location": "ഉറപ്പാക്കാൻ മാത്രം — ഞങ്ങൾ വാൻ ഇവിടെ എത്തിക്കും: {address}. ശരിയാണോ?",
        "location_corrected": "തിരുത്തിയതിന് നന്ദി. വീണ്ടും ശ്രമിക്കാം — വാൻ കൃത്യമായി എവിടെ വരണം?",
        "ask_headcount": "എത്ര പ്രിയപ്പെട്ട ആളുകൾക്കാണ് ഞങ്ങൾ ഐസ്ക്രീം കൊണ്ടുവരേണ്ടത്?",
        "headcount_invalid": "എണ്ണം വ്യക്തമായി മനസ്സിലായില്ല. ഏകദേശം എത്ര അതിഥികൾ?",
        "ask_date": "ആഘോഷത്തിന്റെ തീയതി ഏതാണ്? “ഈ വെള്ളിയാഴ്ച”, “25 ഡിസംബർ” അല്ലെങ്കിൽ “12/12/2026” എന്ന് പറയാം.",
        "date_invalid": (
            "തീയതി വ്യക്തമായി വായിക്കാനായില്ല. മറ്റൊരു രീതിയിൽ പറയാമോ — "
            "“ഈ വെള്ളിയാഴ്ച”, “25 ഡിസംബർ” അല്ലെങ്കിൽ “12/12/2026”?"
        ),
        "ask_time": "ഏത് സമയം സൗകര്യമാണ്? ഞങ്ങളുടെ സമയങ്ങൾ:\n{slots}\n\n“വൈകുന്നേരം” അല്ലെങ്കിൽ “7 മണി” എന്നും പറയാം.",
        "time_invalid": "സമയം മനസ്സിലായില്ല. ഏത് ഭാഗമാണ് നല്ലത് — രാവിലെ, ഉച്ചയ്ക്ക്, വൈകുന്നേരം അല്ലെങ്കിൽ രാത്രി?",
        "review_header": "ഇതുവരെ ഇതാണ്:",
        "review_footer": "ഈ അഭ്യർത്ഥന ഞങ്ങളുടെ ഡ്രൈവർമാർക്ക് അയക്കാമോ?",
        "confirm_yes_hint": "അതെ / ഇല്ല",
        "summary_name": "പേര്",
        "summary_location": "സ്ഥലം",
        "summary_headcount": "അതിഥികൾ",
        "summary_date": "തീയതി",
        "summary_time": "സമയം",
        "change_what": (
            "തീർച്ചയായും — എന്ത് മാറ്റണമെന്ന് പറയൂ (തീയതി, സമയം, "
            "അതിഥികൾ അല്ലെങ്കിൽ സ്ഥലം), അല്ലെങ്കിൽ നിർത്താൻ “റദ്ദാക്കുക” എന്ന് പറയൂ."
        ),
        "submitted_pending": (
            "നിങ്ങളുടെ അഭ്യർത്ഥന രേഖപ്പെടുത്തി, {name}! 🍦 ഇപ്പോൾ ഡ്രൈവർമാർക്ക് അയച്ചു. "
            "ആരെങ്കിലും സമ്മതിച്ചാൽ ഇവിടെ സന്ദേശം അയക്കും. ആരും ഒഴിവില്ലെങ്കിൽ സത്യം പറയും, "
            "മറ്റൊരു സമയം നൽകും — ഊഹമില്ല, വാക്ക്."
        ),
        "submitted_no_driver": (
            "നിങ്ങളുടെ അഭ്യർത്ഥന സൂക്ഷിച്ചു, {name}, പക്ഷേ സത്യം പറയണം: {date} {time}-ന് ഒരു ഡ്രൈവറും "
            "ഒഴിവില്ല. ഞങ്ങളുടെ ടീമിന് അടയാളപ്പെടുത്തി. അവർ മറ്റൊരു വാൻ അല്ലെങ്കിൽ സമയം കണ്ടെത്തും — "
            "മറ്റൊരു തീയതിയോ സമയമോ നല്ലതാണോ?"
        ),
        "driver_confirmed": (
            "സന്തോഷവാർത്ത, {name}! 🍦 ഞങ്ങളുടെ ഡ്രൈവർ {driver} {date} {time}-ന് സ്ഥിരീകരിച്ചു. "
            "വാൻ {address}-ൽ എത്തും. ഇവിടെ വിവരം അറിയിക്കും, ആഘോഷത്തിന് ഒരു ദിവസം മുമ്പ് ഐസ്ക്രീം വാൻ നിശ്ചയിക്കും."
        ),
        "driver_reschedule": (
            "ക്ഷമിക്കണം, {name} — ഞങ്ങളുടെ ഡ്രൈവർക്ക് {date} {time}-ന് വരാൻ കഴിയില്ല. ഞങ്ങളുടെ ടീമിന് "
            "അറിയിച്ചു, മറ്റൊരു വാൻ അല്ലെങ്കിൽ സമയം കണ്ടെത്തും. വേറെ തീയതിയോ സമയമോ പരീക്ഷിക്കാമോ?"
        ),
        "no_driver_yet": (
            "{date} {time}-ന് ഡ്രൈവർമാരോട് ഞാൻ ഇപ്പോഴും ചോദിക്കുന്നു, {name}. "
            "ഊഹിക്കില്ല — ടീം പ്രവർത്തിക്കുന്നു, അറിഞ്ഞാൽ ഉടൻ സന്ദേശം അയക്കും."
        ),
        "availability_offer": "സന്തോഷവാർത്ത, {name}! {date} {time}-ന് ഒരു ഡ്രൈവർ ലഭ്യമാണ്. നിങ്ങളുടെ ബുക്കിംഗ് സ്ഥിരീകരിക്കാമോ?",
        "availability_confirmed": "കൊള്ളാം — സ്ഥിരീകരിച്ചു. ഡ്രൈവർ {driver} {date} {time}-ന് നിങ്ങളുടെ അടുത്തുണ്ടാകും. 🍦",
        "cancelled": "കഴിഞ്ഞു, {name} — ഞാൻ {ref} റദ്ദാക്കി. യാതൊരു ബുദ്ധിമുട്ടുമില്ല. മറ്റൊരു ദിവസം ബുക്ക് ചെയ്യണമെങ്കിൽ ഞാൻ ഇവിടെയുണ്ട്. 🍦",
        "cancel_confirm": "ഉറപ്പാക്കാൻ — {ref} ({date} {time}) റദ്ദാക്കാമോ?",
        "cancel_hint": "അതെ, റദ്ദാക്കുക / ഇല്ല, നിലനിർത്തുക",
        "ask_reschedule_date": "തീർച്ചയായും. {ref}-ന് പുതിയ തീയതി ഏതാണ്?",
        "ask_reschedule_time": "{date}-ന് ഏത് സമയം വേണം?",
        "reschedule_done": (
            "എല്ലാം പുതുക്കി, {name}! {ref} ഇപ്പോൾ {date} {time}-ന്. ഡ്രൈവർമാരോട് "
            "വീണ്ടും ചോദിച്ച് സ്ഥിരീകരണം കിട്ടുമ്പോൾ സന്ദേശം അയക്കും."
        ),
        "booking_not_found": "ഈ ചാറ്റിൽ സജീവമായ ബുക്കിംഗ് കണ്ടില്ല. പുതിയത് തുടങ്ങാമോ?",
        "fallback_unknown": (
            "അതിൽ ഞാൻ ഊഹിക്കില്ല. നിങ്ങളുടെ ചോദ്യം ടീമിനായി കുറിച്ചു — "
            "അവർ മറുപടി നൽകും. അതുവരെ ബുക്കിംഗിനായി ഞാൻ ഇവിടെയുണ്ട്."
        ),
        "fallback_handoff": "നിങ്ങൾക്ക് ഒരു മനുഷ്യനുമായി സംസാരിക്കണമെന്ന് ടീമിനെ അറിയിച്ചു. അവർ കഴിയുന്നത്ര വേഗം നോക്കും.",
        "not_understood": "ക്ഷമിക്കണം, കാര്യം പൂർണ്ണമായി മനസ്സിലായില്ല. {hint}",
        "ask_anything_else": "മറ്റെന്തെങ്കിലും സഹായം വേണോ?",
        "thanks": "നന്ദി, {name}. 🍦",
        "contact_team": "ഞങ്ങളുടെ ടീം പ്രവർത്തിക്കുന്നു — കഴിയുന്നത്ര വേഗം ഇവിടെ ബന്ധപ്പെടും.",
        "new_booking": "മറ്റൊരു വാൻ ബുക്ക് ചെയ്യാൻ സന്തോഷം. പുതിയ തുടക്കം — ആഘോഷത്തിന്റെ തീയതി ഏതാണ്?",
        "outside_uae_short": (
            "ഈ സ്ഥലം യുഎഇക്ക് പുറത്താണ്, അവിടെ വാൻ ബുക്ക് ചെയ്യാൻ കഴിയില്ല. "
            "യുഎഇയിൽ വിലാസമുണ്ടെങ്കിൽ സന്തോഷത്തോടെ പരിശോധിക്കാം."
        ),
        "language_changed": "കുഴപ്പമില്ല — നമുക്ക് മലയാളത്തിൽ തുടരാം. 💛",
        "status_pending": "നിങ്ങളുടെ അഭ്യർത്ഥന {ref} {date} {time}-ന് ഡ്രൈവർമാരുടെ പക്കലുണ്ട്. ആരെങ്കിലും സ്വീകരിച്ചാൽ സന്ദേശം അയക്കും.",
        "status_confirmed": "സന്തോഷവാർത്ത — {ref} {driver}-മായി {date} {time}-ന് സ്ഥിരീകരിച്ചു. 🍦",
        "status_cancelled": "{ref} റദ്ദാക്കി. വീണ്ടും ബുക്ക് ചെയ്യണമെങ്കിൽ പറയൂ.",
        "status_awaiting": "{ref}-നായി {date} {time}-നെക്കുറിച്ച് ഞാൻ ചോദിച്ചു. സ്ഥിരീകരിക്കാൻ “അതെ” എന്ന് മറുപടി നൽകൂ.",
        "slot_morning": "രാവിലെ (10:00–12:00)",
        "slot_midday": "ഉച്ചയ്ക്ക് (12:00–14:00)",
        "slot_afternoon": "ഉച്ചകഴിഞ്ഞ് (14:00–16:00)",
        "slot_late_afternoon": "വൈകുന്നേരത്തോട് (16:00–18:00)",
        "slot_evening": "വൈകുന്നേരം (18:00–20:00)",
        "slot_night": "രാത്രി (20:00–22:00)",
    },
    "ta": {
        "language_prompt": (
            "வணக்கம்! 🍦 நீங்கள் வந்ததில் மிக மகிழ்ச்சி. பேச்சைத் தொடங்கும் முன், "
            "எந்த மொழியில் பேச விரும்புகிறீர்கள்?\n\n{menu}\n\nமொழியின் பெயரையோ எண்ணையோ அனுப்புங்கள் — எளிதானது."
        ),
        "language_set": "அருமை — நாம் தமிழில் பேசுவோம். 💛",
        "greeting": "வணக்கம்! 🍦 உங்கள் செய்தி கேட்டதில் மகிழ்ச்சி. இன்று எப்படி உதவலாம்?",
        "greeting_return": (
            "மீண்டும் வரவேற்கிறோம், {name}! 🍦 மீண்டும் பார்த்ததில் மகிழ்ச்சி. "
            "புதிய வேன் புக் செய்யலாமா, அல்லது வேறு உதவி வேண்டுமா?"
        ),
        "ask_name": "இனிப்பான விஷயத்திற்கு முன் — உங்களை என்ன அழைக்கலாம்?",
        "name_thanks": "நன்றி, {name}. உங்களைப் பார்த்ததில் மிக மகிழ்ச்சி. 😊",
        "ask_location": (
            "கொண்டாட்டம் எங்கே நடக்கிறது? வாட்ஸ்அப் இருப்பிட முள் 📍 அனுப்பலாம், "
            "கூகுள் மேப்ஸ் இணைப்பை ஒட்டலாம், அல்லது வில்லா/வீட்டு எண் மற்றும் பகுதியை தட்டச்சு செய்யலாம்."
        ),
        "ask_location_again": (
            "பிரச்சனை இல்லை. இருப்பிடத்தை மீண்டும் அனுப்புங்கள் — வாட்ஸ்அப் முள், கூகுள் மேப்ஸ் இணைப்பு, "
            "அல்லது வில்லா/வீட்டு எண் மற்றும் பகுதியுடன் முகவரி."
        ),
        "location_outside_uae": (
            "பகிர்ந்ததற்கு நன்றி. உண்மையைச் சொல்ல வேண்டும் — இந்த முள் யுஏஇக்கு வெளியே இருப்பதாகத் தெரிகிறது, "
            "எங்கள் வேன்கள் தற்போது யுஏஇயில் மட்டுமே சேவை செய்கின்றன. நிறைவேற்ற முடியாத புக்கிங்கை "
            "எடுப்பதை விட நேரடியாகச் சொல்வதே நல்லது. யுஏஇ முகவரி இருந்தால் அனுப்புங்கள், நான் சரிபார்க்கிறேன்."
        ),
        "location_needs_review": (
            "இருப்பிடம் கிடைத்தது. இங்கிருந்து அந்தப் பகுதியை உறுதிப்படுத்த முடியவில்லை, எனவே ஊகிக்காமல் "
            "எங்கள் குழுவினர் நேரடியாகச் சரிபார்க்க அனுப்புகிறேன். எந்த உறுதிமொழிக்கும் முன் அவர்கள் உறுதிப்படுத்துவார்கள். சரியா?"
        ),
        "location_serviceable": "இது எங்கள் சேவைப் பகுதியில் ({area}) உள்ளது — அருமை!",
        "confirm_location": "உறுதிப்படுத்த மட்டும் — வேன் இங்கே வரும்: {address}. சரியா?",
        "location_corrected": "திருத்தியதற்கு நன்றி. மீண்டும் முயற்சிப்போம் — வேன் சரியாக எங்கே வர வேண்டும்?",
        "ask_headcount": "எத்தனை அன்பான மக்களுக்கு ஐஸ்க்ரீம் கொண்டு வர வேண்டும்?",
        "headcount_invalid": "எண்ணிக்கை தெளிவாகப் புரியவில்லை. ஏறக்குறைய எத்தனை விருந்தினர்கள்?",
        "ask_date": (
            "கொண்டாட்டத்தின் தேதி என்ன? “இந்த வெள்ளிக்கிழமை”, “25 டிசம்பர்” "
            "அல்லது “12/12/2026” எனச் சொல்லலாம்."
        ),
        "date_invalid": "தேதியைத் தெளிவாகப் படிக்க முடியவில்லை. வேறு விதமாகச் சொல்லுங்கள் — “இந்த வெள்ளிக்கிழமை”, “25 டிசம்பர்” அல்லது “12/12/2026”?",
        "ask_time": "எந்த நேரம் வசதி? எங்கள் நேரங்கள்:\n{slots}\n\n“மாலை” அல்லது “7 மணி” எனவும் சொல்லலாம்.",
        "time_invalid": "நேரம் புரியவில்லை. எந்தப் பகுதி சிறந்தது — காலை, மதியம், மாலை அல்லது இரவு?",
        "review_header": "இதுவரை இதுதான்:",
        "review_footer": "இந்தக் கோரிக்கையை எங்கள் ஓட்டுநர்களுக்கு அனுப்பலாமா?",
        "confirm_yes_hint": "ஆம் / இல்லை",
        "summary_name": "பெயர்",
        "summary_location": "இடம்",
        "summary_headcount": "விருந்தினர்கள்",
        "summary_date": "தேதி",
        "summary_time": "நேரம்",
        "change_what": (
            "நிச்சயமாக — எதை மாற்ற வேண்டும் என்று சொல்லுங்கள் (தேதி, நேரம், "
            "விருந்தினர்கள் அல்லது இடம்), அல்லது நிறுத்த “ரத்து” எனச் சொல்லுங்கள்."
        ),
        "submitted_pending": (
            "உங்கள் கோரிக்கை பதிவாகிவிட்டது, {name}! 🍦 இப்போது ஓட்டுநர்களுக்கு அனுப்பிவிட்டேன். "
            "யாராவது சம்மதித்தால் இங்கே செய்தி அனுப்புவேன். யாரும் இல்லையென்றால் உண்மையைச் சொல்லி "
            "வேறு நேரம் தருவேன் — ஊகம் இல்லை, வாக்கு."
        ),
        "submitted_no_driver": (
            "உங்கள் கோரிக்கை பாதுகாப்பாக உள்ளது, {name}, ஆனால் உண்மையைச் சொல்ல வேண்டும்: {date} {time}-க்கு "
            "எந்த ஓட்டுநரும் இல்லை. எங்கள் குழுவுக்கு அடையாளம் வைத்துள்ளேன். அவர்கள் வேறு வேன் அல்லது நேரம் தேடுவார்கள் — "
            "வேறு தேதியோ நேரமோ சரியா?"
        ),
        "driver_confirmed": (
            "மகிழ்ச்சியான செய்தி, {name}! 🍦 எங்கள் ஓட்டுநர் {driver} {date} {time}-க்கு உறுதிப்படுத்திவிட்டார். "
            "வேன் {address}-க்கு வரும். இங்கே தகவல் தருவோம், கொண்டாட்டத்திற்கு ஒரு நாள் முன் ஐஸ்க்ரீம் வேன் ஒதுக்கப்படும்."
        ),
        "driver_reschedule": (
            "மன்னிக்கவும், {name} — எங்கள் ஓட்டுநரால் {date} {time}-க்கு வர முடியவில்லை. எங்கள் குழுவுக்கு "
            "தெரிவித்துவிட்டேன், வேறு வேன் அல்லது நேரம் தேடுவோம். வேறு தேதியோ நேரமோ முயற்சிக்கலாமா?"
        ),
        "no_driver_yet": "{date} {time}-க்கு ஓட்டுநர்களிடம் இன்னும் கேட்டுக்கொண்டிருக்கிறேன், {name}. ஊகிக்க மாட்டேன் — குழு வேலை செய்கிறது, தெரிந்ததும் உடனே செய்தி அனுப்புவேன்.",
        "availability_offer": "மகிழ்ச்சியான செய்தி, {name}! {date} {time}-க்கு ஒரு ஓட்டுநர் கிடைக்கிறார். உங்கள் புக்கிங்கை உறுதிப்படுத்தலாமா?",
        "availability_confirmed": "சரி — உறுதிப்படுத்திவிட்டேன். ஓட்டுநர் {driver} {date} {time}-க்கு உங்களுடன் இருப்பார். 🍦",
        "cancelled": "முடிந்தது, {name} — {ref} ரத்து செய்துவிட்டேன். எந்தத் தொந்தரவும் இல்லை. வேறு நாள் புக் செய்ய வேண்டுமானால் நான் இங்கே இருக்கிறேன். 🍦",
        "cancel_confirm": "உறுதிப்படுத்த — {ref} ({date} {time}) ரத்து செய்யலாமா?",
        "cancel_hint": "ஆம், ரத்து செய் / இல்லை, வைத்திரு",
        "ask_reschedule_date": "நிச்சயமாக. {ref}-க்கு புதிய தேதி என்ன?",
        "ask_reschedule_time": "{date}-க்கு எந்த நேரம் வேண்டும்?",
        "reschedule_done": "எல்லாம் புதுப்பிக்கப்பட்டது, {name}! {ref} இப்போது {date} {time}-க்கு. ஓட்டுநர்களிடம் மீண்டும் கேட்டு உறுதியானதும் செய்தி அனுப்புவேன்.",
        "booking_not_found": "இந்த அரட்டையில் செயலில் உள்ள புக்கிங் இல்லை. புதியதைத் தொடங்கலாமா?",
        "fallback_unknown": "அதைப் பற்றி ஊகிக்க மாட்டேன். உங்கள் கேள்வியை குழுவுக்காகக் குறித்துவிட்டேன் — அவர்கள் பதில் தருவார்கள். அதுவரை புக்கிங்கிற்காக நான் இங்கே இருக்கிறேன்.",
        "fallback_handoff": "நீங்கள் ஒரு மனிதரிடம் பேச விரும்புவதை குழுவுக்குத் தெரிவித்துவிட்டேன். அவர்கள் விரைவில் பார்ப்பார்கள்.",
        "not_understood": "மன்னிக்கவும், விஷயம் முழுமையாகப் புரியவில்லை. {hint}",
        "ask_anything_else": "வேறு ஏதாவது உதவி வேண்டுமா?",
        "thanks": "நன்றி, {name}. 🍦",
        "contact_team": "எங்கள் குழு வேலை செய்கிறது — விரைவில் இங்கே தொடர்பு கொள்ளும்.",
        "new_booking": "மற்றொரு வேன் புக் செய்ய மகிழ்ச்சி. புதிய தொடக்கம் — கொண்டாட்டத்தின் தேதி என்ன?",
        "outside_uae_short": "இந்த இடம் யுஏஇக்கு வெளியே உள்ளது, அங்கு வேன் புக் செய்ய முடியாது. யுஏஇ முகவரி இருந்தால் மகிழ்ச்சியுடன் சரிபார்ப்பேன்.",
        "language_changed": "பிரச்சனை இல்லை — நாம் தமிழில் தொடர்வோம். 💛",
        "status_pending": "உங்கள் கோரிக்கை {ref} {date} {time}-க்கு ஓட்டுநர்களிடம் உள்ளது. யாராவது ஏற்றதும் செய்தி அனுப்புவேன்.",
        "status_confirmed": "மகிழ்ச்சியான செய்தி — {ref} {driver} உடன் {date} {time}-க்கு உறுதி. 🍦",
        "status_cancelled": "{ref} ரத்து செய்யப்பட்டது. மீண்டும் புக் செய்ய வேண்டுமானால் சொல்லுங்கள்.",
        "status_awaiting": "{ref}-க்காக {date} {time} பற்றி கேட்டுள்ளேன். உறுதிப்படுத்த “ஆம்” என்று பதிலளிக்கவும்.",
        "slot_morning": "காலை (10:00–12:00)",
        "slot_midday": "மதியம் (12:00–14:00)",
        "slot_afternoon": "பிற்பகல் (14:00–16:00)",
        "slot_late_afternoon": "மாலை நெருக்கம் (16:00–18:00)",
        "slot_evening": "மாலை (18:00–20:00)",
        "slot_night": "இரவு (20:00–22:00)",
    },
    "bn": {
        "language_prompt": (
            "নমস্কার! 🍦 আপনি এসেছেন জেনে খুব ভালো লাগল। কথা শুরু করার আগে, "
            "আপনি কোন ভাষায় কথা বলতে চান?\n\n{menu}\n\nভাষার নাম বা নম্বর লিখুন — যেটা সহজ।"
        ),
        "language_set": "দারুণ — আমরা বাংলায় কথা বলব। 💛",
        "greeting": "হ্যালো! 🍦 আপনার কথা শুনে খুব ভালো লাগল। আজ কীভাবে সাহায্য করতে পারি?",
        "greeting_return": "আবার স্বাগতম, {name}! 🍦 আপনাকে আবার দেখে ভালো লাগল। নতুন ভ্যান বুক করব, নাকি অন্য কিছু সাহায্য দরকার?",
        "ask_name": "মিষ্টি কথার আগে — আপনাকে কী বলে ডাকব?",
        "name_thanks": "ধন্যবাদ, {name}। আপনার সাথে পরিচিত হয়ে খুব ভালো লাগল। 😊",
        "ask_location": (
            "অনুষ্ঠান কোথায় হচ্ছে? আপনি হোয়াটসঅ্যাপ লোকেশন পিন 📍 পাঠাতে পারেন, "
            "গুগল ম্যাপস লিংক পেস্ট করতে পারেন, বা ঠিকানা লিখতে পারেন (ভিলা/বাড়ি নম্বর ও এলাকা)।"
        ),
        "ask_location_again": (
            "কোনো সমস্যা নেই। আবার লোকেশন পাঠান — হোয়াটসঅ্যাপ পিন, গুগল ম্যাপস লিংক, "
            "বা ভিলা/বাড়ি নম্বর ও এলাকাসহ ঠিকানা।"
        ),
        "location_outside_uae": (
            "শেয়ার করার জন্য ধন্যবাদ। সত্যি বলতে হবে — এই পিনটি সংযুক্ত আরব আমিরাতের বাইরে মনে হচ্ছে, "
            "আর আমাদের ভ্যান এখন শুধু আমিরাতেই সেবা দেয়। যে বুকিং রাখতে পারব না, সেটা নেওয়ার চেয়ে "
            "সরাসরি বলা ভালো। যদি আমিরাতে ঠিকানা থাকে, পাঠান, আমি যাচাই করব।"
        ),
        "location_needs_review": (
            "লোকেশন পেয়েছি। এখান থেকে ওই এলাকা নিশ্চিত করতে পারছি না, তাই অনুমান না করে "
            "আমাদের টিমকে নিজে যাচাই করতে পাঠাচ্ছি। কোনো প্রতিশ্রুতির আগে তারা নিশ্চিত করবে। ঠিক আছে?"
        ),
        "location_serviceable": "এটি আমাদের সেবা এলাকার ({area}) মধ্যে — দারুণ!",
        "confirm_location": "শুধু নিশ্চিত করতে — আমরা ভ্যান এখানে পাঠাব: {address}। ঠিক আছে?",
        "location_corrected": "সংশোধনের জন্য ধন্যবাদ। আবার চেষ্টা করি — ভ্যান ঠিক কোথায় আসবে?",
        "ask_headcount": "কতজন প্রিয় মানুষের জন্য আইসক্রিম নিয়ে আসব?",
        "headcount_invalid": "সংখ্যাটা পরিষ্কার বুঝিনি। আনুমানিক কতজন অতিথি থাকবেন?",
        "ask_date": "অনুষ্ঠানের তারিখ কী? আপনি বলতে পারেন “এই শুক্রবার”, “২৫ ডিসেম্বর” বা “12/12/2026”।",
        "date_invalid": "তারিখটা পরিষ্কার পড়তে পারিনি। অন্যভাবে বলুন — যেমন “এই শুক্রবার”, “২৫ ডিসেম্বর” বা “12/12/2026”?",
        "ask_time": "কোন সময় সুবিধা? আমাদের সময়গুলো:\n{slots}\n\nআপনি “সন্ধ্যা” বা “৭টা” বলতেও পারেন।",
        "time_invalid": "সময়টা বুঝিনি। কোন অংশ ভালো — সকাল, দুপুর, সন্ধ্যা নাকি রাত?",
        "review_header": "এখন পর্যন্ত যা আছে:",
        "review_footer": "এই অনুরোধটি আমাদের ড্রাইভারদের পাঠাব?",
        "confirm_yes_hint": "হ্যাঁ / না",
        "summary_name": "নাম",
        "summary_location": "স্থান",
        "summary_headcount": "অতিথি",
        "summary_date": "তারিখ",
        "summary_time": "সময়",
        "change_what": "অবশ্যই — কী বদলাতে চান বলুন (তারিখ, সময়, অতিথি বা স্থান), অথবা থামতে “বাতিল” বলুন।",
        "submitted_pending": (
            "আপনার অনুরোধ নথিভুক্ত হয়েছে, {name}! 🍦 এখনই ড্রাইভারদের পাঠিয়েছি। "
            "কেউ রাজি হলে এখানেই বার্তা দেব। কেউ না থাকলে সত্যি বলব এবং অন্য সময় দেব — "
            "কোনো অনুমান নয়, কথা দিলাম।"
        ),
        "submitted_no_driver": (
            "আপনার অনুরোধ সংরক্ষিত আছে, {name}, তবে সত্যি বলতে হবে: {date} তারিখে {time}-এ কোনো ড্রাইভার "
            "খালি নেই। আমাদের টিমের জন্য চিহ্ন দিয়েছি। তারা অন্য ভ্যান বা সময় খুঁজবে — "
            "অন্য তারিখ বা সময় ভালো হবে?"
        ),
        "driver_confirmed": (
            "সুখবর, {name}! 🍦 আমাদের ড্রাইভার {driver} {date} তারিখে {time}-এ নিশ্চিত করেছেন। "
            "ভ্যান {address}-এ আসবে। আমরা এখানে জানাব, আর অনুষ্ঠানের একদিন আগে আইসক্রিম ভ্যান নির্ধারিত হবে।"
        ),
        "driver_reschedule": (
            "আন্তরিক দুঃখিত, {name} — আমাদের ড্রাইভার {date} তারিখে {time}-এ আসতে পারবেন না। আমাদের টিমকে "
            "জানিয়েছি, আমরা অন্য ভ্যান বা সময় খুঁজব। অন্য তারিখ বা সময় চেষ্টা করতে চান?"
        ),
        "no_driver_yet": "{date} তারিখে {time}-এর জন্য আমি এখনও ড্রাইভারদের জিজ্ঞাসা করছি, {name}। অনুমান করব না — টিম কাজ করছে, জানামাত্রই বার্তা দেব।",
        "availability_offer": "সুখবর, {name}! {date} তারিখে {time}-এ একজন ড্রাইভার পাওয়া যাচ্ছে। আপনার বুকিং নিশ্চিত করব?",
        "availability_confirmed": "ঠিক আছে — নিশ্চিত করেছি। ড্রাইভার {driver} {date} তারিখে {time}-এ আপনার সাথে থাকবেন। 🍦",
        "cancelled": "হয়ে গেছে, {name} — আমি {ref} বাতিল করেছি। কোনো চাপ নেই। অন্য দিন বুক করতে চাইলে আমি এখানেই আছি। 🍦",
        "cancel_confirm": "শুধু নিশ্চিত করতে — {ref} ({date} {time}) বাতিল করব?",
        "cancel_hint": "হ্যাঁ, বাতিল করুন / না, রাখুন",
        "ask_reschedule_date": "অবশ্যই। {ref}-এর জন্য নতুন তারিখ কী?",
        "ask_reschedule_time": "{date} তারিখে কোন সময় চান?",
        "reschedule_done": "সব আপডেট হয়েছে, {name}! {ref} এখন {date} তারিখে {time}-এ। আবার ড্রাইভারদের জিজ্ঞাসা করব এবং নিশ্চিত হলেই বার্তা দেব।",
        "booking_not_found": "এই চ্যাটে কোনো সক্রিয় বুকিং পাইনি। নতুন শুরু করব?",
        "fallback_unknown": "ওই বিষয়ে অনুমান করব না। আপনার প্রশ্ন টিমের জন্য নোট করেছি — তারা উত্তর দেবে। ততক্ষণ বুকিংয়ের জন্য আমি এখানে আছি।",
        "fallback_handoff": "আপনি মানুষের সাথে কথা বলতে চান বলে টিমকে জানিয়েছি। তারা যত দ্রুত সম্ভব দেখবে।",
        "not_understood": "দুঃখিত, কথাটা পুরোপুরি বুঝিনি। {hint}",
        "ask_anything_else": "আর কিছু সাহায্য দরকার?",
        "thanks": "ধন্যবাদ, {name}। 🍦",
        "contact_team": "আমাদের টিম কাজ করছে — যত দ্রুত সম্ভব এখানে যোগাযোগ করবে।",
        "new_booking": "আরেকটি ভ্যান বুক করতে আনন্দের সাথে সাহায্য করব। নতুন শুরু — অনুষ্ঠানের তারিখ কী?",
        "outside_uae_short": "এই স্থান আমিরাতের বাইরে, তাই সেখানে ভ্যান বুক করা যাবে না। আমিরাতে ঠিকানা থাকলে আনন্দের সাথে যাচাই করব।",
        "language_changed": "কোনো সমস্যা নেই — আমরা বাংলায় চালিয়ে যাব। 💛",
        "status_pending": "আপনার অনুরোধ {ref} {date} তারিখে {time}-এর জন্য ড্রাইভারদের কাছে আছে। কেউ গ্রহণ করলেই বার্তা দেব।",
        "status_confirmed": "সুখবর — {ref} {driver}-এর সাথে {date} তারিখে {time}-এ নিশ্চিত। 🍦",
        "status_cancelled": "{ref} বাতিল হয়েছে। আবার বুক করতে চাইলে শুধু বলুন।",
        "status_awaiting": "{ref}-এর জন্য {date} তারিখে {time} নিয়ে জিজ্ঞাসা করেছি। নিশ্চিত করতে “হ্যাঁ” লিখুন।",
        "slot_morning": "সকাল (10:00–12:00)",
        "slot_midday": "দুপুর (12:00–14:00)",
        "slot_afternoon": "বিকেল (14:00–16:00)",
        "slot_late_afternoon": "বিকেল শেষে (16:00–18:00)",
        "slot_evening": "সন্ধ্যা (18:00–20:00)",
        "slot_night": "রাত (20:00–22:00)",
    },
    "tl": {
        "language_prompt": (
            "Kumusta! 🍦 Natutuwa akong narito ka. Bago tayo magsimula, anong wika ang "
            "gusto mong gamitin?\n\n{menu}\n\nI-reply lang ang pangalan o numero — kung alin ang mas madali."
        ),
        "language_set": "Ayos — mag-uusap tayo sa Tagalog. 💛",
        "greeting": "Kumusta! 🍦 Ang saya na narinig kita. Paano ako makakatulong ngayon?",
        "greeting_return": "Maligayang pagbabalik, {name}! 🍦 Sarap ka muling makita. Mag-book ba tayo ng panibagong van, o may iba akong matutulungan?",
        "ask_name": "Bago ang masarap na bahagi — ano ang gusto mong itawag ko sa iyo?",
        "name_thanks": "Salamat, {name}. Sarap kang makilala. 😊",
        "ask_location": (
            "Saan gaganapin ang handaan? Maaari kang magpadala ng WhatsApp location pin 📍, "
            "mag-paste ng Google Maps link, o i-type ang address (villa/house number at area)."
        ),
        "ask_location_again": (
            "Walang problema. Paki-share muli ang location — WhatsApp pin, Google Maps link, "
            "o address kasama ang villa/house number at area."
        ),
        "location_outside_uae": (
            "Salamat sa pag-share. Kailangan kong maging tapat — mukhang nasa labas ng UAE ang pin na ito, "
            "at ang mga van namin ay UAE lang ang pinaglilingkuran sa ngayon. Mas mabuting sabihin ko agad "
            "kaysa tumanggap ng booking na hindi namin matutupad. Kung may UAE address ka, ipadala mo at "
            "titingnan ko."
        ),
        "location_needs_review": (
            "Nakuha ko ang location. Hindi ko makumpirma ang eksaktong area mula rito, kaya sa halip na "
            "maghula, ipapa-check ko ito sa aming team nang personal. Kukumpirmahin nila bago tayo mangako. Okay lang ba?"
        ),
        "location_serviceable": "Nasa service area kami para riyan ({area}) — ayos!",
        "confirm_location": "Para lang makasiguro — dadalhin namin ang van sa: {address}. Tama ba?",
        "location_corrected": "Salamat sa pagwawasto. Subukan natin muli — saan eksaktong dadating ang van?",
        "ask_headcount": "Para sa ilang mabubuting tao ang ice cream namin?",
        "headcount_invalid": "Hindi ko masyadong nakuha ang bilang. Mga ilang bisita ang inaasahan mo?",
        "ask_date": "Anong petsa ang handaan? Maaari mong sabihin ang “ngayong Biyernes”, “25 Disyembre” o “12/12/2026”.",
        "date_invalid": "Hindi ko malinaw na nabasa ang petsa. Paki-sabi sa ibang paraan — halimbawa “ngayong Biyernes”, “25 Disyembre” o “12/12/2026”?",
        "ask_time": "Anong oras ang komportable sa iyo? Ito ang mga window namin:\n{slots}\n\nMaaari mong sabihin ang “gabi” o “7pm”.",
        "time_invalid": "Hindi ko nakuha ang oras. Alin ang mas okay — umaga, tanghali, hapon o gabi?",
        "review_header": "Ito ang mayroon ako sa ngayon:",
        "review_footer": "Ipadala ko na ba ito sa mga driver namin?",
        "confirm_yes_hint": "Oo / Hindi",
        "summary_name": "Pangalan",
        "summary_location": "Lokasyon",
        "summary_headcount": "Mga bisita",
        "summary_date": "Petsa",
        "summary_time": "Oras",
        "change_what": "Sige — sabihin mo kung ano ang babaguhin (petsa, oras, bisita o lokasyon), o sabihing “cancel” kung ayaw mo nang ituloy.",
        "submitted_pending": (
            "Nakuha na ang request mo, {name}! 🍦 Pinadala ko na sa mga driver. Kapag may sumagot ng oo, "
            "magme-message ako agad dito. Kung walang available, magsasabi ako ng totoo at mag-aalok ng ibang oras — "
            "walang hula, pangako."
        ),
        "submitted_no_driver": (
            "Nai-save ang request mo, {name}, pero kailangan kong maging tapat: walang driver na available sa "
            "{date} nang {time} sa ngayon. Minarkahan ko ito para sa aming team. Hahanap sila ng ibang van o oras — "
            "may ibang petsa o oras ka bang mas gusto?"
        ),
        "driver_confirmed": (
            "Napakagandang balita, {name}! 🍦 Kumpirmado ang driver naming si {driver} para sa {date}, {time}. "
            "Pupunta ang van sa {address}. Magme-message kami dito, at isang araw bago ang event ay itatalaga ang ice cream van."
        ),
        "driver_reschedule": (
            "Pasensya na talaga, {name} — hindi makakapunta ang driver namin sa {date} nang {time}. Na-flag ko na "
            "sa team at hahanap kami ng ibang van o oras na akma. Gusto mo bang subukan ang ibang petsa o oras?"
        ),
        "no_driver_yet": "Tinitignan ko pa ang mga driver para sa {date} nang {time}, {name}. Ayokong maghula — ginagawa na ito ng team at magme-message ako agad kapag alam ko na.",
        "availability_offer": "May magandang balita, {name}! May driver na available sa {date} nang {time}. Ituloy ko na ba ang booking mo?",
        "availability_confirmed": "Ayos — kumpirmado na. Ang driver naming si {driver} ay makakasama mo sa {date} nang {time}. 🍦",
        "cancelled": "Tapos, {name} — kinansela ko ang {ref}. Walang problema. Kung gusto mong mag-book sa ibang araw, nandito lang ako. 🍦",
        "cancel_confirm": "Para makasiguro — kanselahin ko ba ang {ref} para sa {date} nang {time}?",
        "cancel_hint": "Oo, kanselahin / Hindi, ituloy",
        "ask_reschedule_date": "Sige. Anong bagong petsa ang gusto mo para sa {ref}?",
        "ask_reschedule_time": "At anong oras ang gusto mo sa {date}?",
        "reschedule_done": "Na-update lahat, {name}! Ang {ref} ay {date} nang {time} na. Titingnan ko ulit ang mga driver at magme-message kapag kumpirmado.",
        "booking_not_found": "Wala akong makitang active booking sa chat na ito. Simulan ba natin ang bago?",
        "fallback_unknown": "Ayokong maghula tungkol diyan. Na-note ko ang tanong mo para sa team — sasagot sila. Habang naghihintay, nandito ako para sa booking mo.",
        "fallback_handoff": "Sinabihan ko na ang team na gusto mong kausapin ang tao. Titingnan nila ito sa lalong madaling panahon.",
        "not_understood": "Pasensya na, hindi ko masyadong nakuha. {hint}",
        "ask_anything_else": "May iba pa ba akong matutulungan?",
        "thanks": "Salamat, {name}. 🍦",
        "contact_team": "Ginagawa na ito ng team — makikipag-ugnayan sila dito sa lalong madaling panahon.",
        "new_booking": "Ikakatuwa kong mag-book ng panibagong van. Bagong simula — anong petsa ang handaan?",
        "outside_uae_short": "Nasa labas ng UAE ang lokasyong iyon, kaya hindi ako makakapag-book doon. Kung may UAE address ka, ikakatuwa kong tingnan.",
        "language_changed": "Walang problema — magpapatuloy tayo sa Tagalog. 💛",
        "status_pending": "Ang request mo na {ref} ay nasa mga driver para sa {date} nang {time}. Magme-message ako kapag may tumanggap.",
        "status_confirmed": "Magandang balita — kumpirmado ang {ref} kay {driver} para sa {date} nang {time}. 🍦",
        "status_cancelled": "Kinansela ang {ref}. Kung gusto mong mag-book muli, sabihin lang.",
        "status_awaiting": "Tinanong kita tungkol sa {date} nang {time} para sa {ref}. I-reply ang oo kung gusto mong kumpirmahin.",
        "slot_morning": "umaga (10:00–12:00)",
        "slot_midday": "tanghali (12:00–14:00)",
        "slot_afternoon": "hapon (14:00–16:00)",
        "slot_late_afternoon": "huling hapon (16:00–18:00)",
        "slot_evening": "gabi (18:00–20:00)",
        "slot_night": "huling gabi (20:00–22:00)",
    },
}


_EXTRA_MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "name_invalid": "Sorry, I didn't quite catch your name. Just your first name is perfect. 😊",
        "change_applied": "All updated! I've changed the {fields}. Here's where we are:",
        "change_checking_drivers": (
            "Since this changes the plan, I'm checking with our drivers again. I'll message you "
            "the moment it's confirmed — no guessing. 🍦"
        ),
        "resend_sent": (
            "I've sent your request to our drivers again. I'll message you the moment someone "
            "accepts — no guessing. 🍦"
        ),
        "resend_no_driver": (
            "I checked again, but no driver has picked this up yet. I've flagged it for our team "
            "so a real person can help — I won't pretend it's confirmed. 🍦"
        ),
        "new_booking_location": (
            "I'd love to help with another van. 🍦 Where is the new celebration happening?"
        ),
        "date_past": (
            "That date has already passed, so I can't book it. Could you share a future date — "
            "for example “this Friday” or “25 December”?"
        ),
        "handoff_pending": (
            "A member of our Oasis team has been asked to help you and will reply here shortly. "
            "If you'd rather continue with me, just say “cancel”."
        ),
        "handoff_resume": "No problem — we're back together. Is there anything else I can help with?",
    },
    "ar": {
        "name_invalid": "عذراً، لم أفهم اسمك تماماً. يكفي الاسم الأول. 😊",
        "change_applied": "تم التحديث! غيّرت {fields}. هذا ملخص الحجز:",
        "change_checking_drivers": (
            "بما أن الخطة تغيّرت، سأتحقق من سائقينا مرة أخرى. سأخبرك فور التأكيد — بدون تخمين. 🍦"
        ),
        "resend_sent": (
            "أرسلت طلبك إلى سائقينا مرة أخرى. سأخبرك فور قبول أحدهم — بدون تخمين. 🍦"
        ),
        "resend_no_driver": (
            "تحققت مرة أخرى، لكن لم يتوفر سائق بعد. أبلغت فريقنا ليتابع الأمر شخصياً — "
            "لن أدّعي أنه مؤكد. 🍦"
        ),
        "new_booking_location": "يسعدني مساعدتك بفان آخر. 🍦 أين سيقام الاحتفال الجديد؟",
    },
    "ur": {
        "name_invalid": "معاف کیجیے، میں آپ کا نام ٹھیک سے نہیں سمجھا۔ پہلا نام کافی ہے۔ 😊",
        "change_applied": "سب اپ ڈیٹ ہو گیا! میں نے {fields} تبدیل کر دیا ہے۔ یہ رہا خلاصہ:",
        "change_checking_drivers": (
            "چونکہ منصوبہ بدل گیا ہے، میں دوبارہ ڈرائیوروں سے تصدیق کر رہا ہوں۔ تصدیق ہوتے ہی "
            "بتاؤں گا — اندازہ نہیں لگاؤں گا۔ 🍦"
        ),
        "resend_sent": (
            "میں نے آپ کی درخواست دوبارہ ہمارے ڈرائیوروں کو بھیج دی ہے۔ جیسے ہی کوئی قبول کرے گا "
            "میں بتاؤں گا — اندازہ نہیں لگاؤں گا۔ 🍦"
        ),
        "resend_no_driver": (
            "میں نے دوبارہ چیک کیا، لیکن ابھی تک کوئی ڈرائیور دستیاب نہیں۔ میں نے ٹیم کو بتا دیا "
            "ہے تاکہ کوئی شخص خود دیکھے — میں جھوٹی تصدیق نہیں کروں گا۔ 🍦"
        ),
        "new_booking_location": "مجھے ایک اور وین میں مدد کرنے میں خوشی ہوگی۔ 🍦 نئی تقریب کہاں ہو رہی ہے؟",
    },
    "hi": {
        "name_invalid": "माफ़ कीजिए, मैं आपका नाम ठीक से नहीं समझ पाया। सिर्फ़ पहला नाम बता दीजिए। 😊",
        "change_applied": "सब अपडेट हो गया! मैंने {fields} बदल दिया है। यह रहा सारांश:",
        "change_checking_drivers": (
            "चूँकि योजना बदल गई है, मैं दोबारा ड्राइवरों से पुष्टि कर रहा हूँ। पुष्टि होते ही "
            "बताऊँगा — अंदाज़ा नहीं लगाऊँगा। 🍦"
        ),
        "resend_sent": (
            "मैंने आपका अनुरोध दोबारा हमारे ड्राइवरों को भेज दिया है। जैसे ही कोई स्वीकार करेगा, "
            "मैं बता दूँगा — अंदाज़ा नहीं लगाऊँगा। 🍦"
        ),
        "resend_no_driver": (
            "मैंने दोबारा जाँच की, लेकिन अभी कोई ड्राइवर उपलब्ध नहीं है। मैंने टीम को बता दिया "
            "है ताकि कोई व्यक्ति देखे — मैं झूठी पुष्टि नहीं करूँगा। 🍦"
        ),
        "new_booking_location": "मुझे एक और वैन में मदद करने में खुशी होगी। 🍦 नया जश्न कहाँ हो रहा है?",
    },
    "ml": {
        "name_invalid": "ക്ഷമിക്കണം, നിങ്ങളുടെ പേര് കൃത്യമായി മനസ്സിലായില്ല. ആദ്യത്തെ പേര് മതി. 😊",
        "change_applied": "എല്ലാം അപ്ഡേറ്റ് ചെയ്തു! ഞാൻ {fields} മാറ്റി. ഇതാണ് ചുരുക്കം:",
        "change_checking_drivers": (
            "പ്ലാൻ മാറിയതിനാൽ ഞാൻ വീണ്ടും ഡ്രൈവർമാരോട് ചോദിക്കുന്നു. സ്ഥിരീകരിച്ചാൽ ഉടൻ "
            "അറിയിക്കാം — ഊഹിക്കില്ല. 🍦"
        ),
        "resend_sent": (
            "നിങ്ങളുടെ അഭ്യർത്ഥന ഞാൻ വീണ്ടും ഡ്രൈവർമാർക്ക് അയച്ചു. ആരെങ്കിലും സ്വീകരിച്ചാൽ "
            "ഉടൻ അറിയിക്കാം — ഊഹിക്കില്ല. 🍦"
        ),
        "resend_no_driver": (
            "വീണ്ടും പരിശോധിച്ചു, പക്ഷേ ഇപ്പോൾ ഡ്രൈവർ ലഭ്യമല്ല. ഒരു യഥാർത്ഥ വ്യക്തി "
            "നോക്കാൻ ടീമിനെ അറിയിച്ചു — സ്ഥിരീകരിച്ചതായി ഞാൻ നടിക്കില്ല. 🍦"
        ),
        "new_booking_location": "മറ്റൊരു വാൻ ബുക്ക് ചെയ്യാൻ സന്തോഷം. 🍦 പുതിയ ആഘോഷം എവിടെയാണ്?",
    },
    "ta": {
        "name_invalid": "மன்னிக்கவும், உங்கள் பெயர் சரியாகப் புரியவில்லை. முதல் பெயர் போதும். 😊",
        "change_applied": "எல்லாம் புதுப்பிக்கப்பட்டது! நான் {fields} மாற்றிவிட்டேன். இதோ சுருக்கம்:",
        "change_checking_drivers": (
            "திட்டம் மாறியதால், டிரைவர்களிடம் மீண்டும் சரிபார்க்கிறேன். உறுதியானதும் உடனே "
            "சொல்கிறேன் — ஊகிக்க மாட்டேன். 🍦"
        ),
        "resend_sent": (
            "உங்கள் கோரிக்கையை மீண்டும் டிரைவர்களுக்கு அனுப்பிவிட்டேன். யாராவது "
            "ஏற்றுக்கொண்டால் உடனே சொல்கிறேன் — ஊகிக்க மாட்டேன். 🍦"
        ),
        "resend_no_driver": (
            "மீண்டும் சரிபார்த்தேன், இன்னும் டிரைவர் கிடைக்கவில்லை. உண்மையான நபர் பார்க்க "
            "டீமுக்கு தெரிவித்துள்ளேன் — உறுதியானது போல் நடிக்க மாட்டேன். 🍦"
        ),
        "new_booking_location": "இன்னொரு வேனுக்கு உதவ மகிழ்ச்சி. 🍦 புதிய கொண்டாட்டம் எங்கே?",
    },
    "bn": {
        "name_invalid": "দুঃখিত, আপনার নাম ঠিক বুঝতে পারিনি। শুধু প্রথম নামই যথেষ্ট। 😊",
        "change_applied": "সব আপডেট হয়েছে! আমি {fields} পরিবর্তন করেছি। এই তো সারাংশ:",
        "change_checking_drivers": (
            "পরিকল্পনা বদলেছে বলে আমি আবার ড্রাইভারদের সাথে যাচাই করছি। নিশ্চিত হলে সাথে সাথে "
            "জানাব — অনুমান করব না। 🍦"
        ),
        "resend_sent": (
            "আমি আপনার অনুরোধ আবার আমাদের ড্রাইভারদের কাছে পাঠিয়েছি। কেউ গ্রহণ করলে সাথে সাথে "
            "জানাব — অনুমান করব না। 🍦"
        ),
        "resend_no_driver": (
            "আবার যাচাই করেছি, তবে এখনও কোনো ড্রাইভার পাওয়া যায়নি। একজন সত্যিকারের মানুষ দেখবে "
            "বলে টিমকে জানিয়েছি — নিশ্চিত হওয়ার ভান করব না। 🍦"
        ),
        "new_booking_location": "আরেকটি ভ্যানে সাহায্য করতে ভালো লাগবে। 🍦 নতুন অনুষ্ঠান কোথায়?",
    },
    "tl": {
        "name_invalid": (
            "Pasensya na, hindi ko masyadong nakuha ang pangalan mo. Unang pangalan lang ay okay na. 😊"
        ),
        "change_applied": "Na-update na! Binago ko ang {fields}. Narito ang buod:",
        "change_checking_drivers": (
            "Dahil nagbago ang plano, tinitingnan ko muli ang mga driver. Sasabihin ko agad kapag "
            "kumpirmado — hindi ako maghuhula. 🍦"
        ),
        "resend_sent": (
            "Pinadala ko muli ang request mo sa mga driver namin. Sasabihin ko agad kapag may "
            "tumanggap — hindi ako maghuhula. 🍦"
        ),
        "resend_no_driver": (
            "Sinuri ko muli, pero wala pang driver na available. Sinabihan ko na ang team para "
            "may tunay na tao na tumingin — hindi ako magpapanggap na kumpirmado. 🍦"
        ),
        "new_booking_location": "Gusto kong tumulong sa isa pang van. 🍦 Saan ang bagong selebrasyon?",
    },
}

for _code, _extra in _EXTRA_MESSAGES.items():
    MESSAGES.setdefault(_code, {}).update(_extra)


def normalize_language(code: str | None) -> str:
    return code if code in SUPPORTED_LANGUAGES else "en"


def t(language: str, key: str, **values: object) -> str:
    """Translate one key, falling back to English rather than showing a key."""
    lang = normalize_language(language)
    template = MESSAGES.get(lang, {}).get(key) or MESSAGES["en"].get(key) or key
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return template


def slot_message(language: str) -> str:
    lines = []
    for index, slot in enumerate(TIME_SLOTS, start=1):
        key = SLOT_KEYS[slot]
        lines.append(f"{index}. {t(language, 'slot_' + key)}")
    return "\n".join(lines)


def language_label(code: str) -> str:
    return LANGUAGE_NAMES.get(normalize_language(code), "English")


def format_date_human(value: str, language: str = "en") -> str:
    """Format an ISO date for a customer; numeric form is safest across scripts."""
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        return value
    if normalize_language(language) == "en":
        return parsed.strftime("%a %d %b %Y")
    return parsed.strftime("%d/%m/%Y")
