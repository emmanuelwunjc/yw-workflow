# Sources of language-fit

Each link was opened on 2026-12-24. Check them again by 2027-06-24, because results change with each new model. Marks: **quote** (the author says it), **measured** (a result with numbers), **inference** (our conclusion).

## The usual choice for a kind of work

Only for question 10. The list is open, and other languages are allowed.

| Language | Usual work | Mark and source |
|---|---|---|
| TypeScript | Web | quote: [Steinberger][steipete] |
| JavaScript | Web with no build step | inference. One test found no significant difference from TypeScript: [Kun Chen][kun] |
| Go | Command line tools that others install | quote: [Steinberger][steipete], [Willison][willison] |
| Swift | macOS and iOS programs with a screen | quote: [Steinberger][steipete] |
| Python | Data work and machine learning, where the libraries are | quote: [McKinney][wes] |
| Rust | System work, or a part that other programs embed | quote: [Akita][akita], [Copilot][copilot] |
| C# | Desktop programs for Windows only | quote: [Akita][akita] |
| C++ | More code in an existing C++ program | quote: [Akita][akita] |
| C | A host that accepts only C | inference |
| Java or Kotlin | A program that runs on the JVM or on Android | inference |
| Shell | A few commands in a place that is not ours, e.g. a git hook | quote: [a dotfiles repo][ryo], low weight |
| SQL | Questions to a database | inference |

## What the questions use

| Question | Claim | Mark and source |
|---|---|---|
| All | Python is over-selected by 25 models, and most of these choices are automatic or driven by ease | measured: [LangChoiceBench][lcb] |
| All | Where Python is not the optimal language, it is still the choice in 58% of cases | measured: [Twist et al.][twist] |
| 1, 2 | A repo rule: Python for outside services and for code close to existing Python, and no duplicate work in two languages | quote: [Semgrep][semgrep] |
| 3 | Codex moved to Rust. One reason: Node v22+ was required, a blocker for some users | quote: [Codex][codex] |
| 4 | Copilot: one client, session and turn took 5.25 s before and 292 ms after. Other changes landed too, so this is not the effect of the language alone | measured: [Copilot][copilot] |
| 5 | "Fast compile-test cycles matter more than code simplicity and readability" | quote: [McKinney][wes] |
| 6 | No source measures it by language | inference |
| 7 | Claude Code chose a stack that the model already knew | quote: [Pragmatic Engineer][cherny] |
| 7 | A small task, 600 runs: Python $0.38, Go $0.50, Rust $0.54, TypeScript $0.62 for each run. Only 3 runs failed | measured: [mame][mame] |
| 8 | Bun: many of its bugs were memory bugs, and safe Rust makes them compiler errors | quote: [Bun][bun], written by its owner |
| 8 | 112 runs in 7 languages: no failure was a type error | measured: [Akita][akita], one task |

Position of question 6 (inference): the first five questions use facts that can make a language impossible or that decide if work can be checked. Question 6 comes next, because a count in the repo is stronger than an opinion about agents.

## The cost of one more language

- [Prisma][prisma] moved from Rust to TypeScript. It names simpler contributions, no native binaries, and no data conversion between the two languages. (quote)
- [Copilot][copilot]: whole numbers became decimal numbers at the boundary, so programs in Go and C# rejected them. The compiler did not find it. (quote)

[steipete]: https://steipete.me/posts/2025/shipping-at-inference-speed
[wes]: https://wesmckinney.com/blog/agent-ergonomics/
[willison]: https://simonwillison.net/2026/Feb/4/distributing-go-binaries/
[codex]: https://github.com/openai/codex/discussions/1174
[copilot]: https://github.blog/ai-and-ml/github-copilot/migrating-the-github-copilot-runtime-to-rust-using-copilot/
[bun]: https://bun.com/blog/bun-in-rust
[akita]: https://akitaonrails.com/en/2026/10/11/are-there-better-languages-for-programming-with-llms/
[lcb]: https://arxiv.org/abs/2608.06041
[twist]: https://arxiv.org/abs/2503.17181
[prisma]: https://www.prisma.io/blog/from-rust-to-typescript-a-new-chapter-for-prisma-orm
[cherny]: https://newsletter.pragmaticengineer.com/p/how-claude-code-is-built
[kun]: https://raw.githubusercontent.com/kunchenguid/kun/HEAD/content/2026-06-10_substack_evaluating-the-effectiveness-of-programming-languages-for-agents.md
[mame]: https://github.com/mame/ai-coding-lang-bench
[semgrep]: https://github.com/semgrep/semgrep/blob/HEAD/AGENTS.md
[ryo]: https://github.com/ryoppippi/dotfiles/blob/HEAD/AGENTS.md
