# Sources of language-fit

Links were opened on 2026-12-24 (new checking links on 2026-12-26). Check them again by 2027-06-24, because results change with each new model. Marks: **quote** (the author states it, in our words when there are no quotation marks), **measured** (a result with numbers), **inference** (our conclusion).

## The list of languages

The column "Good for" is the usual choice of question 10. The list is open, and other languages are allowed. Text with a link comes from that source: it is measured where the cell says so, else the author states it. Text with no link is our inference.

| Language | Good for | Bad for | How well agents write and check it | Cost to install and run |
|---|---|---|---|---|
| TypeScript | Web ([Steinberger][steipete]) | A tool for users who have no Node ([Codex][codex]) | Measured: no significant difference from JavaScript. On hard tasks its type check caught real errors ([Kun Chen][kun]) | macOS, Windows and cloud: Node or a browser. Node runs a file with simple types, but does not check them ([Node][node]) |
| JavaScript | Web with no build step | Large code, because nothing checks the types | Measured: on hard tasks it shipped crashes that the type check of TypeScript stops ([Kun Chen][kun]) | macOS, Windows and cloud: nothing in a browser, else Node |
| Go | Command line tools that others install ([Steinberger][steipete], [Willison][willison]) | Data work that needs the Python libraries, and programs with a macOS screen | LLMs are "very competent at writing" it ([Willison][willison]). Very fast compile times ([McKinney][wes]) | One file with no runtime ([McKinney][wes]), for macOS, Windows and cloud. The compiler can target all three ([Go][go]). macOS asks for more steps before it runs a downloaded file ([Willison][willison]) |
| Swift | macOS and iOS programs with a screen ([Steinberger][steipete]) | Work that has no Apple part | An agent can run iOS programs with no special tools ([Steinberger][steipete]). Check packages from the terminal with `swift test`, which prints test results to the terminal ([Swift Testing][swifttest]) | Install files for macOS, Linux and Windows ([Swift][swift]). An iOS program needs a Mac to build. Cloud: a Linux build |
| Python | Data work and machine learning, where the libraries are ([McKinney][wes]) | Tools that others install, and work that needs fast test cycles ([McKinney][wes]) | Strong skills, from much training data ([McKinney][wes]). Measured: a low cost for a small task, $0.38 for each run ([mame][mame]) | Windows does not include it ([Python on Windows][pywin]). macOS has only an older one, with the tools of Apple ([Python on macOS][pymac]). Cloud: a container with Python and the libraries |
| Rust | System work ([Akita][akita]), or a part that other programs embed ([Copilot][copilot]) | Work with many small changes: a release build can take minutes ([McKinney][wes]) | The compiler finds memory bugs ([Bun][bun]). Measured: best of eight languages on easy tasks, with the largest drop on hard tasks and the highest cost ([Kun Chen][kun]) | One file with no runtime ([McKinney][wes]), for macOS, Windows and cloud. To build it, Windows needs Visual Studio, and macOS needs a linker ([Rust][rust]) |
| C# | Desktop programs for Windows only ([Akita][akita]) | Small tools for people who do not use Windows | Measured: in one task with seven languages, C# among them, the three failures that the author examined were not type errors ([Akita][akita]) | macOS, Windows and cloud: the .NET runtime, or a larger program for each system with the runtime in it ([.NET][dotnet]) |
| C++ | More code in an existing C++ program ([Akita][akita]) | A new program, because the compiler does not stop memory bugs | No agent benchmark in these sources. Check by compiling and running tests with `-fsanitize=address` to catch memory errors ([Clang ASan][asan]; our inference for agent checks) | One program for each system. The usual tools to build it on Windows are in Visual Studio ([Microsoft][msvc]), macOS needs the tools of Apple, and cloud needs a Linux build |
| C | A host that accepts only C | Tools for text, JSON or regex: the agent writes by hand what other languages import ([Kun Chen][kun]) | Measured: the lowest score of eight languages ([Kun Chen][kun]) | As C++, on macOS, Windows and cloud |
| Java or Kotlin | A program that runs on the JVM or on Android | Small command line tools: Java got small details of the options wrong ([Kun Chen][kun]) | Measured: Java had the second lowest score of eight languages ([Kun Chen][kun]). Kotlin was not in that test | macOS, Windows and cloud: a Java runtime, or a package that holds one. Each package must be made on its own system ([Oracle][jpackage]) |
| Shell | A few commands in a place that is not ours, e.g. a git hook ([a dotfiles repo][ryo], low weight) | Data, and logic with many branches | No test in these sources | macOS uses zsh by default, not bash ([Apple][zsh]). Windows runs bash scripts in WSL ([Microsoft][wsl]). Cloud: most Linux containers have a shell |
| SQL | Questions to a database | Logic that is not about the data | No agent benchmark in these sources. Check queries and schema changes on a disposable test database, e.g. an SQLite `:memory:` database that needs no disk file ([SQLite In-Memory][sqlitemem]; our inference for agent checks) | macOS, Windows and cloud: a database. SQLite needs no server ([SQLite][sqlite]) |

## What the questions use

| Question | Claim | Mark and source |
|---|---|---|
| All | In work where Python is often a poor default, 25 models over-select it, and most of these choices are automatic or driven by ease | measured: [LangChoiceBench][lcb] |
| All | In high-performance project initialization tasks, where Python is not the optimal language, it is still the choice in 58% of cases. The number is only for these tasks | measured: [Twist et al.][twist] |
| 1, 2 | A repo rule: Python for outside services and for code close to existing Python, and no duplicate work in two languages | quote: [Semgrep][semgrep] |
| 3 | Codex moved to Rust. One reason: Node v22+ was required, a blocker for some users | quote: [Codex][codex] |
| 4 | Copilot: one client, session and turn took 5.25 s before and 292 ms after, in the same process. Other changes landed too, so this is not the effect of the language alone | measured: [Copilot][copilot] |
| 5 | "Fast compile-test cycles matter more than code simplicity and readability" | quote: [McKinney][wes] |
| 6 | No source measures it by language | inference |
| 7 | Claude Code chose a stack that the model already knew | quote: [Pragmatic Engineer][cherny] |
| 7 | A small task, 600 runs: Python $0.38, Go $0.50, Rust $0.54, TypeScript $0.62 for each run. Only 3 runs failed | measured: [mame][mame] |
| 8 | Bun: many of its bugs were memory bugs, and safe Rust makes them compiler errors | quote: [Bun][bun], written by its creator |
| 8 | 112 runs in 7 languages, one task: the three failures that the author examined were not type errors | measured: [Akita][akita] |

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
[node]: https://nodejs.org/api/typescript.html
[go]: https://go.dev/doc/install/source
[swift]: https://www.swift.org/install/
[pywin]: https://docs.python.org/3/using/windows.html
[pymac]: https://docs.python.org/3/using/mac.html
[rust]: https://doc.rust-lang.org/book/ch01-01-installation.html
[dotnet]: https://learn.microsoft.com/en-us/dotnet/core/deploying/
[msvc]: https://learn.microsoft.com/en-us/cpp/build/vscpp-step-0-installation
[jpackage]: https://docs.oracle.com/en/java/javase/21/jpackage/packaging-overview.html
[zsh]: https://support.apple.com/en-us/102360
[wsl]: https://learn.microsoft.com/en-us/windows/wsl/about
[sqlite]: https://www.sqlite.org/about.html
[swifttest]: https://www.swift.org/documentation/server/guides/testing.html
[asan]: https://clang.llvm.org/docs/AddressSanitizer.html
[sqlitemem]: https://www.sqlite.org/inmemorydb.html
