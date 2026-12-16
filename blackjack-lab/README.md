# Blackjack experiment (offline, pretend money)

A research tool for one question from the brief in `reference/ORIGINAL_BRIEF.md`: does choosing which rounds to play, using only cards already dealt, improve the average result after 100 opening wagers? It also reports how often a session finishes ahead and how long a session takes, because those are different outcomes.

- Everything runs on your own computer. There is no network code, no account access, no live play and no wagering of any kind. All money is pretend.
- The replay tool reads recordings of rounds that are already finished.
- Every result so far comes from a simulator or from recordings labelled SYNTHETIC. **Nothing here measures a real table, and nothing here is an available opportunity.** A simulated result is not evidence that a casino game can be beaten.

Start with `REPORT.md` (what was run and what came out) and `dashboard.html` (the same results as charts; open it in a browser).

## What is in the folder

| Path | Content |
|---|---|
| `reference/equal.cpp` | the frozen program from the brief, unchanged (its hash is checked by the tests) |
| `bjlab/` | Python package: rules, engine, observer, statistics, the five phases, command line |
| `bjlab/replay/` | the recording replay engine (Phase 2) |
| `core/bjcore.cpp` | fast C++ version of the same engine, written independently of the frozen program |
| `tests/` | automated tests |
| `data/sample_events.csv` | a small SYNTHETIC recording; `data/rule_sets.json` lists verified rule sets |
| `results/` | saved results of the runs behind `REPORT.md` |
| `docs/AUDIT.md` | audit of the frozen program |
| `docs/EVENT_SCHEMA.md` | the CSV format for recordings |
| `docs/AUDIT_EXAMPLE.md` | one selected round, card by card |
| `docs/INVESTIGATION_LOG.md` | every result that looked wrong during the work, and what it turned out to be |
| `studies/negative_control_followup.py` | the follow-up run after the negative control raised an alarm (see the log, entry 6) |
| `studies/ten_dollar_stake.py` | the same simulation with a $10 flat stake, from $1,000 and from $100 (result in `results/ten_dollar_stake.json`) |
| `studies/one_week.py` | one simulated week from $1,000 at flat stakes of $5 to $100 (results in `results/one_week_40h.json` and `results/one_week_168h.json`) |
| `REPORT.md`, `dashboard.html` | generated from `results/` |

## Windows quick start

These steps were written for Windows 10 and 11 with VS Code. **They have not been executed on Windows**: every result in this folder was produced on Linux (GCC 13, Python 3). Treat the Windows steps as unverified until the tests pass on your machine. Step 3 tells you whether they do.

**1. Python.** Install Python 3.10 or newer from python.org. Open the `blackjack-lab` folder in VS Code and open a terminal (PowerShell).

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell refuses to run the activation script, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that terminal first, or use `cmd` and `.venv\Scripts\activate.bat`.

**2. A C++ compiler (optional, strongly recommended).** The full-size runs need the compiled core. Any one of these works; the tool looks for `g++`, then `clang++`, then `cl` on `PATH`.

- MSYS2: install MSYS2, run `pacman -S mingw-w64-ucrt-x86_64-gcc` in its terminal, and add `C:\msys64\ucrt64\bin` to `PATH`.
- Visual Studio Build Tools ("Desktop development with C++"): start VS Code from the "x64 Native Tools Command Prompt" so that `cl` is on `PATH`.
- LLVM: install it and add its `bin` folder to `PATH`.

To pick a particular compiler: `$env:BJLAB_CXX = "C:\msys64\ucrt64\bin\g++.exe"`.

```powershell
python -m bjlab build
```

Without a compiler everything still runs on the pure-Python engine, about 85 sessions a second on the machine used here. Quick runs then take minutes; full-size runs are not practical.

**3. Run the tests.**

```powershell
python -m bjlab test
```

Expect every test to pass. Without a compiler, the tests that need one are reported as skipped, not passed. Add `--full` for the long check (the complete 500,000-session comparison with the frozen program).

**4. Run the experiment.**

