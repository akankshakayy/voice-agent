"""The shape of a whole call, and the situations that never go to the model (docs/CALL_FLOW.md).

greeting (AI assistant, may be recorded) -> right person? -> the request (use-case cards, app/agent.py) -> numbers,
amounts and dates read back -> ticket / note / RM -> "anything else?" -> what happens next -> goodbye.

On for calls started with flow="full" (console, voice line). State lives in calls.flow_json:
  phase: person | request | confirm | rm_note | offer_rm | callback_time | more | other_topic
Every caller line first goes through before(): it answers fixed situations itself (secrets, "are you a robot?", busy,
wrong person, anger, asking for the RM, voicemail) or returns None and the card-driven agent answers.
"""
import json
import re

from . import cards, db, i18n, spoken

_Y = r"(हाँ|हां|हा|जी|हाजी|हांजी|हाँजी|haanji|hanji|haan|han|ha|ji|yes|yeah|yep|ok|okay|ओके|यस|सही|ठीक|बिल्कुल|bilkul|sahi|theek|thik|correct|right|sure|बोल रहा हूँ|बोल रही हूँ|bol raha|bol rahi|speaking)"
_N = r"(नहीं|नही|ना|nahi|nahin|nai|no|nope|नो|गलत|galat|wrong|not)"
_END = r"(?![\w\u0900-\u0963\u0966-\u097F])"
_BEG = r"(?<![\w\u0900-\u0963\u0966-\u097F])"
YES, NO = re.compile(_BEG + _Y + _END, re.I), re.compile(_BEG + _N + _END, re.I)
_LEAD_YES = re.compile(r"^[\s,।.]*((हाँ जी|हाँ|हां|हाजी|हांजी|हाँजी|जी|haan|han|ji|yes|yeah|hello|हेलो|हैलो|नमस्ते|namaste|बोल रहा हूँ|बोल रही हूँ|सही)[\s,।.!]*)+", re.I)
NOTHING_ELSE = re.compile(r"(बस|इतना ही|धन्यवाद|शुक्रिया|कुछ नहीं|और नहीं|रखता हूँ|रखती हूँ|bas\b|itna hi|dhanyavaad|dhanyawad|shukriya|thank|"
                          r"kuch nahi|nothing|that.?s all|bye|बाय)", re.I)

_SECRET = r"(otp|ओटीपी|ओ टी पी|\bpin\b|पिन|password|पासवर्ड|cvv|सीवीवी|aadhaar|aadhar|adhar|आधार|debit card|card number|कार्ड नंबर|account number|खाता नंबर|अकाउंट नंबर|account no)"
# Speech-to-text writes a read-out number as "4,82,913", "4566. 6789 1234" or "चार आठ दो नौ"
_NUM = r"(?:" + "|".join(sorted((re.escape(w) for w, n in spoken.WORDS.items() if n < 100 and w not in ("do", "to")), key=len, reverse=True)) + r")(?![\w\u0900-\u0963\u0966-\u097F])"
_DIGITS = r"((?:\d[\s,.।-]*){3,}|(?:(?:\d+|" + _NUM + r")[\s,.।-]*){4,})"
_SECRET_VALUE = re.compile(_SECRET + r"([^।?!]{0,30}?)" + _DIGITS, re.I)
_VALUE_SECRET = re.compile(r"((?:\d[\s-]?){4,})([^।.?!\d]{0,15})" + _SECRET, re.I)
_SECRET_OFFER = re.compile(_SECRET + r"[^।?!]{0,30}(बता दूँ|बता दूं|बताऊँ|बताऊं|बताता हूँ|बताती हूँ|दे दूँ|दे दूं|देता हूँ|देती हूँ|लिख ली|लिखि|नोट कर|ले लो|ले लीजिए|bata du|bataun|bataoon|batau|"
                           r"de du|likh|note kar|le lo|shall i|i.?ll give|i will give|take it)", re.I)
