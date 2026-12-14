# Ground rules

1. **Names and definitions come from the files.** Read column names, units and definitions from the actual files and their documentation. If a field is not documented, stop and ask Nat. Never guess a variable name or meaning.
2. **Everything is a committed script.** No throwaway code for anything that produces a number in a table or figure. One script per stage, run from the repo root.
3. **Sample rules live in one config file** (`config/sample_rules.yaml`), with a date and a one-line reason for every change. Never hard-code a rule in an analysis script. Technical settings that change numbers (grid definition, simplification tolerances and the like) live in `config/pipeline.yaml`, also with a date and reason for every change. Scripts read both through `code/rules.py`.
4. **Lock the specification before looking at results.** Write the main spec and the exploratory checks in `docs/prespec_poc.md` first. Any later change goes into a "deviations" section with the date and the reason.
5. **Every stage writes a short log** (`log.md` in the folder it writes to) with counts (events, countries, cells), warnings, and the git commit hash and data file versions used.
6. **Data stay out of git.** Keep a `data/README.md` listing each dataset's source, version, access date and local path, and a `data/manifest.csv` with file name, columns and row counts.
7. **Seeds and versions.** Set random seeds; record package versions in `requirements.txt`.
8. **Stop and report, don't push on.** If a check fails (see stop rules in section 5), write the failure into the log and stop. Do not work around it.
9. **Say what the result is.** Label every estimate with the sample, window, number of events and countries, and the number of clusters. Call all PoC results exploratory.
