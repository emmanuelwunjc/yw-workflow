#!/usr/bin/env python3
"""Negation-then-correction patterns for claude-md-guard.py (CLAUDE.md rule 3)."""

import re

# CLAUDE.md section 1 bans defining a thing by what it is not before saying what
# it is. This BLOCKS a turn, so it is tuned for precision over recall: a guard
# whose false positives burn the session block budget stops the em-dash rule
# (which has near-zero false positives) from being enforced at all.
#
# Every pattern therefore requires the CORRECTIVE HALF to be present. A bare
# negative ("Not yet.", "Not a single test failed.") is never the construction,
# because nothing is being substituted for what was denied. An earlier version
# matched sentence-initial "Not" plus a determiner and tripped on 23 of 35
# ordinary engineering sentences; that is what these patterns exist to avoid.
_CORRECTION = (
    r"(?:it|they|that|this)(?:'s|'re|\s+is|\s+are|\s+was|\s+were)\s+"
    # "it is also simpler" / "...locally too" are additive, not substitutions
    r"(?!also\b)(?![^.!?\n]{0,40}\btoo\b)"
)

NEGATION_PATTERNS = [
    # "Not a progress report. What the agents did is your bookkeeping."
    # The fragment alone is not enough: a following clause of four or more words
    # on the same line is what makes it the substitution rather than a plain
    # negative. "Not a bug." and "> Not a bug." have nothing following, so they
    # pass.
    (re.compile(
        r"(?m)(?:^[\s>*+-]*|(?<=[.!?] ))"
        # same line only: \s would cross into the next list item, making an
        # unrelated bullet look like the restatement.
        r"Not\s+(?:a|an|the)\s+[^.!?\n]{2,70}\.[ \t]+"
        # ponytail: opener blacklist, not a parser. A following clause starting
        # with an imperative or a participle ("Filed as issue #42", "Set FOO=1")
        # is a separate fact rather than a restatement. Widen the list if a real
        # miss shows up.
        r"(?!(?:[A-Z]\w*ed|Set|Run|Use|See|Add|Try|Check|Do|Go|Make|Write|Fix"
        r"|Ship|Keep|Open|Send|Prefer|Leave|Pick|Skip|Drop|Read|Start|Stop"
        r"|Treat|Put|File|Note|Merge|Land)\b)"
        r"(?:\S+\s+){3,}\S"
    ), 'a "Not X. Y." substitution'),
    # "Not a review of the branch, but a read of the diff."
    # "only" is excluded: "Not only did the build pass, but coverage rose" is
    # the additive construction, which is fine.
    (re.compile(
        r"(?im)(?:^[\s>*+-]*|(?<=[.!?] ))"
        r"Not\s+(?:a|an|the|just|simply|merely)\s+[^.!?\n]{2,90},\s*but\s+"
        # The sentence anchor above is what does the work here: the rhetorical
        # form opens a sentence. The auxiliary blacklist and the determiner
        # below only catch the easiest independent clauses, and a lexical verb
        # ("but the reviewer asked for it anyway") still gets through. That
        # residue is recorded in the self-test rather than papered over.
        r"(?![^.!?\n]{0,45}\b(?:is|are|was|were|has|have|had|do|does|did|can|will"
        r"|would|should|could|may|might|must|please|let)\b)"
        r"(?:a|an|the)\s+\w+"
    ), 'a "Not X, but Y" pair'),
    # "It's not just X, it's Y" anywhere in the sentence. The "also" exclusion
    # keeps "Not only is the parser faster, it is also simpler" out.
    (re.compile(
        r"(?i)\bnot\s+(?:just|only|simply|merely)\s+[^.!?\n]{1,80}[,;.]\s*"
        + _CORRECTION
    ), 'an "It\'s not just X, it\'s Y" pair'),
    # "This is not documentation, it is a contract."
    (re.compile(
        r"(?im)(?:^[\s>*+-]*|"
        # "e.g. " and "i.e. " end in a dot without ending a sentence, so they
        # would otherwise manufacture an anchor mid-sentence. A single-word
        # abbreviation ("No. 3") is rarer and left alone.
        r"(?<![A-Za-z]\.[A-Za-z]\. )(?<=[.!?] ))"
        # a subordinating conjunction makes the negation a CONDITION and the
        # "it is a ..." its consequence, with nothing substituted:
        # "If the value is not present in the cache, it is a miss."
        r"(?!(?:if|when|where|unless|because|since|whenever|while|as|until"
        r"|after|before|though|although)\b)"
        r"[^.!?\n]{0,80}?\b(?:is|are|was|were)\s+not\b[^.!?\n]{1,70}[,;]\s*"
        + _CORRECTION + r"(?:a|an|the)\s+\w+"
    ), 'an "X is not A, it is B" pair'),
    # "X isn't about A, it's about B"
    (re.compile(
        r"(?i)\b(?:isn't|is not|aren't|are not|wasn't|was not|'s not|'re not)"
        r"\s+about\b"
        r"[^.!?\n]{0,70}[.,;]\s*(?:it|they|that)(?:'s|'re|\s+is|\s+are)\s+about\b"
    ), 'an "X isn\'t about A, it\'s about B" pair'),
    # "Less ceremony, more shipping" / "less about ceremony and more about
    # shipping". "than" is excluded so "Less than 5, more than 2" passes.
    (re.compile(
        r"(?im)"
        # "less about ceremony and more about shipping", anywhere
        r"\bless\s+about\s+\w+[^.!?\n]{0,50}\s+and\s+more\s+about\b"
        # "less a framework, more a convention": the determiner marks a
        # substituted noun rather than a comparison, so it holds mid-sentence.
        r"|\bless\s+(?:a|an|as\s+a)\s+\w+[^.!?\n]{0,40},\s*more\s+(?!than\b)\w+"
        # "Less ceremony, more shipping." Bare adjectives ("less risky, more
        # work") are an ordinary comparison mid-sentence, so this form counts
        # only when it opens the sentence, which is where the rhetoric lives.
        r"|(?:^[\s>*+-]*|(?<=[.!?] ))Less\s+(?!than\b)\w+[^.!?\n]{0,40},"
        r"\s*more\s+(?!than\b)\w+"
    ), 'a "Less X, more Y" pair'),
]


def find_negation(text, patterns=None):
    """Return (label, quote) for the first banned construction, or None.

    Emphasis markers are stripped first so `**Not a backlog.**` is seen the same
    as the bare sentence; without this the bolded form (the common one) escapes.
    """
    flat = text.replace("**", "").replace("*", "").replace("_", "")
    for pattern, label in (NEGATION_PATTERNS if patterns is None else patterns):
        hit = pattern.search(flat)
        if hit:
            return label, hit.group(0).strip()[:90]
    return None