_SECRET_WANT = re.compile(_SECRET + r"[^।?!]{0,25}(बता दो|बता दीजिए|बताइए|दे दो|दे दीजिए|भेज दो|भेज दीजिए|चाहिए|क्या है|bata do|bata dijiye|bataiye|de do|de dijiye|bhej|"
                          r"chahiye|kya hai|tell me|give me)|(tell|give|send)[^।?!]{0,15}" + _SECRET, re.I)
# "OTP नहीं आ रहा", "password lock": a real use case, not a secret being shared
_SECRET_PROBLEM = re.compile(r"नहीं आ|नही आ|not (coming|received)|nahi aa|lock|लॉक|भूल|bhool|reset|रीसेट|गलत|wrong|काम नहीं|चल नहीं", re.I)

# "मेरा OTP है ...": about to say it. The agent cuts in here, before the digits when it can
_TELLING = re.compile(r"(otp|ओटीपी|ओ टी पी|\bpin\b|पिन|password|पासवर्ड|cvv|सीवीवी|aadhaar|aadhar|adhar|आधार)( ?(number|नंबर|code|कोड|no\.?))?\s*(है|hai\b|is\b|:)[\s,:-]*"
                      r"(?P<rest>(\d|" + _NUM + r").*)?[\s।.…]*$", re.I | re.S)

_YOU = r"(आप|तुम|तू|aap|tum|you)"
_ARE = r"(हो|हैं|ho\b|hain\b|\?)"
# "machine", "computer" are things every CSP has: only "आप machine हो?" is about the agent
_ROBOT = re.compile(r"(robot|रोबोट|रोबट|\bbot\b|बॉट|\bAI\b|एआई|ए आई)[^।]{0,20}(हो|हैं|है|रहे|रही|ho|hain|hai|\?)|"
                    + _YOU + r"[^।?]{0,14}(machine|मशीन|computer|कंप्यूटर|इंसान|insaan|insan|human|असली|recording|recorded)[^।]{0,18}" + _ARE +
                    r"|are you (a |an )?(robot|bot|machine|computer|human|ai|real)", re.I)
_ROBOT_NOT = re.compile(r"से बात (कर|कर)|se baat|connect|fingerprint|printer|बायोमेट्रिक|खराब|कनेक्ट|नहीं चल", re.I)
_BUSY = re.compile(r"(busy|बिज़ी|बिजी|व्यस्त|बाद में (call|कॉल|बात|फोन|फ़ोन)|baad me(in)? (call|baat|phone)|अभी (time|टाइम|समय) नहीं|abhi time nahi|driv(e|ing)|गाड़ी चला|gaadi chala|"
                   r"meeting (में|mein|me)|मीटिंग में|call (me )?(back )?later|call back (me )?later|अभी बात नहीं (कर|हो)|थोड़ी देर बाद (call|कॉल|फोन))", re.I)
_WRONG = re.compile(r"(wrong number|रॉन्ग नंबर|रांग नंबर|राँग नंबर|गलत (number|नंबर|जगह)|galat number|मैं (वो|वह) नहीं|ये उनका (number|नंबर) नहीं|यह उनका (number|नंबर) नहीं|"
                    r"(यहाँ|यहां) (कोई )?[^।]{0,20}नहीं (रहता|रहते|है)|इस नाम का कोई नहीं|कौन .{0,20} मैं नहीं जानता|not (him|her|this person))", re.I)
_AWAY = re.compile(r"(बाहर (गए|गई|हैं|है)|घर पर नहीं|दुकान पर नहीं|अभी नहीं हैं|नहीं हैं अभी|सो रहे|bahar gaye|not (here|available)|उनका (भाई|बेटा|बेटी|पति|पत्नी|staff)|उनकी (पत्नी|बेटी|बहन|staff))", re.I)
_ABUSE = re.compile(r"(साला|साले|कमीन|हरामी|हरामज़ाद|कुत्त|चूतिय|भोसड|मादरचोद|बहनचोद|गांड|गधे|बेशर्म|चोर हो|चोर कंपनी|लूट रहे|saala|saale|kamin|harami|kutt[ea]|chuti|bhosd|madarchod|"
                    r"behenchod|bhenchod|\bbc\b|\bmc\b|fuck|bastard|idiot|shut up|बकवास|bakwas|गुस्सा|बेकार (हो|कंपनी|service|लोग)|दिमाग (खराब|मत)|dimag|तंग आ|tang aa|परेशान कर (रखा|दिया)|"
                    r"कोई सुनता (ही )?नहीं|fed up|useless|nonsense|rubbish|worst|very angry|शिकायत कर दूँगा|complaint karunga)", re.I)
