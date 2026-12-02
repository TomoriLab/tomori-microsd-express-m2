#!/usr/bin/env python3
"""Build static Linux CLI executables for the offline PCIe/NVMe guest."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1] / "tools" / "tomorisdctl"
TARGET = "x86_64-unknown-linux-musl"


def build(source, target_dir, destination):
    command = ["cargo", "rustc", "--locked", "--release", "--target", TARGET,
               "--target-dir", str(target_dir), "--manifest-path", str(source / "Cargo.toml"),
               "--bin", "tomorisdctl"]
    subprocess.run(command, check=True)
    executable = target_dir / TARGET / "release" / "tomorisdctl"
    shutil.copy2(executable, destination)
    destination.chmod(0o755)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    cache = parser.parse_args().cache.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    target_dir = cache / "cargo-target"
    build(PROJECT, target_dir, cache / "tomorisdctl")
    with tempfile.TemporaryDirectory(prefix="tomori-qemu-cli-") as tmp:
        work = Path(tmp)
        for name in ("Cargo.toml", "Cargo.lock"):
            shutil.copyfile(PROJECT / name, work / name)
        shutil.copytree(PROJECT / "src", work / "src")
        original = (work / "src/linux.rs").read_text(encoding="utf-8")
        # Expose only the Linux test profile in this temporary copy. Setting
        # cfg(test) on the entire binary would also compile other OS backends.
        guard = "#[cfg(test)]\npub(crate) fn scan_qemu("
        if original.count(guard) != 1:
            raise RuntimeError("Expected the test-only scanner entry point once in linux.rs")
        (work / "src/linux.rs").write_text(
            original.replace(guard, "pub(crate) fn scan_qemu("), encoding="utf-8")
        main = work / "src/main.rs"
        entry = main.read_text(encoding="utf-8")
        if entry.count("return linux::scan();") != 1:
            raise RuntimeError("Expected a single Linux scanner selection in the CLI entry point")
        main.write_text("mod qemu_listing;\n" + entry.replace("return linux::scan();",
                        "return qemu_listing::scan();"), encoding="utf-8")
        shutil.copyfile(HERE / "fixture-linux.rs", work / "src/qemu_listing.rs")
        build(work, target_dir, cache / "tomorisdctl-qemu")


if __name__ == "__main__":
    main()
