"""Data tables for hooks/tests/needs-you-atomicity-guard-selftest.py."""

BUNDLED_ASKS = (
    "1) \u9009A 2) \u9009B\uff1f",
    "\uff11\uff09\u65b9\u6848A \uff12\uff09\u65b9\u6848B\uff1f",
    "1\u3001\u5f00\u53c9 2\u3001\u889c\u5b50\uff1f",
    "\uff11\u3001\u7532 \uff12\u3001\u4e59\uff1f",
    "(1) \u989c\u8272 (2) \u5c3a\u7801\uff1f",
    "\uff08\uff11\uff09A \uff08\uff12\uff09B\uff1f",
    "\uff11\uff0e A \uff12\uff0e B\uff1f",
    "\u2460 \u65b9\u6848A \u2461 \u65b9\u6848B\uff1f",
    "\u7b2c\u4e00\u9879\u9009A\uff0c\u7b2c\u4e8c\u9879\u9009B\uff1f",
    "\u95ee\u98981: A \u95ee\u98982: B\uff1f",
    "\u3010\u989c\u8272\u3011\u9ed1 \u3010\u957f\u5ea6\u3011\u77ed\uff1f",
    "(a) Color (b) Size?",
    "A. Color B. Size?",
    "First, keep A. Second, deploy B?",
    "Choose:\n- A\n- B",
    "1. First\n2. Second?",
)

BUNDLER_PHRASES = (
    "\u8fd9\u4e24\u9879\u4e00\u5e76\u5b9a\u4e0b\u5417\uff1f",
    "\u987a\u4fbf\u786e\u8ba4\u4e0b\u4e00\u6b65\uff1f",
    "\u8fd9 2 \u4e2a\u95ee\u9898\u600e\u4e48\u9009\uff1f",
    "\u5206\u522b\u9009\u4e00\u4e0b\uff1f",
    "Answer both questions?",
    "Decide all 3 questions?",
    "\u8981\u4e0d\u8981\u5220\u65e7\u8868\uff1b\u4ee5\u53ca\u662f\u5426\u91cd\u542f\u670d\u52a1\uff1f",
)

RULE_PAIRS = (
    ("Keep A? Or switch to B?", "Pick A or B?"),
    ("(1) Keep A (2) Keep B?", "(1) Keep option A?"),
    ("1\u3001\u9009A 2\u3001\u9009B\uff1f", "\u5148\u6539\u7b2c1\u30012\u7ae0\uff1f"),
    ("1. First\n2. Second?", "1. Keep single step?"),
    ("\u2460 \u65b9\u6848A \u2461 \u65b9\u6848B\uff1f", "\u2460 \u53ea\u4fdd\u7559\u65b9\u6848A\u5417\uff1f"),
    ("\u7b2c\u4e00\u9879\u9009A\uff0c\u7b2c\u4e8c\u9879\u9009B\uff1f", "\u7b2c\u4e00\u9879\u9009A\u5417\uff1f"),
    ("Q1: A Q2: B?", "Q1: Keep option A?"),
    ("\u3010\u989c\u8272\u3011\u9ed1 \u3010\u957f\u5ea6\u3011\u77ed\uff1f", "\u3010\u8863\u6a71\u6bd4\u4f8b 2/6\u3011\u65b9\u6848A\u5417\uff1f"),
    ("Choose:\n- A\n- B", "- Keep option A?"),
    ("Answer both questions?", "Both options work, pick A?"),
    ("\u8fd9\u4e24\u9879\u4e00\u5e76\u5b9a\u4e0b\u5417\uff1f", "\u8fd9\u4e24\u4e2a\u65b9\u6848\u9009\u54ea\u4e2a\uff1f"),
    ("\u987a\u4fbf\u786e\u8ba4\u4e0b\u4e00\u6b65\uff1f", "\u8bf7\u786e\u8ba4\u4e0b\u4e00\u6b65\uff1f"),
    ("The log says \"Retry?\" every minute. Disable that job?", "The log says Retry every minute. Disable that job?"),
)