_VOICEMAIL = re.compile(r"(voice ?mail|वॉइस ?मेल|वॉयस ?मेल|leave (a |your )?message|after the (tone|beep)|record your message|not reachable|switched off|out of coverage|"
                        r"person you are (calling|trying)|number you have dialed|dial(l)?ed|संदेश छोड़|बीप के बाद|पहुँच से बाहर|पहुंच से बाहर|स्विच ऑफ|स्विच्ड ऑफ|उत्तर नहीं दे रहे|कवरेज क्षेत्र)", re.I)
_ITS_ME = re.compile(r"^[\s,।.]*((जी|हाँ|हां|मैं|मै|हम|ही|main|mai|hi)[\s,।.]+)*[\w\u0900-\u0963]*\s*(ही )?(बोल|बात कर|bol|baat kar)\s*(रहा|रही|रहे|raha|rahi|rahe)\s*(हूँ|हूं|हैं|है|hu\w*|hoon|hain)?[\s,।.]*(जी|मैडम|madam|sir|ji)?[\s,।.]*", re.I)
_TALKING = re.compile(r"[\s,।.]*(मेरी |आपकी |आप की |मुझसे |मुझ से )?(ही )?(बात )?(ही )?हो (रही|रहा) (है|हैं)[\s,।.]*(जी|मैडम|madam|sir|ji)?[\s,।.!]*", re.I)   # "जी हो रही है"
_WHO = re.compile(r"(कौन|kaun|who)(?!\s*(सा|सी|से))|(कहाँ|कहां|kahan|किधर) से|किस (company|कंपनी)", re.I)
_HOW_MANY = re.compile(r"कितन[ेाी]\s*(और|enrolment|enrollment|pmjjby|pmsby|apy|scheme)?\s*(चाहिए|बाकी|बचे|करने|करना|कम|रह)|कितना बाकी|(क्या|कौन सा|कौन सी)( \w+)? (चाहिए|बाकी|करना (है|होगा|पड़ेगा))|kitne? (chahiye|baki|baaki)", re.I)
_SURE = re.compile(r"(?<![\w\u0900-\u0963])(हाँ|हां|हा|हाजी|हांजी|हाँजी|जी|haan|han|ji|yes|yeah|speaking|बोल रहा|बोल रही|बात कर रहा|बात कर रही|बात हो|हो रही|बोलिए|बोलो|बताइए|बताओ|कहिए|सही|ठीक)(?![\w\u0900-\u0963])", re.I)
_WHAT_THIS = re.compile(r"क्या (पूरे|पूरा|पूरी|complete|करना|कर पा)|किस (चीज़|चीज|बारे)|क्या मतलब|मतलब क्या|कौन सा slab", re.I)
_GO_AHEAD = re.compile(r"बताइए|बताइये|बोलिए|बोलिये|बताओ|बोलो|क्या (काम|बात|हुआ)|कैसे (call|फोन|फ़ोन|कॉल)|कौन|bataiye|boliye|tell me|go ahead|who is|what", re.I)
_CORRECT_HINT = re.compile(r"\d")


