#!/usr/bin/env python3
"""Exercise a Linux PCIe hotplug driver with a disposable ext4 NVMe backend."""
import argparse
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


def run(args):
    with tempfile.TemporaryDirectory(prefix="a7-pcie-") as tmp:
        root = Path(tmp)
        card = root / "card.img"
        with card.open("xb") as f:
            f.truncate(32 * 1024 * 1024)
        subprocess.run(["mke2fs", "-q", "-t", "ext4", "-F", str(card)], check=True)
        nvme = {"driver": "nvme", "id": "card", "bus": "sdslot", "drive": "carddata", "serial": "QEMU-SDX-FIXTURE1"}
        source = ["-L", args.firmware_dir] if args.firmware_dir else []
        if args.bios:
            source += ["-bios", args.bios]
        qmp = root / "qmp.sock"
        cmd = [args.qemu, *source, "-machine", "q35,accel=tcg", "-cpu", "max", "-m", "384M", "-smp", "2",
               "-global", "ICH9-LPC.acpi-pci-hotplug-with-bridge-support=off", "-display", "none", "-nodefaults", "-nic", "none", "-no-reboot", "-monitor", "none", "-serial", "stdio",
               "-qmp", f"unix:{qmp},server=on,wait=off", "-kernel", str(args.cache / "vmlinuz"),
               "-initrd", str(args.cache / "initrd.gz"), "-append", "console=ttyS0,115200 rdinit=/init panic=-1 loglevel=4",
               "-device", "pcie-root-port,id=hostport,bus=pcie.0,addr=1,chassis=1,slot=2",
               "-device", "x3130-upstream,id=upstream,bus=hostport",
               "-device", "xio3130-downstream,id=sdslot,bus=upstream,chassis=2,slot=3,power_controller_present=on",
               "-blockdev", f"driver=file,node-name=cardfile,filename={card}",
               "-blockdev", "driver=raw,node-name=carddata,file=cardfile",
               "-device", ",".join([nvme["driver"], *(f"{k}={v}" for k,v in nvme.items() if k!="driver")]),
               "-trace", f"enable=pci_cfg_write,file={root / 'pci.trace'}"]
        version = subprocess.check_output([args.qemu, "--version"], text=True).splitlines()[0]
        logs = [version, *(args.cache / "sources.txt").read_text().splitlines()]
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
                        if line == "A7-REMOVE":
                            monitor.command("device_del", id="card")
                            emit("QMP device_del request accepted")
                        elif line == "A7-INSERT":
                            # Require QEMU's completed unplug before creating a replacement on this slot.
                            for _ in range(50):
                                monitor.command("query-status")
                                if any(e["event"]=="DEVICE_DELETED" and e["data"].get("device")=="card" for e in monitor.events):
                                    break
                                time.sleep(.1)
                            else:
                                raise RuntimeError("guest slot never acknowledged endpoint removal")
                            emit("QMP DEVICE_DELETED card")
                            monitor.command("device_add", **nvme)
                            emit("QMP device_add accepted")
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
        if not all(any(value == state for value in expected) for state in (False, True, False)):
            raise RuntimeError("missing downstream Slot Control on/off/on configuration writes")
        if not any("pciehp: Slot(3): Button press: will power off" in line for line in logs):
            raise RuntimeError("Linux pciehp did not report the downstream attention button")
        for line in writes:
            emit(line)
        emit("HOST-PASS downstream Slot Control power-on/off/on writes confirmed")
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