```powershell
python -m bjlab reproduce --fast          # Phase 1, about a second with the compiled core
python -m bjlab replay data\sample_events.csv --audit 2    # Phase 2 on the sample
python -m bjlab stress --fast             # Phase 3
python -m bjlab holdout --fast            # Phase 5
python -m bjlab dashboard                 # Phase 4: writes dashboard.html
python -m bjlab report                    # rewrites REPORT.md
start dashboard.html
```

Or everything at once: `python -m bjlab all --fast`, and `python -m bjlab all --full --rerun-frozen` for the full-size study.

In VS Code the same commands are available under Terminal > Run Task (`.vscode/tasks.json`).

## Commands

| Command | What it does |
|---|---|
| `python -m bjlab build` | compile the C++ core |
| `python -m bjlab test [--full]` | run the tests and save a record in `results/tests_*.json` |
| `python -m bjlab reproduce [--fast\|--full] [--rerun-frozen]` | Phase 1: compare with the frozen program three ways |
| `python -m bjlab simulate --set key=value ...` | one condition of your choice, for example `--set cut=156 natural_payout_tenths=12` |
| `python -m bjlab stress [--fast\|--full]` | Phase 3: 24 conditions, one change at a time and then combined |
| `python -m bjlab synth --out file.csv [--profile NAME]` | write a labelled synthetic recording |
| `python -m bjlab replay file.csv [--audit N] [--unlock-holdout]` | Phase 2: replay a recording |
| `python -m bjlab holdout [--fast\|--full] [--recording file.csv]` | Phase 5: tests on unseen data |
| `python -m bjlab dashboard` | Phase 4: build `dashboard.html` |
| `python -m bjlab report` | rebuild `REPORT.md` |
| `python -m bjlab all [--fast\|--full]` | reproduce, stress, holdout, dashboard, report |

`--fast` is the default. A quick run is a smoke test: it shows that the tool works, and its intervals are wide. Use `--full` before reading anything into a number.

Run sizes and times measured on the Linux machine used here (4 cores, compiled core):

| Command | Quick | Full |
|---|---|---|
| `test` | 232 tests, about 30 s | 234 tests, about 50 s |
| `reproduce` | 20,000 sessions | 500,000 sessions |
| `stress` | 4,000 sessions per condition | 200,000 sessions per condition |
| `holdout` | 4,000 sessions per seed, 2 recordings per type | 200,000 sessions per seed, 160 recordings per type |
| `all` | about 30 s | about 15 min |
| `studies/negative_control_followup.py` | `--quick`: under a minute | about 8 min |

## Using your own recordings

1. Record completed rounds in the format described in `docs/EVENT_SCHEMA.md`. Mark every witnessed shuffle; rounds before the first one cannot be used.
2. Add the table's rules to `data/rule_sets.json` only if the operator documents them, and say where.
3. `python -m bjlab replay your_file.csv` analyses the earlier shoes and leaves the later half sealed.
4. When you have finished looking at the earlier shoes, open the rest once: `python -m bjlab replay your_file.csv --unlock-holdout`. Each opening is logged.

`REPORT.md` section 6 gives planning figures for how much data a real test would need. They are large: far more for the money result than for the card prediction.

## What has and has not been verified

See section 8 of `REPORT.md` for the full list. In short:

- Reproduced: the brief's benchmark table, exactly, three ways.
- Synthetic only: every stress test, every replayed recording and every unseen-data test.
- Missing: real recordings, verified rules for any real table, real observation error rates.
- Unverified: building and running on Windows; the frozen program under MSVC or libc++ (its digits depend on the standard library); browsers other than Chromium for the dashboard.

## Reproducibility

- Runs are deterministic: the same command, seed and code give the same result file, on the Python engine and on the C++ core alike.
- Each result file records the seed, the options, a hash of the source code and the environment. `REPORT.md` section 9 says whether each saved result was made by the current code.
- Phase 5 writes its tests, pass rules, seeds and sample sizes to `results/holdout_preregistration_*.json` before it generates any data.