_JI = re.compile(r"(?<![A-Za-z.]),?\s+जी(?=\s*[,।?!]|\s|$)")
_ACK = re.compile(r"^\s*(ठीक है|अच्छा|समझ गई|जी)\s*।\s+(?=\S)")
_WHAT = re.compile(r"[\s,।.]*(अरे |आप |हेलो |मतलब )?(हैं|क्या|क्या (आप )?(बोल|कह|बता|पूछ) (रहे|रही) (हैं|हो|है)( आप)?|क्या (बोला|कहा|बोली|कही)( आपने)?|(फिर से|दोबारा|वापस) (बोलिए|बताइए|बोलो|कहिए)|समझ (में )?नहीं आया|समझा नहीं|समझी नहीं|सुनाई नहीं दिया|what|pardon|say again|repeat)"
                   r"[\s,।.?!]*(जी|मैडम|madam|sir|सर)?[\s,।.?!]*", re.I)


def polite(text: str) -> str:
    """Demo scope: "जी" only after a name. In every line it sounds like a tic (practice call, 28 Dec)."""
    if not cards.scope() or "जी" not in (text or ""):
        return text
    out = re.sub(r"(^|[।?!]\s+)जी\s*,\s*", r"\1", _JI.sub("", text)).strip()
    return "अच्छा।" if out in ("जी।", "जी", "") else out


def fresh(text: str, before: str) -> str:
    """Not "ठीक है।" twice in a row: "अच्छा।" in between."""
    a, b = _ACK.match(text or ""), _ACK.match((before or "") + " x")
    return f"{'अच्छा' if a[1] == 'ठीक है' else 'ठीक है'}। {text[a.end():]}" if a and b and a[1] == b[1] and cards.scope() else text


def on(call: dict) -> bool:
    return bool(call.get("flow_json"))


def get(call: dict) -> dict:
    return json.loads(call.get("flow_json") or "{}")


def put(call_id: int, f: dict):
    db.update("calls", call_id, flow_json=f)


def yes(text: str) -> bool:
    return bool(YES.search(text)) and not NO.search(text)


def no(text: str) -> bool:
    return bool(NO.search(text))


def mask(text: str) -> tuple[str, bool]:
    """OTP/PIN/password/Aadhaar/account digits are cut out before anything is stored or sent to the model."""
    out = _SECRET_VALUE.sub(lambda m: f"{m.group(1)}{m.group(2)}[hidden] ", text).strip()
    out = _VALUE_SECRET.sub(lambda m: f"[hidden]{m.group(2)}{m.group(3)}", out)
    if (m := _TELLING.search(out)) and m.group("rest"):          # the first digits only: "मेरा OTP है चार आठ"
        out = out[:m.start("rest")] + "[hidden]"
    return (out, True) if out != text.strip() else (text, False)


_LONG_NUMBER = re.compile(r"(?:\d[\s,.।-]*){6,}")
_ANY_NUMBER = re.compile(_DIGITS + r"(?!\s*(रुप|rup|हज़ार|हजार|hazar|लाख|lakh|बजे|baje))", re.I)
_ASKS_NUMBER = re.compile(r"कितन|number|नंबर|\bID\b|UTR|amount|how much|रकम", re.I)


def sharing(call_id: int, text: str) -> bool:
    """The caller is saying a secret, or has started to: stop them and keep this part out of the recording."""
    return clean(call_id, text)[1] or bool(_SECRET_OFFER.search(text)) or \
        bool(_TELLING.search(text) and not _SECRET_PROBLEM.search(text))


def clean(call_id: int, text: str) -> tuple[str, bool]:
    """mask(), and right after a secret was refused any long number too: speech-to-text may lose the word "Aadhaar"."""
    out, found = mask(text)
    if not found and (_LONG_NUMBER.search(text) or _ANY_NUMBER.search(text)):
        last = db.q("SELECT text FROM turns WHERE call_id=? AND role='agent' ORDER BY id DESC LIMIT 1", (call_id,), one=True)
        if last and any(last["text"].startswith(i18n.t("secret", l)[:30]) for l in ("hi", "en")):
            number = _LONG_NUMBER if _ASKS_NUMBER.search(last["text"].split("।", 2)[-1]) else _ANY_NUMBER
            hid = number.sub("[hidden] ", text).strip()
            return hid, hid != text.strip()
    return out, found


