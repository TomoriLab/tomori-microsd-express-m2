"""Exercise the field-update package, staging tool and Rust boot decision with disposable files."""

import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools/field_update"
FIRMWARE = ROOT / "work/A7-routing/rust/field-boot"
sys.path.insert(0, str(TOOLS))
import field_image


def run(*args):
    return subprocess.run([str(arg) for arg in args], check=True, capture_output=True, text=True).stdout.strip()


def replay(base_app, updater_cli=None, avr_recovery=False):
    boot = FIRMWARE / "dist/boot.hex"
    app = FIRMWARE / "dist/app.hex"
    if not all(path.is_file() for path in (boot, app, base_app)):
        raise ValueError("build field-boot/build.ps1 -ValidationBaseline before running this test")
    with tempfile.TemporaryDirectory(prefix="tomori-field-update-") as directory:
        temp = Path(directory)
        keyfile, factory, release, spi = (temp / name for name in ("key", "factory.zip", "release.t7u", "switch.bin"))
        packer = [sys.executable, TOOLS / "field_image.py"]
        run(*packer, "new-key", "--out", keyfile)
        run(*packer, "factory", "--key-file", keyfile, "--boot", boot, "--app", base_app,
            "--release", "1", "--out", factory)
        with zipfile.ZipFile(factory) as archive:
            (temp / "flash.bin").write_bytes(archive.read("flash.bin"))
            (temp / "journal.bin").write_bytes(archive.read("internal-eeprom.bin"))
        run(*packer, "pack", "--key-file", keyfile, "--app", app, "--release", "2", "--out", release)
        verified = run(*packer, "verify", "--key-file", keyfile, release)
        template = (ROOT / "work/A7-routing/a7_eeprom_bench_only.bin").read_bytes()
        spi.write_bytes(field_image.reserved_switch_image(template))
        before = spi.read_bytes()
        report = json.loads(run(sys.executable, TOOLS / "host.py", "stage-image", spi, release))
        staged = spi.read_bytes()
        if updater_cli:
            original_spi = temp / "factory-switch.bin"
            original_spi.write_bytes(before)
            cli_spi = temp / "cli-staged.bin"
            run(updater_cli, "firmware", "inspect", release)
            run(updater_cli, "firmware", "simulate", release, "--eeprom", original_spi, "--out", cli_spi)
            if cli_spi.read_bytes() != staged or original_spi.read_bytes() != before:
                raise RuntimeError("Rust staging and reference EEPROM differ or input was modified")
            spi = cli_spi
        unchanged = staged[:0x100] == before[:0x100] and staged[0x140:0x200] == before[0x140:0x200]
        if not unchanged or staged[0x200 + field_image.APP_SIZE:] != before[0x200 + field_image.APP_SIZE:]:
            raise RuntimeError("SPI bytes outside the package area changed")
        blob = release.read_bytes()
        if staged[0x100:0x140] != blob[:64] or staged[0x200:0x200 + field_image.APP_SIZE] != blob[64:]:
            raise RuntimeError("physical-format SPI fixture does not contain the exact staged update")
        original = (temp / "flash.bin").read_bytes()[field_image.APP_BASE:]
        if original == blob[64:]:
            raise RuntimeError("the factory and candidate apps must be different executable builds")
        runner = temp / ("engine-replay.exe" if sys.platform == "win32" else "engine-replay")
        run("rustc", "--edition=2021", "-O", Path(__file__).with_name("engine_replay.rs"), "-o", runner)
        engine_args = (runner, keyfile, temp / "flash.bin", temp / "journal.bin", spi, release)
        trace = json.loads(run(*engine_args))
        interrupted = json.loads(run(*engine_args, "--cut"))
        result = {"factory_release": 1, "field_release": report["release"], "authentication": verified,
                "previous_app_sha256": sha256(original).hexdigest(),
                "accepted_app_sha256": sha256(blob[64:]).hexdigest(),
                "switch_autoload_preserved": True, "rust_engine": trace,
                "power_loss_recovery": interrupted}
        if avr_recovery:
            # The bench template emulates an enrolled bridge for this offline MCU run.
            # Production still verifies the unit's signed mapping before packing its image.
            factory_bytes = field_image.factory_archive(
                keyfile.read_bytes(), 1, field_image.read_region(boot, 0, field_image.APP_BASE),
                original, field_image.reserved_switch_image(template))
            with zipfile.ZipFile(io.BytesIO(factory_bytes)) as archive:
                for name in ("flash.bin", "internal-eeprom.bin", "switch-eeprom.bin"):
                    (temp / name).write_bytes(archive.read(name))
            cases = run("node", FIRMWARE / "tests/target.cjs", "--factory-recovery", temp)
            result["forced_factory_recovery"] = [json.loads(line) for line in cases.splitlines()]
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-app", type=Path, default=FIRMWARE / "target/validation/baseline-app.hex")
    parser.add_argument("--updater-cli", type=Path, help="also stage with this native tomorisdctl executable")
    parser.add_argument("--avr-recovery", action="store_true", help="execute the held-button factory recovery path in avr8js")
    args = parser.parse_args()
    try:
        print(json.dumps(replay(args.baseline_app, args.updater_cli.resolve() if args.updater_cli else None,
                                args.avr_recovery), indent=2))
    except subprocess.CalledProcessError as exc:
        sys.exit(f"{exc}\n{exc.stdout}{exc.stderr}")
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"Field update replay failed: {exc}")
