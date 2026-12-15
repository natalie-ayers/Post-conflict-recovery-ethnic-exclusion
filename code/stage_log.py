"""Stage logs (CLAUDE.md rule 5): every stage appends a short entry to log.md in the folder it writes to.

An entry records when and how the stage ran (command, git commit, whether the working tree had uncommitted changes),
the versions of the data files it read (count, size, newest modification time), its counts, and its warnings or
failures. Entries are appended, never overwritten, so log.md keeps the history of every run.

    from stage_log import append_log, files_version, Tee
    with Tee() as t:                      # optional: keep a copy of everything printed
        ...
    append_log(folder, "QA per rectangle", task, counts=[...], warnings=[...], inputs=[files_version(...)])
"""
import datetime as dt
import shlex
import subprocess
import sys
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def git_state():
    """Commit hash of HEAD, plus a note if tracked files differ from it (then the hash alone does not pin the code)."""
    run = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    h = run("rev-parse", "--short", "HEAD") or "unknown"
    dirty = run("status", "--porcelain", "--untracked-files=no")
    return h + (" (with uncommitted changes to tracked files)" if dirty else "")


def files_version(label, paths):
    """One line describing a set of input files: count, total size and newest modification time (UTC)."""
    paths = [Path(p) for p in paths]
    if not paths:
        return f"{label}: no files"
    mb = sum(p.stat().st_size for p in paths) / 2**20
    newest = max(p.stat().st_mtime for p in paths)
    when = dt.datetime.fromtimestamp(newest, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    name = paths[0].relative_to(ROOT).as_posix() if len(paths) == 1 else f"{len(paths)} files"
    return f"{label}: {name}, {mb:,.1f} MB, newest modified {when}"


def append_log(folder, stage, subject, counts, warnings=(), inputs=(), outputs=(), status="OK"):
    """Append one entry to <folder>/log.md. status is OK, FLAGS (warnings to follow up) or FAILED (stage stopped)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "log.md"
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    script = Path(sys.argv[0]).resolve()
    script = script.relative_to(ROOT).as_posix() if script.is_relative_to(ROOT) else sys.argv[0]
    cmd = "python " + " ".join(shlex.quote(a) for a in [script, *sys.argv[1:]])
    lines = [f"## {now} | {stage} | {subject} | {status}", "",
             f"- command: `{cmd}`", f"- git commit: {git_state()}"]
    lines += [f"- input {s}" for s in inputs]
    lines += [f"- output {s}" for s in outputs]
    lines += ["- counts:"] + [f"  - {c}" for c in counts]
    lines += ["- warnings: none"] if not warnings else ["- warnings:"] + [f"  - {w}" for w in warnings]
    new = not log.exists()
    with open(log, "a", encoding="utf-8") as f:
        if new:
            f.write(f"# Stage log: {folder.relative_to(ROOT).as_posix()}\n\n"
                    "One entry per run, newest last; written by code/stage_log.py. Not in git (data folder).\n\n")
        f.write("\n".join(lines) + "\n\n")
    print(f"log entry appended to {log.relative_to(ROOT).as_posix()}")


class Tee:
    """Context manager: everything printed still goes to stdout and is also kept in .text."""

    def __enter__(self):
        self.buf, self.old = StringIO(), sys.stdout
        outer = self

        class _W:
            def write(self, s):
                outer.old.write(s)
                outer.buf.write(s)

            def flush(self):
                outer.old.flush()

        sys.stdout = _W()
        return self

    def __exit__(self, *exc):
        sys.stdout = self.old
        self.text = self.buf.getvalue()
        return False