def greeting(call, csp, lang) -> str:
    return polite(_greeting(call, csp, lang))


def _greeting(call, csp, lang) -> str:
    return i18n.t("flow_greet", lang, name=csp["name"].split()[0]) if csp else i18n.t("flow_greet_unknown", lang)


def language(call: dict, text: str, lang: str) -> str:
    """Follow the caller: a full English sentence on a Hindi call, or Hindi on an English one, switches the call."""
    en = i18n.guess_strict(text)
    return en if en and en != lang and lang in ("hi", "en") else lang


_ROMAN = {"kal": "कल", "aaj": "आज", "aj": "आज", "parso": "परसों", "parson": "परसों", "subah": "सुबह", "dopahar": "दोपहर", "dopehar": "दोपहर",
          "shaam": "शाम", "sham": "शाम", "raat": "रात", "baje": "बजे", "bje": "बजे", "karib": "करीब", "kareeb": "करीब", "ko": "को", "ke": "के",
          "tarikh": "तारीख", "hazaar": "हज़ार", "hazar": "हज़ार", "somvar": "सोमवार", "mangalvar": "मंगलवार", "budhvar": "बुधवार",
          "guruvar": "गुरुवार", "shukravar": "शुक्रवार", "shanivar": "शनिवार", "ravivar": "रविवार"}


def _as_said(card: dict, key: str, v: str, how: str) -> str:
    for pattern, words in (card.get("say_as") or {}).get(key) or []:
        if m := re.search(pattern, v, re.I):
            v = m.group(0) if words == "=" else words
            break
    if how == "digits":
        return " ".join(re.sub(r"[^\dA-Za-z]", "", v))
    if key.endswith("_by"):                              # "30 तारीख तक कर दूँगा": the sentence says "तक" itself
        v = re.sub(r"^[\s,।]*(हाँ|हां|जी|मैं|haan|ji)[\s,]+", "", v)
        v = re.sub(r"\s*(तक|को|tak)(?![\w\u0900-\u0963]).*$|\s+(कर|हो|पूरा|पूरे|upload)\s.*$", "", v) or v
    return re.sub(r"[A-Za-z]+", lambda m: _ROMAN.get(m.group(0).lower(), m.group(0)), v).strip(" ।.,")


def more_question(call: dict, lang: str) -> str:
    """"...मदद कर सकती हूँ, sir?": sir or ma'am only as the caller speaks of themselves ("बोल रही हूँ"), else "जी"."""
    said = " ".join(t["text"] for t in db.q("SELECT text FROM turns WHERE call_id=? AND role='csp'", (call["id"],)))
    f = len(re.findall(r"रही (हूँ|हूं|थी)|(ू|ऊ)(ँ|ं)गी|rahi (hu|hoon|hun)", said))
    m = len(re.findall(r"रहा (हूँ|हूं|था)|(ू|ऊ)(ँ|ं)गा|raha (hu|hoon|hun)", said))
    return i18n.t("anything_else", lang, hon="ma'am" if f > m else "sir" if m > f else "ji" if lang == "en" else "जी")


def readback(card: dict | None, slots: dict, lang: str) -> str:
    """'रकम 25000 रुपये, समय कल 11 बजे' for the details with a number or a date; '' when there is nothing to confirm."""
    if card and lang != "en" and (line := cards.line_for(card.get("readback_as"), slots)):
        return re.sub(r"\{(\w+)(?::(\w+))?\}", lambda m: _as_said(card, m[1], str(slots.get(m[1]) or ""), m[2] or ""), line)
    spec, parts = cards.readback(), []
    for d in cards.details(card) if card else []:
        r, v = spec.get(d["key"]), str(slots.get(d["key"]) or "").strip()
        if not r or not v or v.lower() in ("unclear", "not known", "unknown", "पता नहीं"):
            continue
        n = re.sub(r"[^\dA-Za-z]", "", v)
        if r["kind"] == "digits":
            if not re.search(r"\d{3}", n):
                continue
            v = " ".join(n)
        elif r["kind"] == "amount":
            m = re.search(r"\d[\d,]*(?:\.\d+)?", v)
            if not m:
                continue
            v = f"{m.group(0).replace(',', '')} {'rupees' if lang == 'en' else 'रुपये'}"
        elif lang != "en":                               # Roman Hindi would be read out as English
            v = re.sub(r"[A-Za-z]+", lambda m: _ROMAN.get(m.group(0).lower(), m.group(0)), v)
        parts.append(f"{r['en' if lang == 'en' else 'hi']} {v}")
    return ", ".join(parts[:4])


