"""
Intent and language gating for incoming messages.

Why this exists: retrieval used to run on every message, so "hi" pulled
Chapter 18.74 (Sanjaya's closing narration) and the bot delivered a verse
sermon in reply to a greeting.

A similarity threshold cannot fix that on its own. Measured cosine distances:

    kya haal hai                              0.629   (a greeting)
    i feel lost in my career, nothing matters 0.698   (real distress)

The greeting scores *closer* than the distress, so any threshold that filters
greetings also filters people who need an answer. Lexical intent is therefore
the primary gate, and distance is only a backstop for weak matches.
"""

import enum
import re


class Language(enum.Enum):
    ENGLISH = "english"
    HINGLISH = "hinglish"
    HINDI = "hindi"


class Intent(enum.Enum):
    GREETING = "greeting"
    GRATITUDE = "gratitude"
    FAREWELL = "farewell"
    SMALLTALK = "smalltalk"
    SUBSTANTIVE = "substantive"


_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_WORD = re.compile(r"\w+", re.UNICODE)

# Distinctive romanised-Hindi markers. Deliberately excludes tokens that are
# also ordinary English words ("me", "par", "ho", "sab") to avoid false hits.
_HINGLISH_MARKERS = {
    "kya", "kyun", "kyu", "hai", "hain", "nahi", "nahin", "mujhe", "mera",
    "meri", "mere", "tum", "tumhe", "tumhara", "aap", "aapko", "bhai", "yaar",
    "accha", "acha", "theek", "thik", "bahut", "bohot", "kuch", "karna",
    "karo", "karu", "karun", "raha", "rahi", "rahe", "hota", "hoti", "hoon",
    "hun", "mein", "lekin", "phir", "abhi", "zindagi", "jeevan", "pyaar",
    "dost", "samajh", "lagta", "matlab", "kabhi", "koi", "bilkul", "sach",
    "galat", "dard", "khush", "pareshan", "chahiye", "hoga", "thoda",
    "zyada", "neend", "aati", "raat", "din", "dil", "dukh", "haal", "kaise",
    "kaisa", "jaata", "jaana", "milega", "batao", "bataiye", "kripya",
}

_GREETING = {
    "hi", "hii", "hiii", "hello", "helo", "hey", "heyy", "hiya", "yo", "sup",
    "wassup", "hola", "greetings", "salaam", "namaste", "namaskar", "pranam",
    "radhe", "jai", "shri", "sri", "hare", "krishna", "kanha", "govinda",
    "good", "morning", "afternoon", "evening", "whats", "up", "kaise",
    "kaisa", "haal", "kya", "hai", "ho", "sab",
}

_GRATITUDE = {
    "thanks", "thank", "thankyou", "thx", "tnx", "ty", "grateful", "gratitude",
    "appreciate", "appreciated", "dhanyavad", "dhanyawad", "dhanyvad",
    "shukriya", "blessed",
}

_FAREWELL = {
    "bye", "byee", "goodbye", "goodnight", "gn", "cya", "ciao", "later",
    "alvida", "milenge", "namaskaar", "night", "sleep", "rest",
}

_FILLER = {
    "ok", "okay", "okey", "oki", "k", "kk", "hmm", "hm", "hmmm", "yes", "yeah",
    "yep", "ya", "yup", "no", "nope", "nah", "sure", "cool", "nice", "great",
    "awesome", "lol", "haha", "hehe", "haan", "han", "ji", "right", "true",
    "fine", "alright", "wow", "oh", "ah", "achha",
}

# Tokens that carry no intent of their own.
_GENERIC = {
    "a", "an", "the", "i", "im", "am", "is", "are", "was", "were", "be", "been",
    "you", "your", "me", "my", "mine", "we", "us", "it", "its", "this", "that",
    "there", "here", "to", "for", "of", "in", "on", "at", "and", "or", "but",
    "so", "very", "much", "please", "pls", "plz", "dear", "sir", "madam",
    "bro", "bruh", "na", "ne", "ka", "ki", "ke", "se", "par", "bhi", "hi5",
    "s", "m", "t", "re", "ve", "ll", "d",
    # Forms of address. These carry no intent of their own: "thanks bhai" is
    # gratitude, not a request for scripture. They remain language markers.
    "bhai", "bhaiya", "yaar", "yar", "ji", "dost", "boss", "dude", "mate",
    "prabhu", "bhagwan", "kanha", "kanhaiya", "murari", "madhav", "keshav",
    "guruji", "maharaj", "beta", "friend", "buddy",
}

