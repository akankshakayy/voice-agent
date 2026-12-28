"""When has the caller finished? Words that say so, tuned for Hindi/Hinglish callers who pause mid-sentence.

Pure functions, no audio: app/voice.py measures the pauses, this file says how long a pause must be.
"""
import re

COMPLETE_MS = 650       # a finished sentence: answer after this much quiet
HESITATING_MS = 1900    # "मतलब...", "वो क्या है...", "मेरा...": the caller is still looking for words
NUMBER_MS = 1300        # digits are often read out in groups
BARGE_MS = 450          # this much speech over the agent: it goes quiet at once, then the words decide
SURE_MS = 1100          # longer than any "हाँ जी": a real interruption whatever the words are

_W = r"[\w\u0900-\u0963\u0966-\u097F]+"
_CLEAN = re.compile(r"[^\w\s\u0900-\u0963\u0966-\u097F]")
# Listening noises: never a turn while the agent is speaking
_BACK = set("हाँ हां हा हाजी हांजी हाँजी जीजी हु हुँ hanji haanji हम्म हम हूँ हूं हुं जी अच्छा ओके ठीक है सही बिल्कुल haan han ha hmm hm mm mhm ji jee achha accha acha ok okay "
            "theek thik hai sahi yes yeah right sure uh huh".split())
_NOT_BACK = re.compile(r"नहीं|मत|रुक|सुन|nahi|ruk|sun|wait|stop|hello|हेलो|हैलो")
# Last words after which a Hindi/English sentence goes on
_OPEN_END = set("मतलब वो वह ये यह तो और या कि लेकिन मगर पर क्योंकि अगर जैसे जब मेरा मेरी मेरे मैंने मैं मुझे हमने हमारा उसका उसकी उसमें इसमें का की के को "
                "से में ने वाला वाली एक अं उम अम्म हम्म matlab woh wo vo ye yeh toh aur ya ki lekin magar kyunki agar jaise jab mera meri mere maine main "
                "mujhe uska uski usme isme ka ke ko se mein ne wala um uh and but so because my the a if when actually basically like".split())
_FILLER_END = re.compile(r"(वो क्या है|वह क्या है|बात ये है|बात यह है|ऐसा है|क्या बोलते हैं|क्या कहते हैं|woh kya hai|wo kya hai|baat ye hai|"
                         r"aisa hai|kya bolte hain|kya kehte hain|you know|i mean)( ना| na| कि| ki)?$", re.I)
_HOLD = re.compile(r"(एक|1|ek|दो|2) ?(मिनट|मिनिट|सेकंड|सेकेंड|minute|min|second)|रुकिए|रुको|होल्ड|hold on|\bhold\b|देख(कर|के) बता|"
                   r"ruk(iye|o|iyega)\b|just a (moment|second|minute)", re.I)


def words(text: str) -> list[str]:
    return _CLEAN.sub(" ", (text or "").lower()).split()


def is_backchannel(text: str) -> bool:
    """'हाँ', 'हम्म', 'जी जी', 'अच्छा ठीक है': the caller is listening, not taking the turn."""
    w = words(text)
    return bool(w) and len(w) <= 5 and not _NOT_BACK.search(text.lower()) and all(x in _BACK for x in w)


_PRESENT = set("hello hallo helo hi hey हेलो हैलो हलो हेल्लो नमस्ते नमस्कार namaste namaskar हाय".split())


def is_presence(text: str) -> bool:
    """"Hello?", "नमस्ते", "Hello, हाँ जी": people say it at the start of a call and when a line is slow. Not a turn to give way to."""
    w = words(text)
    return bool(w) and len(w) <= 6 and any(x in _PRESENT for x in w) and all(x in _PRESENT or x in _BACK for x in w)


_ASKS_WHAT = re.compile(r"कब|कितन|कौन|किस|कैसे|कहाँ|कहां|कहा से|क्यों| या |when|which|what|how|where|\bor\b", re.I)


def yes_no_question(text: str) -> bool:
    """Would a bare "हाँ" answer this line of the agent?"""
    last = re.split(r"(?<=[।?!.])\s+", (text or "").strip())[-1]
    if not last.endswith("?") or _ASKS_WHAT.search(last):
        return False
    return "क्या" not in last or last.startswith("क्या") or bool(re.search(r"सही है|ठीक है", last))


def is_hesitating(text: str) -> bool:
    t = (text or "").strip()
    w = words(t)
    if not w:
        return False
    if t.endswith(("...", "…", ",", "-")) or _FILLER_END.search(" ".join(w)):
        return True
    return w[-1] in _OPEN_END and not t.endswith("?")


def end_wait_ms(text: str) -> int:
    """How long to stay quiet after these words before answering."""
    if is_hesitating(text):
        return HESITATING_MS
    w = words(text)
    if w and re.fullmatch(r"\d+", w[-1]) and len(re.sub(r"\D", "", text)) >= 2:
        return NUMBER_MS
    return COMPLETE_MS


def asks_to_hold(text: str) -> bool:
    """'एक मिनट रुकिए', 'देखकर बताता हूँ': silence is expected now."""
    return bool(_HOLD.search(text or "")) and len(words(text)) <= 14