def last_question(call_id: int) -> str:
    """The question the caller still has to answer, to return to after an interruption of the topic."""
    from . import control
    rows = db.q("SELECT text FROM turns WHERE call_id=? AND role='agent' ORDER BY id DESC LIMIT 1", (call_id,))
    qs = control.questions(rows[0]["text"]) if rows else []
    return qs[-1].strip() if qs else ""


_MORE_TO_SAY = re.compile(r"\?|लेकिन|मगर|पर पहले|एक और|क्या |कब|कैसे|कितन|क्यों|कौन|बताइए|बताओ|बता दी|बता दो|\b(but|what|when|how|why|which|one more|lekin|kab|kaise|kitn|kyu|bata)", re.I)


def finished(text: str) -> bool:
    """"नहीं जी, अब कुछ नहीं चाहिए, बस यही दो बातें थीं, धन्यवाद": nothing more is wanted, however long the sentence."""
    if len(text.split()) <= 7:
        return no(text) or bool(NOTHING_ELSE.search(text))
    if _MORE_TO_SAY.search(text):
        return False
    if re.search(r"और कुछ नहीं|कुछ (भी )?नहीं चाहिए|बस इतना ही|बस यही (था|थी)|nothing else|that.?s all|aur kuch nahi", text, re.I):
        return True
    if re.search(r"(धन्यवाद|शुक्रिया|thank you|thanks|dhanyavaad)[\s,।.!]*(जी|मैडम|मैम|सर|ma'?am|sir)?[\s,।.!]*$", text, re.I):
        return True
    return bool(re.match(r"[\s,।.]*((जी|ठीक है|अच्छा|ok|okay|ji|theek hai)[\s,।.]+)*(नहीं|नही|बस|no\b|nahi|nothing|bas\b|कुछ नहीं)", text, re.I)
                and NOTHING_ELSE.search(text))


