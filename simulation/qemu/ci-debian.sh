#!/bin/sh
# Runs inside the disposable Debian container specified in qemu.yml.
set -eu
snapshot=20261202T000000Z
export APT_CONFIG=/tmp/qemu-snapshot.conf
cat > "$APT_CONFIG" <<'EOF'
Dir::Etc::sourcelist "/tmp/qemu-snapshot.sources";
Dir::Etc::sourceparts "-";
Acquire::https::CaInfo "/etc/ssl/certs/ci-host-bundle.crt";
Acquire::Retries "3";
EOF
cat > /tmp/qemu-snapshot.sources <<EOF
Types: deb
URIs: https://snapshot.debian.org/archive/debian/$snapshot/
Suites: trixie trixie-backports
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp
Check-Valid-Until: no

Types: deb
URIs: https://snapshot.debian.org/archive/debian-security/$snapshot/
Suites: trixie-security
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp
Check-Valid-Until: no
EOF
apt-get update
export DEBIAN_FRONTEND=noninteractive
apt-get install -y --no-install-recommends -t trixie-backports \
    'qemu-system-x86=1:11.1.3+ds-2~bpo13+1' 'seabios=1.17.0-1~bpo13+1' python3 e2fsprogs cpio gzip
sh simulation/qemu/prepare.sh /cache
python3 -m unittest discover -s simulation/qemu -p test_replay.py
python3 simulation/qemu/replay.py /cache --bios /usr/share/seabios/bios-256k.bin \
    --log /cache/hotplug.txt --trace /cache/pci.trace