# Presence of any of these means the message carries real weight, however short.
_EMOTION = {
    "sad", "unhappy", "lost", "afraid", "scared", "fear", "anxious", "anxiety",
    "angry", "anger", "rage", "alone", "lonely", "lonliness", "loneliness",
    "depressed", "depression", "hurt", "hurting", "pain", "painful", "broken",
    "confused", "stuck", "tired", "exhausted", "empty", "hopeless", "worthless",
    "guilt", "guilty", "shame", "ashamed", "regret", "jealous", "betrayed",
    "cheated", "failure", "failed", "failing", "death", "dying", "die", "grief",
    "grieving", "mourning", "suffering", "suffer", "struggling", "struggle",
    "worried", "worry", "stress", "stressed", "tension", "overwhelmed",
    "purpose", "meaning", "duty", "dharma", "karma", "moksha", "soul", "god",
    "why", "doubt", "doubts", "help", "lost", "crying", "cry", "tears",
    "dard", "dukh", "pareshan", "akela", "rona", "takleef", "ghabrahat",
}

_CRISIS_PATTERNS = [
    r"\bkill(ing)?\s+my\s*self\b", r"\bkill\s+me\b",
    r"\bend\s+(my|it)\s+(life|all)\b", r"\btake\s+my\s+own\s+life\b",
    r"\b(don'?t|dont|do\s+not|no\s+longer)\s+want\s+to\s+live\b",
    r"\bno\s+(reason|point)\s+(to|in)\s+liv", r"\bbetter\s+off\s+dead\b",
    r"\bsuicid", r"\bself\s*harm\b", r"\bhurt\s+my\s*self\b",
    r"\bwant\s+to\s+die\b", r"\bwish\s+i\s+(was|were)\s+dead\b",
    r"\bmarna\s+chahta", r"\bjeena\s+nahi", r"\bkhudkhushi\b", r"\batmahatya\b",
]


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _WORD.findall(text or "")]


def is_crisis(text: str) -> bool:
    """True when the message suggests self-harm or suicidal intent."""
    low = (text or "").lower()
    return any(re.search(p, low) for p in _CRISIS_PATTERNS)


def detect_language(text: str) -> Language:
    """Devanagari wins outright; otherwise look for romanised-Hindi markers."""
    if _DEVANAGARI.search(text or ""):
        return Language.HINDI
    if any(t in _HINGLISH_MARKERS for t in _tokens(text)):
        return Language.HINGLISH
    return Language.ENGLISH


def classify_intent(text: str) -> Intent:
    """Decide whether a message deserves scripture, or just a human reply."""
    tokens = _tokens(text)
    if not tokens:                      # empty, or emoji/punctuation only
        return Intent.SMALLTALK

    if is_crisis(text):
        return Intent.SUBSTANTIVE

    content = [t for t in tokens if t not in _GENERIC]
    if not content:
        return Intent.SMALLTALK

    if any(t in _EMOTION for t in content):
        return Intent.SUBSTANTIVE

    # A message made up entirely of one kind of light token is that kind.
    for vocabulary, intent in (
        (_GREETING, Intent.GREETING),
        (_GRATITUDE, Intent.GRATITUDE),
        (_FAREWELL, Intent.FAREWELL),
        (_FILLER, Intent.SMALLTALK),
    ):
        if all(t in vocabulary for t in content):
            return intent

    # Mixed light tokens with nothing else: still small talk.
    light = _GREETING | _GRATITUDE | _FAREWELL | _FILLER
    if all(t in light for t in content):
        return Intent.SMALLTALK

    return Intent.SUBSTANTIVE


def should_retrieve(text: str) -> bool:
    """Only substantive messages justify pulling a Gita passage."""
    return classify_intent(text) is Intent.SUBSTANTIVE