def before(call: dict, text: str, lang: str, dry: bool = False) -> dict | None:
    """What the app answers itself. Returns {"reply", "do": continue|rm|callback|end|identify|settle, ...}, or
    {"text": ...} to pass a changed line on to the cards, or None. dry=True changes nothing (app/agent.prepare_turn)."""
    f, cid = get(call), call["id"]
    text = re.sub(r"(?<=[िइ])ये(?![\u0900-\u0963\u0966-\u097F])", "ए", text)       # दीजिये, बताइये: the same words as दीजिए, बताइए

    def put(cid, f):  # noqa: F811 - a dry run must not move the call on
        if not dry:
            db.update("calls", cid, flow_json=f)
    phase = f.get("phase") or "request"
    t = lambda k, **kw: i18n.t(k, lang, **kw)  # noqa: E731
    say = lambda reply, **kw: {"reply": reply, "do": "continue", **kw}  # noqa: E731
    out = call["direction"] == "outbound"
    name = (db.q("SELECT name FROM csps WHERE id=?", (call["csp_id"],), one=True) or {}).get("name", "").split(" ")[0] if call["csp_id"] else ""

    def back():
        return last_question(cid) or t("go_on")

    # 1. Secrets: before anything else
    if clean(cid, text)[1]:
        return say(f"{t('secret')} {back()}")
    if sharing(cid, text):
        return say(f"{t('secret')} {back()}")
    if _SECRET_WANT.search(text) and not _SECRET_PROBLEM.search(text):
        return say(f"{t('secret_ask')} {back()}")
    # "क्या बोल रहे हैं?": the whole line again, not the next question
    if cards.scope() and phase in ("request", "confirm", "more", "other_topic") and f.get("last_full") and _WHAT.fullmatch(text):
        return say(f"{t('repeat')} {_ACK.sub('', f['last_full'])}")
    # 2. Nobody there
    if out and call["turn_count"] <= 1 and _VOICEMAIL.search(text):
        return {"reply": "", "do": "callback", "outcome": "no_response", "why": "Voicemail or phone not reachable"}
    # 3. "Are you a robot?"
    if _ROBOT.search(text) and not _ROBOT_NOT.search(text) and len(text.split()) <= 14:
        return say(f"{t('robot')} {back()}")
    # 4. Waiting for one particular answer
    if phase == "callback_time":
        when = "" if (no(text) and not re.search(r"\d", text)) or len(text.split()) > 14 else text.strip(" ।.")
        return {"reply": t("callback_noted", when=when) if when else t("callback_noted_no_time"), "do": "callback",
                "outcome": "callback", "why": "Caller was busy", "when": when}
    if phase == "rm_note":
        return {"do": "rm", "why": "CSP asked to speak to RM", "note": text, "reply": ""}
    # 5. Wrong person
    if _WRONG.search(text) or (phase == "person" and no(text) and not yes(text) and len(text.split()) <= 8 and not _AWAY.search(text)):
        if out:
            return {"reply": t("wrong_person_out"), "do": "callback", "outcome": "wrong_person", "why": "Wrong person or number"}
        return {"reply": t("wrong_person_in"), "do": "identify"}
    if phase == "person" and _AWAY.search(text):
        f["phase"] = "request"
        put(cid, f)
        return {"reply": t("person_away"), "do": "callback", "outcome": "callback", "why": f"{name} was not available"} if out else \
            {"text": text}
    # 6. Busy
    settled = phase in ("more", "other_topic") and len(text.split()) > 6     # "credit limit की बात बाद में": not busy now
    if _BUSY.search(text) and phase != "confirm" and not settled:
        f["phase"] = "callback_time"
        put(cid, f)
        return say(t("ask_callback_time"))
    # 7. Anger: calm down and offer the RM once; the second time it goes to the RM
    if _ABUSE.search(text):
        if f.get("calmed"):
            return {"do": "rm", "why": "CSP sounded angry / frustrated", "note": text, "angry": True, "reply": ""}
        f.update(calmed=True, resume=phase if phase != "person" else "request", phase="offer_rm")
        put(cid, f)
        return say(t("calm"))
    if phase == "offer_rm":
        f["phase"] = f.pop("resume", "request")
        put(cid, f)
        if re.search(r"\brm\b|आरएम|पहुँचा|पहुंचा|pahuncha", text, re.I) or (yes(text) and len(text.split()) <= 5):
            return {"do": "rm", "why": "CSP sounded angry / frustrated", "note": "", "angry": True, "reply": ""}
        if len(text.split()) <= 3:
            return say(t("tell_me"))
        return {"text": text}
    # 8. The right person?
    from . import turntaking
    greeted = cards.scope() and turntaking.is_presence(text)
    if phase == "person" and cards.scope() and name and not (_WHO.search(text) and not f.get("told_who")) and \
            (greeted or out and not _SURE.search(text) and not yes(text)):      # "Hello" is not "yes, that is me"
        f["asked_who"] = f.get("asked_who", 0) + 1
        put(cid, f)
        rm = db.q("SELECT name FROM rms WHERE id=?", (call["rm_id"],), one=True) if call["rm_id"] else None
        rm = rm["name"].split()[0] if rm else t("rm_team")
        if f["asked_who"] > 3:
            return {"reply": t("unclear_bye", rm=rm), "do": "callback", "outcome": "no_response", "why": "Could not find out who was on the line"}
        return say(t("who_am_i", rm=rm, name=name) if f["asked_who"] == 2 else t("person_again", name=name))
    if greeted and phase in ("request", "confirm", "more", "other_topic") and f.get("last_full"):
        return say(_ACK.sub("", f["last_full"].removeprefix(t("repeat")).strip()))       # they did not hear it: the same line again
    if phase == "person" and cards.scope() and out and name and _WHO.search(text) and not re.search(r"(रहा|रही) (हूँ|हूं)", text) and len(text.split()) <= 8:
        rm = db.q("SELECT name FROM rms WHERE id=?", (call["rm_id"],), one=True) if call["rm_id"] else None
        if rm and not f.get("told_who"):                 # nothing about their business until we know who it is
            f["told_who"] = True
            put(cid, f)
            return say(t("who_am_i", rm=rm["name"].split()[0], name=name))
    if phase == "request" and cards.scope() and out and call.get("purpose") == "slab_target" and lang != "en" and (_HOW_MANY.search(text) or _WHAT_THIS.search(text)) and len(text.split()) <= 10:
        from . import one_real
        from .outbound import slab_sentence, slab_status
        csp = db.q("SELECT * FROM csps WHERE id=?", (call["csp_id"],), one=True) if call["csp_id"] else None
        told = one_real.slab_line(csp) or ((st := slab_status(call["csp_id"])) and slab_sentence(st, lang)) if csp else ""
        if told:
            return say(f"{told.strip('।').split('। ')[-1]}। {back()}")
    if phase == "person":
        f["phase"] = "request"
        put(cid, f)
        rest = _LEAD_YES.sub("", text)
        rest = re.sub(rf"^\s*{re.escape(name)}\s*(जी|ji)?[\s,।.]*(बोल रहा हूँ|बोल रही हूँ|bol raha hu\w*|bol rahi hu\w*|speaking|here)?[\s,।.]*", "", rest, flags=re.I) if name else rest
        rest = _ITS_ME.sub("", rest)
        rest = "" if _TALKING.fullmatch(rest) else rest
        if len(rest.split()) >= 3 and not (out and len(rest.split()) <= 9 and _GO_AHEAD.search(rest)):
            return {"text": rest}                         # the caller went straight to the problem
        from .outbound import opening
        csp = db.q("SELECT * FROM csps WHERE id=?", (call["csp_id"],), one=True) if call["csp_id"] else None
        line = opening(call.get("purpose") or "support", csp, lang) if out else ""
        if out:
            card = cards.get(cards.for_purpose(call.get("purpose"))) if cards.scope() and line else None
            first = cards.next_detail(card, json.loads(call.get("slots_json") or "{}")) if card else None
            return say(f"{t('thanks_name', name=name)} {line or t('outbound_support_q')}", asked=first["key"] if first else None, opening=True)
        return say(t("how_help", name=name))
    # 9. Read-back answered
    if phase == "confirm":
        if (yes(text) or not no(text) and len(text.split()) <= 3) and not (_CORRECT_HINT.search(spoken.normalize(text))):
            return {"do": "settle", "reply": ""}
        f["phase"], f["correcting"] = "request", True
        put(cid, f)
        if len(text.split()) <= 3 and not _CORRECT_HINT.search(spoken.normalize(text)):
            return say(t("what_to_correct"))
        return {"text": text}
    # 10. Anything else?
    if phase in ("more", "other_topic"):
        if phase == "other_topic" and yes(text) and len(text.split()) <= 5:
            return {"do": "topic", "card": f.get("other"), "reply": ""}
        if phase == "other_topic" and _LEAD_YES.match(text) and not no(text):
            return {"do": "new_topic", "card": f.get("other"), "text": _LEAD_YES.sub("", text) or text}   # yes, and the details at once
        if finished(text) or (phase == "more" and tt_back(text) and not yes(text)):
            return {"do": "goodbye", "reply": ""}
        if yes(text) and len(text.split()) <= 4:
            return say(t("tell_me"))
        return {"do": "new_topic", "text": _LEAD_YES.sub("", text) or text}
    return None


def tt_back(text: str) -> bool:
    from .turntaking import is_backchannel
    return is_backchannel(text)
