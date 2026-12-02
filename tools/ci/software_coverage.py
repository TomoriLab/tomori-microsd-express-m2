"""Measure executable source lines and branch outcomes for A7 software on this host."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]
FIRMWARE = Path("work/A7-routing/rust")
BOOT = FIRMWARE / "field-boot"
CLI = Path("tools/tomorisdctl")
CRATES = (FIRMWARE, BOOT, CLI)
SERVICE_DIRS = (Path("tools/field_update"), Path("tools/firmware_update"))
NIGHTLY = "+nightly-2026-06-01"

# Files whose entire implementation is compiled for a different target may lack host maps.
SOURCE_TARGETS = {
    **{(FIRMWARE / "src" / name).as_posix(): "AVR" for name in ("board.rs", "main.rs", "startup.rs", "timing.rs")},
    **{(BOOT / "src" / name).as_posix(): "AVR" for name in ("main.rs", "memory.rs", "platform.rs")},
    **{(CLI / "src" / name).as_posix(): "Linux" for name in ("linux.rs", "live.rs", "qualification.rs")},
    (CLI / "src/windows.rs").as_posix(): "Windows",
}
PRODUCT_TARGETS = {"Linux", "Windows", "Darwin", "AVR"}


def run(*args, env=None, capture=False):
    proc = subprocess.run(args, cwd=ROOT, env=env, capture_output=capture, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode:
        if capture:
            for line in proc.stdout.splitlines():
                if line.startswith('{"reason":'):
                    entry = json.loads(line)
                    if entry["reason"] == "compiler-message":
                        print(entry["message"]["rendered"], file=sys.stderr)
                else:
                    print(line, file=sys.stderr)
            print(proc.stderr, file=sys.stderr)
        proc.check_returncode()
    return proc.stdout


def rust_sources():
    return {path.relative_to(ROOT).as_posix(): path for crate in CRATES
            for path in (ROOT / crate / "src").rglob("*.rs")
            if path.name != "tests.rs" and "tests" not in path.parts}


def python_sources():
    return {path.relative_to(ROOT).as_posix(): path for directory in SERVICE_DIRS
            for path in (ROOT / directory).rglob("*.py") if not path.name.startswith("test_")}


def source_hashes():
    return {name: hashlib.sha256(path.read_bytes()).hexdigest()
            for name, path in sorted((rust_sources() | python_sources()).items())}


def test_lines(source):
    """Ignore only top-level inline unit-test modules, keeping later production items."""
    ignored = set()
    lines = source.splitlines()
    for start, line in enumerate(lines):
        if line.strip() != "#[cfg(test)]" or start + 1 == len(lines):
            continue
        if not re.fullmatch(r"(?:pub\(crate\) )?mod tests \{", lines[start + 1]):
            continue
        end = next(i for i in range(start + 2, len(lines)) if lines[i] == "}")
        ignored.update(range(start + 1, end + 2))
    return ignored


def lcov_files(records, sources):
    """Union repeated translation units without counting the same outcome twice."""
    observations = {}
    active = None
    for row in records.splitlines():
        kind, _, fields = row.partition(":")
        if kind == "SF":
            path = Path(fields)
            active = None
            try:
                name = (ROOT / path).resolve().relative_to(ROOT).as_posix()
            except ValueError:
                continue
            if name in sources:
                active = observations.setdefault(name, ({}, {}))
        elif active is not None and kind in ("DA", "BRDA"):
            values = fields.split(",")
            line = int(values[0])
            if kind == "DA":
                key, count, counts = line, values[1], active[0]
            else:
                key, count, counts = (line, values[1], values[2]), values[3], active[1]
            counts[key] = counts.get(key, False) or (count != "-" and int(count) > 0)
    return observations


def counts(observed):
    return {"covered": sum(observed.values()), "total": len(observed),
            "missing": [key for key, hit in sorted(observed.items()) if not hit]}


def declarations_only(source):
    # Recognize only simple declarations so new executable items cannot silently disappear.
    declaration = re.compile(r"(?:pub(?:\(\w+\))? )?(?:mod \w+|const \w+: [^{}]+)\s*;")
    return all(not line.strip() or line.startswith(("//", "#![")) or declaration.fullmatch(line)
               for line in source.splitlines())


def rust_report(records, sources):
    observed = lcov_files(records, sources)
    files, unmeasured = {}, {}
    for name, path in sorted(sources.items()):
        if name not in observed:
            if declarations_only(path.read_text(encoding="utf-8")):
                reason = "declarations only"
            elif name in SOURCE_TARGETS and SOURCE_TARGETS[name] != platform.system():
                reason = f"{SOURCE_TARGETS[name]} target; no map on this host"
            else:
                reason = "expected host source has no coverage map"
            unmeasured[name] = reason
            continue
        line_counts, branch_counts = observed[name]
        ignored = test_lines(path.read_text(encoding="utf-8"))
        files[name] = {
            "lines": counts({line: hit for line, hit in line_counts.items() if line not in ignored}),
            "branches": counts({key: hit for key, hit in branch_counts.items() if key[0] not in ignored}),
        }
    return files, unmeasured


def rust_coverage(out, temp):
    sysroot = Path(run("rustc", NIGHTLY, "--print", "sysroot", capture=True).strip())
    host = re.search(r"^host: (\S+)", run("rustc", NIGHTLY, "-vV", capture=True), re.M)[1]
    llvm = sysroot / "lib/rustlib" / host / "bin"
    env = {**os.environ, "RUSTFLAGS": "-C instrument-coverage -Z coverage-options=branch",
           "LLVM_PROFILE_FILE": str(temp / "%p-%m.profraw"), "CARGO_TARGET_DIR": str(temp / "target")}
    objects = set()
    for crate in CRATES:
        cargo = ["cargo", NIGHTLY, "test", "--locked", "--manifest-path", crate / "Cargo.toml"]
        for row in run(*cargo, "--no-run", "--message-format=json", env=env, capture=True).splitlines():
            item = json.loads(row)
            if item["reason"] == "compiler-artifact" and item["profile"]["test"] and item["executable"]:
                objects.add(item["executable"])
        run(*cargo, env=env)
    cargo = ["cargo", NIGHTLY, "build", "--locked", "--manifest-path", CLI / "Cargo.toml"]
    entries = [json.loads(row) for row in run(*cargo, "--message-format=json", env=env, capture=True).splitlines()]
    binary, = [item["executable"] for item in entries if item.get("executable")]
    objects.add(binary)
    for args in (["--help"], ["--version"], ["list", "--json"]):
        run(binary, *args, env=env, capture=True)
    profiles = list(temp.glob("*.profraw"))
    if not profiles:
        raise ValueError("no Rust execution profiles were recorded")
    profile = temp / "merged.profdata"
    run(llvm / "llvm-profdata", "merge", "-sparse", *profiles, "-o", profile)
    first, *others = sorted(objects)
    options = [arg for obj in others for arg in ("-object", obj)]
    records = run(llvm / "llvm-cov", "export", "-format=lcov", "-skip-functions",
                  f"-instr-profile={profile}", first, *options, capture=True)
    (out / "rust.lcov").write_text(records, encoding="utf-8")
    files, unmeasured = rust_report(records, rust_sources())
    if not files or not any(item["branches"]["total"] for item in files.values()):
        raise ValueError("Rust instrumentation reported no product branches")
    return files, unmeasured


def python_coverage(out, temp):
    data = temp / "python.coverage"
    command = [sys.executable, "-m", "coverage"]
    for directory in SERVICE_DIRS:
        run(*command, "run", "--branch", "--append", f"--data-file={data}",
            "-m", "unittest", "discover", "-s", directory)
    names = sorted(python_sources())
    result = out / "python.json"
    run(*command, "json", f"--data-file={data}", "-o", result, *names)
    observed = {Path(name).as_posix(): info for name, info in json.loads(result.read_text())["files"].items()}
    if set(observed) != set(names):
        raise ValueError("coverage.py did not report every Python service source")
    files = {}
    for name, info in observed.items():
        files[name] = {}
        for metric in ("lines", "branches"):
            executed = info["executed_" + metric]
            missing = info["missing_" + metric]
            files[name][metric] = {"covered": len(executed), "total": len(executed) + len(missing),
                                   "missing": missing}
    return files


def totals(files):
    return {metric: {key: sum(item[metric][key] for item in files.values())
                     for key in ("covered", "total")} for metric in ("lines", "branches")}


def write_step_summary(path, summary):
    rows = [f"### Software coverage on {summary['platform']} (target 100%)", "",
            "| Scope | Executable lines | Branch outcomes |", "|---|---:|---:|"]
    for language in ("rust", "python"):
        cells = []
        for metric in ("lines", "branches"):
            covered, total = (summary[language][metric][key] for key in ("covered", "total"))
            cells.append(f"{covered}/{total} ({100 * covered / total:.2f}%)" if total else "unmeasured")
        rows.append(f"| {language.capitalize()} | {' | '.join(cells)} |")
    unmapped = sum(reason != "declarations only" for reason in summary["unmeasured_rust_sources"].values())
    rows.extend(["", f"Rust source files without execution maps: {unmapped}, "
                     f"including {len(summary['unexpected_unmapped_host_sources'])} expected on this host. "
                     "See summary.json for per-file misses and source hashes.", ""])
    with Path(path).open("a", encoding="utf-8") as file:
        file.write("\n".join(rows) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--enforce-target", action="store_true",
                        help="require 100%% of host lines and branch outcomes and maps for all expected host sources")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    hashes = source_hashes()
    with tempfile.TemporaryDirectory() as folder:
        rust, gaps = rust_coverage(output, Path(folder))
        python = python_coverage(output, Path(folder))
    if source_hashes() != hashes:
        raise RuntimeError("product sources changed during coverage collection; rerun against one revision")
    summary = {"platform": platform.system(), "target_percent": 100,
               "scope": "Rust firmware, bootloader and native CLI; Python field update and service tools",
               "source_sha256": hashes, "rust_toolchain": NIGHTLY.lstrip("+"),
               "denominator": "Compiler-mapped executable lines and branch outcomes on this host. "
                              "Other OS-only functions, AVR-only machine code and physical measurements "
                              "require separate evidence.",
               "rust": totals(rust), "python": totals(python), "unmeasured_rust_sources": gaps,
               "files": rust | python}
    host = summary["platform"]
    summary["unexpected_unmapped_host_sources"] = sorted(
        name for name, reason in gaps.items() if reason != "declarations only" and SOURCE_TARGETS.get(name, host) == host)
    summary["at_target"] = (not summary["unexpected_unmapped_host_sources"]
                            and all(m["covered"] == m["total"] and m["total"] > 0
                                    for lang in ("rust", "python") for m in summary[lang].values()))
    summary["at_product_target"] = None
    summary["product_targets_outside_report"] = sorted(PRODUCT_TARGETS - {host})
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    for lang in ("rust", "python"):
        for metric, values in summary[lang].items():
            print(f"{lang} {metric}: {values['covered']}/{values['total']}")
    if step_summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        write_step_summary(step_summary, summary)
    print(f"unexpected unmapped host sources: {len(summary['unexpected_unmapped_host_sources'])}; "
          f"native target attained: {summary['at_target']}")
    return int(args.enforce_target and not summary["at_target"])


if __name__ == "__main__":
    sys.exit(main())
