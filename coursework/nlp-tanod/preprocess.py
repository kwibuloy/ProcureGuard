"""NLTK preprocessing of the Tanod question set (Part 3 of the NLP paper).

Shows tokenization, stop-word removal, stemming, lemmatization and text
normalization on the questions in questions.json, and writes versions of every
question for the experiment that feeds preprocessed text to Tanod.

Run from the repository root:
    .venv/Scripts/python coursework/nlp-tanod/preprocess.py
    .venv/Scripts/python coursework/nlp-tanod/preprocess.py "hw 2 use dis site"
(the second form prints every step for one question)

Writes coursework/nlp-tanod/results/variants.json and preprocessing.json.
"""

import json
import re
from collections import Counter
from pathlib import Path

import nltk
from nltk.corpus import stopwords, wordnet
from nltk.stem import LancasterStemmer, PorterStemmer, WordNetLemmatizer
from nltk.tokenize import TweetTokenizer

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"

STOP = set(stopwords.words("english"))
_porter = PorterStemmer()
_lancaster = LancasterStemmer()
_lemmatizer = WordNetLemmatizer()
_tweet = TweetTokenizer(preserve_case=False)

# Texting shortcuts seen in chat messages, mapped to a standard spelling: an
# English word, or for the Taglish forms pano and yung, the standard Filipino
# word Tanod knows (paano, ang). Used only by the "shortcuts_expanded" variant.
SHORTCUTS = {
    "u": "you",
    "ur": "your",
    "r": "are",
    "y": "why",
    "wat": "what",
    "hw": "how",
    "2": "to",
    "dis": "this",
    "d": "the",
    "pls": "please",
    "thx": "thanks",
    "ty": "thank you",
    "dl": "download",
    "idk": "i do not know",
    "nvm": "never mind",
    "hm": "how",
    "gud": "good",
    "pm": "afternoon",
    "k": "okay",
    "pano": "paano",
    "yung": "ang",
}

# Stop words that Tanod's cues and rules depend on (Part 3.3 of the paper).
INTENT_WORDS = set(
    "how what why which who where no not more same most do i you other and few all".split()
)


# --- Steps --------------------------------------------------------------------


def tanod_normalize(text: str) -> str:
    """The same normalization Tanod applies (brain.ts, normalize()), in Python."""
    text = text.lower().replace("’", "").replace("'", "")
    return re.sub(r"[^a-z0-9ñ]+", " ", text).strip()


def tokenize_whitespace(text: str) -> list[str]:
    return text.split()


def tokenize_nltk(text: str) -> list[str]:
    return nltk.word_tokenize(text)


def tokenize_tweet(text: str) -> list[str]:
    return _tweet.tokenize(text)


def tokenize_chars(text: str, n: int = 3) -> list[str]:
    grams = []
    for w in text.split():
        w = f"_{w}_"
        grams.extend(w[i : i + n] for i in range(max(1, len(w) - n + 1)))
    return grams


def words(text: str) -> list[str]:
    """Tokens Tanod would see: its normalization, split on spaces."""
    return tanod_normalize(text).split()


def remove_stopwords(tokens: list[str]) -> list[str]:
    return [t for t in tokens if t not in STOP]


def expand_shortcuts(tokens: list[str]) -> list[str]:
    out = []
    for t in tokens:
        out.extend(SHORTCUTS.get(t, t).split())
    return out


def porter(tokens: list[str]) -> list[str]:
    return [_porter.stem(t) for t in tokens]


def lancaster(tokens: list[str]) -> list[str]:
    return [_lancaster.stem(t) for t in tokens]


def _wn_pos(tag: str) -> str:
    if tag.startswith("V"):
        return wordnet.VERB
    if tag.startswith("J"):
        return wordnet.ADJ
    if tag.startswith("R"):
        return wordnet.ADV
    return wordnet.NOUN


def lemmatize(tokens: list[str]) -> list[str]:
    """WordNet lemmas, using the part of speech from NLTK's tagger."""
    return [_lemmatizer.lemmatize(t, _wn_pos(tag)) for t, tag in nltk.pos_tag(tokens)]


def variants(question: str) -> dict[str, str]:
    """Versions of one question for the experiment in tanod_eval.test.ts.

    Every processed version starts from Tanod's own normalization (words()),
    which deletes symbols such as #. "normalized_only" applies that step and
    nothing else, so it is the control: a change it causes is not the effect
    of the NLTK technique in the other versions."""
    toks = words(question)
    return {
        "original": question,
        "normalized_only": " ".join(toks),
        "stopwords_removed": " ".join(remove_stopwords(toks)),
        "porter_stemmed": " ".join(porter(toks)),
        "lemmatized": " ".join(lemmatize(toks)),
        "stopwords_removed_lemmatized": " ".join(lemmatize(remove_stopwords(toks))),
        "shortcuts_expanded": " ".join(expand_shortcuts(toks)),
    }


# --- Main -----------------------------------------------------------------------


