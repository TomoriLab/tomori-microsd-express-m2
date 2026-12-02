#!/usr/bin/env python3
"""Exercise a Linux PCIe hotplug driver with a disposable ext4 NVMe backend."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import selectors
import shutil
import socket
import subprocess
import tempfile
import time


class Monitor:
    def __init__(self, path, process):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(10)
        for _ in range(150):
            if process.poll() is not None:
                raise RuntimeError(process.stdout.read().decode(errors="replace"))
            try:
                self.sock.connect(str(path))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                time.sleep(.1)
        self.stream = self.sock.makefile("rwb", buffering=0)
        self.events = []
        if "QMP" not in json.loads(self.stream.readline()):
            raise RuntimeError("missing QMP greeting")
        self.command("qmp_capabilities")

    def command(self, name, **arguments):
        self.stream.write(json.dumps({"execute": name, "arguments": arguments}).encode() + b"\r\n")
        while True:
            reply = json.loads(self.stream.readline())
            if "event" in reply:
                self.events.append(reply)
            elif "error" in reply:
                raise RuntimeError(reply)
            else:
                return reply["return"]

    def close(self):
        self.stream.close()
        self.sock.close()


def verify_adapter_listings(lines):
    production, snapshots, selected, control = [], [], None, None
    for line in lines:
        if line.startswith("UPSTREAM selected="):
            selected = line.split("=", 1)[1].split(" ", 1)[0]
        elif line.startswith("CONTROL upstream="):
            control = line.split("=", 1)[1]
        elif line.startswith("RUST-PRODUCTION "):
            production.append(json.loads(line.removeprefix("RUST-PRODUCTION ")))
        elif line.startswith("RUST-FIXTURE state="):
            state, data = line.removeprefix("RUST-FIXTURE state=").split(" ", 1)
            snapshots.append((state, json.loads(data)))
    if production != [{"adapters": []}]:
        raise RuntimeError(f"Production PCI profile must reject TI switches: {production!r}")
    if not selected or not control or selected == control:
        raise RuntimeError("Positive and negative upstream controls missing")
    states = ("A", "empty", "B", "empty", "A")
    if [state for state, _ in snapshots] != list(states):
        raise RuntimeError("Incomplete Rust CLI snapshots for the swap sequence")
    card_models = {"A": ["QEMU SD Express Alpha"], "empty": [], "B": ["QEMU SD Express Beta"]}
    for state, data in snapshots:
        expected = {"name": "Tomori microSD Express M.2", "location": selected,
                    "identification": "layout", "models": card_models[state]}
        if data != {"adapters": [expected]}:
            raise RuntimeError(f"Wrong adapter, card model or unrelated-switch match at {state}: {data!r}")


def host_off_evidence(lines):
    """Require ordered observations from the guest before accepting a completed QMP unplug."""
    phases = [dict(item.split("=", 1) for item in line.split()[1:])
              for line in lines if line.startswith("SLOT phase=")]
    if [phase["phase"] for phase in phases] != ["namespace_gone", "removed"]:
        raise RuntimeError("missing ordered namespace disappearance and slot-off readback")
    gone, off = phases
    if (gone["bridge"] != off["bridge"] or gone["cap"] != off["cap"]
            or off["sysfs_power"] != "0" or not int(off["ctl"], 16) & 0x400):
        raise RuntimeError("guest has not confirmed power-off on the removal slot")
    return {"bridge": off["bridge"], "slot_control": off["ctl"], "sysfs_power": 0}


def run(args):
    with tempfile.TemporaryDirectory(prefix="a7-pcie-") as tmp:
        root = Path(tmp)
        nvme_help = subprocess.check_output([args.qemu, "-device", "nvme,help"], text=True)
        if "model=<str>" not in nvme_help:
            raise RuntimeError("QEMU must expose nvme,model= (verified with QEMU 11.1.3)")
        cards, drives = {}, []
        for label, model in (("A", "QEMU SD Express Alpha"), ("B", "QEMU SD Express Beta")):
            image = root / f"card-{label}.img"
            with image.open("xb") as f:
                f.truncate(32 * 1024 * 1024)
            subprocess.run(["mke2fs", "-q", "-t", "ext4", "-F", str(image)], check=True)
            drives += ["-blockdev", f"driver=file,node-name=file{label},filename={image}",
                       "-blockdev", f"driver=raw,node-name=data{label},file=file{label}"]
            cards[label] = {"driver": "nvme", "id": f"card{label}", "bus": "sdslot", "drive": f"data{label}",
                            "model": model, "serial": f"QEMU-SDX-FIXTURE-{label}"}
        first = cards["A"]
        source = ["-L", args.firmware_dir] if args.firmware_dir else []
        if args.bios:
            source += ["-bios", args.bios]
        unused_ports = []
        for port in (4, 5, 6, 7):
            unused_ports += ["-device", f"xio3130-downstream,id=p{port},bus=upstream,chassis={port + 10},"
                             f"slot={port + 10},port={port},hotplug=off"]
        qmp = root / "qmp.sock"
        cmd = [args.qemu, *source, "-machine", "q35,accel=tcg", "-cpu", "max", "-m", "384M", "-smp", "2",
               "-global", "ICH9-LPC.acpi-pci-hotplug-with-bridge-support=off", "-display", "none", "-nodefaults", "-nic", "none", "-no-reboot", "-monitor", "none", "-serial", "stdio",
               "-qmp", f"unix:{qmp},server=on,wait=off", "-kernel", str(args.cache / "vmlinuz"),
               "-initrd", str(args.cache / "initrd.gz"), "-append", "console=ttyS0,115200 rdinit=/init panic=-1 loglevel=4",
               "-device", "pcie-root-port,id=hostport,bus=pcie.0,addr=1,chassis=1,slot=2",
               "-device", "x3130-upstream,id=upstream,bus=hostport",
               "-device", "xio3130-downstream,id=sdslot,bus=upstream,chassis=2,slot=1,port=1,power_controller_present=on",
               *unused_ports,
               "-device", "pcie-root-port,id=controlport,bus=pcie.0,addr=2,chassis=3,slot=4",
               "-device", "x3130-upstream,id=control,bus=controlport",
               "-device", "xio3130-downstream,id=controlslot,bus=control,chassis=4,slot=5,port=1", *drives,
               "-device", ",".join([first["driver"], *(f"{k}={v}" for k,v in first.items() if k!="driver")]),
               "-trace", f"enable=pci_cfg_write,file={root / 'pci.trace'}"]
        version = subprocess.check_output([args.qemu, "--version"], text=True).splitlines()[0]
        logs = [version, *(args.cache / "sources.txt").read_text().splitlines()]
        if args.bios:
            bios = Path(args.bios)
            logs.append(f"{hashlib.sha256(bios.read_bytes()).hexdigest()}  {bios.name}")
        def emit(line):
            logs.append(line)
            print(line, flush=True)
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0) as p:
            try:
                monitor = Monitor(qmp, p)
                selector = selectors.DefaultSelector()
                selector.register(p.stdout, selectors.EVENT_READ)
                buf = b""
                passed = False
                removing = None
                flushed = None
                removal_start = 0
                deadline = time.monotonic() + 145
                while time.monotonic() < deadline:
                    if not selector.select(1):
                        continue
                    chunk = os.read(p.stdout.fileno(), 8192)
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        raw, buf = buf.split(b"\n", 1)
                        line = raw.decode(errors="replace").strip()
                        if not line:
                            continue
                        emit(line)
                        if line in ("HOST-FLUSHED card=A", "HOST-FLUSHED card=B"):
                            flushed = line[-1]
                        elif line in ("A7-REMOVE A", "A7-REMOVE B"):
                            if flushed != line[-1] or removing is not None:
                                raise RuntimeError("removal requested without a fresh flush for this card")
                            flushed = None
                            removal_start = len(logs)
                            removing = cards[line[-1]]["id"]
                            monitor.command("device_del", id=removing)
                            emit(f"QMP device_del {removing} accepted")
                        elif line in ("A7-INSERT A", "A7-INSERT B"):
                            if removing is None or removing == cards[line[-1]]["id"]:
                                raise RuntimeError("unexpected replacement without a pending card swap")
                            observed = host_off_evidence(logs[removal_start:])
                            # Require QEMU's completed unplug before creating a replacement on this slot.
                            for _ in range(50):
                                monitor.command("query-status")
                                if any(e["event"] == "DEVICE_DELETED" and e["data"].get("device") == removing
                                       for e in monitor.events):
                                    break
                                time.sleep(.1)
                            else:
                                raise RuntimeError("guest slot never acknowledged endpoint removal")
                            emit(f"QMP DEVICE_DELETED {removing}")
                            emit("HOST-REMOVAL-COMPLETE " + json.dumps({
                                "card": removing, **observed, "qmp_event": "DEVICE_DELETED",
                                "namespace_absent": True, "filesystem_flushed": True,
                            }, sort_keys=True))
                            removing = None
                            monitor.command("device_add", **cards[line[-1]])
                            emit(f"QMP device_add {cards[line[-1]]['id']} accepted")
                        elif line == "A7-PASS":
                            passed = True
                        elif line == "A7-FAIL":
                            raise RuntimeError("guest assertion failed")
                monitor.close()
                if not passed:
                    raise RuntimeError("guest did not complete the verified hotplug cycle")
            finally:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(4)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
                trace = root / "pci.trace"
                args.log.write_text("\n".join(logs) + "\n")
                if args.trace and trace.exists():
                    shutil.copyfile(trace, args.trace)
        # Use the guest-discovered PCIe capability offset. It can differ on silicon.
        removed = next(line for line in logs if line.startswith("SLOT phase=removed "))
        fields = dict(field.split("=") for field in removed.split()[1:])
        address = fields["bridge"].split(":", 1)[1]
        register = int(fields["cap"], 16) + 0x18
        key = f"pci_cfg_write xio3130-downstream {address} @{register:#x} <- "
        writes = [line for line in trace.read_text().splitlines() if line.startswith(key)]
        power = [bool(int(line[len(key):], 16) & 0x400) for line in writes]
        expected = iter(power)
        if not all(any(value == state for value in expected) for state in (False, True, False, True, False)):
            raise RuntimeError("missing two downstream Slot Control off/on cycles")
        if sum("pciehp: Slot(1): Button press: will power off" in line for line in logs) != 2:
            raise RuntimeError("Linux pciehp did not report the downstream attention button")
        verify_adapter_listings(logs)
        for line in writes:
            emit(line)
        emit("HOST-PASS Alpha/Beta/Alpha, two downstream Slot Control power-off/on cycles")
        emit("RUST-PASS production rejects TI; fixed test profile reports one stable adapter, 5 card states, negative control excluded")
        args.log.write_text("\n".join(logs) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path, help="prepared kernel/initramfs directory")
    parser.add_argument("--qemu", default="qemu-system-x86_64")
    parser.add_argument("--firmware-dir")
    parser.add_argument("--bios")
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--trace", type=Path)
    run(parser.parse_args())
