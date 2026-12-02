#!/bin/busybox sh
set -eu
export PATH=/bin HOME=/tmp
/bin/busybox --install -s /bin
mount -t devtmpfs devtmpfs /dev
exec </dev/console >/dev/console 2>&1
mount -t proc proc /proc
mount -t sysfs sysfs /sys
trap 'echo A7-FAIL; poweroff -f' EXIT
mkdir -p "$HOME"
wait_disk() {
    for i in $(seq 1 150); do
        for disk in /sys/block/nvme*n*; do
            if [ -e "$disk/size" ] && [ -b "/dev/${disk##*/}" ]; then return 0; fi
        done
        sleep 0.1
    done
    return 1
}
identify() {
    for n in /sys/class/nvme/nvme*; do [ -f "$n/model" ] && break; done
    nvme id-ctrl "/dev/${n##*/}" -b > /tmp/nvme-identify.bin
    [ "$(wc -c </tmp/nvme-identify.bin)" -eq 4096 ]
    mn=$(dd if=/tmp/nvme-identify.bin bs=1 skip=24 count=40 2>/dev/null | sed 's/ *$//')
    sn=$(dd if=/tmp/nvme-identify.bin bs=1 skip=4 count=20 2>/dev/null | sed 's/ *$//')
    [ "$mn" = "$2" ]
    [ "$sn" = "QEMU-SDX-FIXTURE-$1" ]
    [ "$mn" = "$(sed 's/ *$//' "$n/model")" ]
    [ "$(cat "$n/transport")" = pcie ]
    echo "IDENTIFY slot=$1 mn='$mn' serial='$sn' transport=pcie bytes=4096"
    listing "$1"
}
listing() {
    # Preserve the program exit status before flattening JSON for the serial log.
    /bin/tomorisdctl-qemu list --json > /tmp/list.json
    printf 'RUST-FIXTURE state=%s ' "$1"
    tr -d '\n' </tmp/list.json
    printf '\n'
}
cfg() { od -A n -j "$1" -N "$2" -t "u$2" "$bridge/config" | xargs; }
slot_control() {
    ctl=$(cfg "$((cap + 24))" 2)
    printf 'SLOT phase=%s bridge=%s cap=0x%x ctl=0x%04x power_off_bit=%d sysfs_power=%s\n' "$1" "${bridge##*/}" "$cap" "$ctl" "$(((ctl >> 10) & 1))" "$(cat "$slot/power")"
}
echo "KERNEL $(uname -r)"
wait_disk
bridge=$(dirname "$(readlink -f /sys/class/nvme/nvme0/device)")
cap=$(cfg 52 1); found=0
for i in $(seq 1 48); do
    if [ "$(cfg "$cap" 1)" = 16 ]; then found=1; break; fi
    cap=$(cfg "$((cap + 1))" 1)
    [ "$cap" != 0 ] || break
done
[ "$found" = 1 ]
for slot in /sys/bus/pci/slots/*; do
    [ "$(cat "$slot/address")" = "$(basename "$(readlink -f /sys/class/nvme/nvme0/device)" | cut -d . -f1)" ] && break
done
[ -e "$slot/power" ] && [ "$(cat "$slot/address")" = "$(basename "$(readlink -f /sys/class/nvme/nvme0/device)" | cut -d . -f1)" ]
echo "DOWNSTREAM PCIe slot=$(basename "$slot") address=$(cat "$slot/address")"
echo "SLOTCAP value=$(cfg "$((cap + 20))" 4)"
lspci -Dnn -i /pci.ids
upstream=$(dirname "$bridge")
echo "UPSTREAM selected=$upstream stock=$(lspci -Dnn -s "${upstream##*/}" -i /pci.ids)"
control=$(readlink -f /sys/bus/pci/devices/0000:00:02.0)
for child in "$control"/????:??:??.?; do
    [ "$(cat "$child/vendor")" = 0x104c ] && [ "$(cat "$child/device")" = 0x8232 ]
    echo "CONTROL upstream=$child"
done
/bin/tomorisdctl --json > /tmp/production.json
printf 'RUST-PRODUCTION '
tr -d '\n' </tmp/production.json
printf '\n'
for port in "$upstream" "$bridge"; do
    # Both QEMU XIO3130 port models place the PCIe capability at offset 0x90.
    printf 'QEMU-PORT path=%s linkcap=0x%08x slotcap=0x%08x\n' "$port" \
        "$(od -A n -j 156 -N 4 -t u4 "$port/config")" "$(od -A n -j 164 -N 4 -t u4 "$port/config")"
done
identify A 'QEMU SD Express Alpha'
slot_control before
block="/dev/${disk##*/}"
mount -t ext4 "$block" /mnt
printf 'Tomori A7 QEMU removable media check\n' >/mnt/persist
expect=$(sha256sum /mnt/persist | cut -d' ' -f1)
echo "WRITTEN card=A digest=$expect"
swap_card() {
    sync
    umount /mnt
    blockdev --flushbufs "$block"
    echo "HOST-FLUSHED card=$1"
    echo "A7-REMOVE $1"
    for i in $(seq 1 220); do [ -e "$disk/size" ] || break; sleep 0.1; done
    [ ! -e "$disk/size" ]
    slot_control namespace_gone
    for i in $(seq 1 100); do
        [ "$(cat "$slot/power")" = 0 ] && [ "$(($(cfg "$((cap + 24))" 2) & 1024))" -ne 0 ] && break
        sleep 0.1
    done
    slot_control removed
    [ "$((ctl & 1024))" -eq 1024 ] && [ "$(cat "$slot/power")" = 0 ] || return 1
    listing empty
    echo "A7-INSERT $2"
    wait_disk
    block="/dev/${disk##*/}"
    slot_control reinserted
    [ "$((ctl & 1024))" -eq 0 ] && [ "$(cat "$slot/power")" = 1 ]
}
swap_card A B
identify B 'QEMU SD Express Beta'
mount -t ext4 "$block" /mnt
[ ! -e /mnt/persist ]
echo 'separate B medium' > /mnt/beta
swap_card B A
identify A 'QEMU SD Express Alpha'
mount -t ext4 -o ro "$block" /mnt
actual=$(sha256sum /mnt/persist | cut -d' ' -f1)
[ "$actual" = "$expect" ]
[ ! -e /mnt/beta ]
echo "PERSISTENT digest=$actual"
umount /mnt
dmesg | grep -E 'pciehp|Attention button|Slot\(|nvme nvme' | tail -35
trap - EXIT
echo A7-PASS
poweroff -f
