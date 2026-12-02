#!/usr/bin/env python3
"""Build static Linux CLI executables for the offline PCIe/NVMe guest."""
import argparse
from pathlib import Path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1] / "tools" / "tomorisdctl"
TARGET = "x86_64-unknown-linux-musl"


def build(target_dir, destination, *, fixture=False):
    command = ["cargo", "rustc", "--locked", "--release", "--target", TARGET,
               "--target-dir", str(target_dir), "--manifest-path", str(PROJECT / "Cargo.toml"),
               "--bin", "tomorisdctl"]
    if fixture:
        command.extend(["--", "--cfg", "tomori_qemu_fixture"])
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
    build(target_dir, cache / "tomorisdctl")
    build(target_dir, cache / "tomorisdctl-qemu", fixture=True)


if __name__ == "__main__":
    main()