GOOD_ASKS = (
    "\u3010\u8863\u6a71\u6bd4\u4f8b 2/6\u3011\u82cf\u76c8\u5149\u817f\u548c\u9ed1\u4e1d\u5360\u6bd4\u600e\u4e48\u5b9a\uff1f",
    "Keep 1-2 sentences or 1 \u81f3 3 \u573a?",
    "\u8fd9\u4e24\u4e2a\u65b9\u6848\u9009\u54ea\u4e2a\uff1f",
    "\u7b2c15\u7ae0\u5148\u5199\u8fd8\u662f\u5148\u6539\u7b2c1\u30012\u7ae0\uff1f",
    "\u7528\u65b9\u6848A\u8fd8\u662fB\uff08\u4f8b\u5982\uff1a1\u3001\u9ed1\u4e1d\uff1b2\u3001\u5149\u817f\uff09\uff1f",
    "See https://example.com/a?x=1&y=2 and `?` in code: merge v1.2 (2026)?",
    "Which option (e.g. 'A?' or 'B?') should we pick?",
    "Which option (for example, 'A?' or 'B?') should we pick?",
    "Which option (such as 'A?' or 'B?') should we pick?",
    "The cap is 20. The retry count is 3. Raise the cap?",
    "Keep the cap (now 5) or raise it (to 8)?",
    "Move the launch from Q1 to Q2 or keep it?",
    "\u7b2c1\u6b65\u5df2\u5b8c\u6210\uff0c\u5f00\u59cb\u7b2c2\u6b65\u5417\uff1f",
    "\u9009\u3010\u65b9\u6848A\u3011\u8fd8\u662f\u3010\u65b9\u6848B\u3011\uff1f",
    "Close the thread that raised two questions?",
    "\u8fd9\u4e24\u4e2a\u90fd\u5220\u6389\u5417\uff1f",
    "\u8fd9\u51e0\u4e2a\u68c0\u67e5\u90fd\u8fc7\u4e86\uff0c\u73b0\u5728\u5408\u5e76\u5417\uff1f",
    "\u987a\u4fbf\u5b9a\u65f6\u5907\u4efd\u5417\uff1f",
    "\u6309\u673a\u5668\u4eba\u5206\u522b\u5b9a\u65f6\u8dd1\u5417\uff1f",
    "Keep (a) or (b)?",
    "First, check if the second step works?",
    "\u652f\u6301\u6697\u8272\u4ee5\u53ca\u5bfc\u51fa\u5417\uff1f",
)

BAD_PARENS = (
    "Pick one (A? Or B?)",
    "Pick one (i.e. keep A? Or switch to B?)",
)

ALERT_COMMENT = (
    "Quota watchdog triggered (1 terminal stop(s), 2 exhausted bot chat(s)).\n"
    "WARNING: yw-models failover all failed (exit 1: lock held).\n"
    "WARNING: terminal failover failed for /work/a (worker, exit 2: busy).\n"
    "Switch these bots in Orca -> Bots -> <bot> -> Settings:\n"
    "- Alpha Bot: antigravity/gemini-4 (Home)\n"
    "- Beta Bot: antigravity/gemini-4 (Home)"
)

WATCHDOG_ASKS = (
    ("Resolve the failed failover and switch listed Claude bot Home Chats in Orca?",
     ("Resolved and switched", "Retry failover")),
    ("Switch listed Claude bot Home Chats to Antigravity Gemini in Orca bot settings?",
     ("Switched in Orca UI", "Keep on Claude")),
    ("Acknowledge agy quota failover to Claude?",
     ("Acknowledged", "Reset to Antigravity")),
    ("Check the failed quota failover above and recover the listed target?",
     ("Recovered", "Retry failover")),
)

WRAPPER_CMDS = (
    "env FOO=1 orca --json bot item set 7 --status needs-you --ask 'A? B?'",
    "bash -c 'orca bot item set 7 --status needs-you --ask \"A? B?\"'",
    "(orca bot item set 7 --status=needs-you --ask 'A? B?')",
    '"${ORCA_CLI_COMMAND:-orca}" bot item set 7 --status needs-you --ask "A? B?"',
    "/usr/local/bin/orca bot item set 7 --status needs-you --ask 'A? B?'",
    "orca.exe bot item set 7 --status needs-you --ask 'A? B?'",
    "bash /x/skills/needs-you/ask.sh 7 --status needs-you --ask 'A? B?'",
    "out=$(orca bot item set 7 --status needs-you --ask 'Keep A? Or pick B?')",
    "res=$(orca bot item set 7 --status needs-you --ask 'Keep A? Or pick B?' --json) && echo $res",
    'out="$(orca bot item set 7 --status needs-you --ask \'Keep A? Or pick B?\')"',
    "while true; do orca bot item set 7 --status needs-you --ask 'A? B?'; done",
    "echo $((1 << 2)) && orca bot item set 7 --status needs-you --ask 'A? B?'",
    'D="$(date)" orca bot item set 7 --status needs-you --ask \'A? B?\'',
    'env D="$(date)" orca bot item set 7 --status needs-you --ask \'A? B?\'',
    "X='(x)' orca bot item set 7 --status needs-you --ask 'A? B?'",
    "X='{\"a\":1}' orca bot item set 7 --status needs-you --ask 'A? B?'",
    'if true; then X="$(date)" orca bot item set 7 --status needs-you --ask \'A? B?\'; fi',
)