def main() -> None:
    OUT.mkdir(exist_ok=True)
    questions = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))

    var = {q["id"]: variants(q["question"]) for q in questions}
    (OUT / "variants.json").write_text(
        json.dumps(var, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    # The same stop-word list for the content-word baseline in tanod_eval.test.ts.
    (OUT / "stopwords.json").write_text(json.dumps(sorted(STOP)), encoding="utf-8")

    # Corpus description for Part 2.
    all_tokens = [t for q in questions for t in words(q["question"])]
    counts = Counter(all_tokens)
    english = set(w.lower() for w in nltk.corpus.words.words()) if _has_words() else None

    # Tokenizer comparison for Part 3.2.
    tok_examples = [
        "What's the award-to-budget ratio?",
        "hw 2 use dis site",
        "Pwede ko bang i-download yung data?",
    ]
    tokenizers = [
        {
            "text": t,
            "whitespace": tokenize_whitespace(t),
            "nltk_word": tokenize_nltk(t),
            "tweet": tokenize_tweet(t),
            "tanod": words(t),
            "char_3grams": tokenize_chars(tanod_normalize(t))[:16],
        }
        for t in tok_examples
    ]
    sentence_example = "Tanod, what is a flag? Also, how is the score calculated."
    sentences = nltk.sent_tokenize(sentence_example)

    # Stop words for Part 3.3.
    stop_in_questions = Counter(t for t in all_tokens if t in STOP)
    content_after = sum(1 for t in all_tokens if t not in STOP)
    meaningful_stops = sorted({t for t in all_tokens if t in STOP} & INTENT_WORDS)

    # Stemming and lemmatization for Part 3.4.
    stem_words = (
        "flagged flags indicators calculated scoring contracts agencies algorithms "
        "limitations missing repeated splitting computed downloading was better"
    ).split()
    stem_table = [
        {
            "word": w,
            "porter": _porter.stem(w),
            "lancaster": _lancaster.stem(w),
            "lemma_noun": _lemmatizer.lemmatize(w),
            "lemma_pos": lemmatize([w])[0],
            "lemma_verb": _lemmatizer.lemmatize(w, wordnet.VERB),
        }
        for w in stem_words
    ]

    # Before and after for Part 3.7: thirteen questions across categories.
    pick = "c02 c09 c17 p04 m02 m10 t02 t19 s02 s15 a03 k01 f02".split()
    by_id = {q["id"]: q for q in questions}
    before_after = []
    for qid in pick:
        q = by_id[qid]["question"]
        toks = words(q)
        before_after.append(
            {
                "id": qid,
                "category": by_id[qid]["category"],
                "original": q,
                "normalized": tanod_normalize(q),
                "tokens": toks,
                "pos": [f"{w}/{t}" for w, t in nltk.pos_tag(toks)],
                "stopwords_removed": remove_stopwords(toks),
                "porter": porter(toks),
                "lancaster": lancaster(toks),
                "lemmas": lemmatize(toks),
                "stop_lemmas": lemmatize(remove_stopwords(toks)),
                "shortcuts_expanded": expand_shortcuts(toks),
            }
        )

    summary = {
        "n_questions": len(questions),
        "categories": Counter(q["category"] for q in questions),
        "n_tokens": len(all_tokens),
        "n_types": len(counts),
        "mean_tokens_per_question": len(all_tokens) / len(questions),
        "top_tokens": counts.most_common(25),
        "nltk_stopword_list_size": len(STOP),
        "stopword_tokens_in_questions": sum(stop_in_questions.values()),
        "content_tokens_after_removal": content_after,
        "top_stopwords": stop_in_questions.most_common(15),
        "meaningful_stopwords_present": meaningful_stops,
        "not_in_english_wordlist": sorted(
            {t for t in counts if english and t not in english and not t.isdigit()}
        )
        if english
        else None,
        "tokenizers": tokenizers,
        "sentence_example": {"text": sentence_example, "sentences": sentences},
        "stem_table": stem_table,
        "before_after": before_after,
        "shortcuts": SHORTCUTS,
    }
    (OUT / "preprocessing.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print("wrote", len(var), "question variants and preprocessing.json")


def _has_words() -> bool:
    try:
        nltk.corpus.words.words()
        return True
    except LookupError:
        return False


def show(question: str) -> None:
    """Print every step for one question (used in the recorded demonstration)."""
    toks = words(question)
    print("Original            :", question)
    print("Tanod normalization :", tanod_normalize(question))
    print("NLTK word tokens    :", tokenize_nltk(question))
    print("Tweet tokens        :", tokenize_tweet(question))
    print("POS tags            :", " ".join(f"{w}/{t}" for w, t in nltk.pos_tag(toks)))
    print("Stop words removed  :", remove_stopwords(toks))
    print("Porter stems        :", porter(toks))
    print("Lancaster stems     :", lancaster(toks))
    print("Lemmas (with POS)   :", lemmatize(toks))
    print("Shortcuts expanded  :", expand_shortcuts(toks))


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        show(" ".join(sys.argv[1:]))
    else:
        main()
