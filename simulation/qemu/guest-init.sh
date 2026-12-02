#!/bin/busybox sh
set -eu
export PATH=/bin
/bin/busybox --install -s /bin
mount -t devtmpfs devtmpfs /dev
exec </dev/console >/dev/console 2>&1
mount -t proc proc /proc
mount -t sysfs sysfs /sys
trap 'echo A7-FAIL; poweroff -f' EXIT
wait_disk() {
    for i in $(seq 1 150); do
        for disk in /sys/block/nvme*n*; do
            if [ -e "$disk/size" ] && [ -b "/dev/${disk##*/}" ]; then return 0; fi
        done
        sleep 0.1
    done
    return 1
}
inventory() {
    lspci -Dnn -i /pci.ids
    for n in /sys/class/nvme/nvme*; do
        [ -e "$n/model" ] || continue
        echo "NVME ${n##*/} model=$(cat "$n/model") serial=$(cat "$n/serial") transport=$(cat "$n/transport")"
    done
}
name_probe() {
    # Change exactly one userspace lookup in a private copy in the guest's RAM.
    awk '/^[[:xdigit:]]{4}  / {ti=($1=="104c")}
        ti && /^\t8233  / {$0="\t8233  Tomori microSD Express M.2 (display fixture)"}
        {print}' /pci.ids > /example.ids
    stock=$(lspci -Dnn -i /pci.ids -s "${bridge##*/}")
    demo=$(lspci -Dnn -i /example.ids -s "${bridge##*/}")
    printf 'NAME stock=%s\nNAME private=%s\n' "$stock" "$demo"
    case "$stock" in *"XIO3130"*"104c:8233"*) ;; *) return 1;; esac
    case "$demo" in *"Tomori microSD Express M.2 (display fixture)"*"104c:8233"*) ;; *) return 1;; esac
    [ "$(cat "$bridge/vendor")" = 0x104c ] && [ "$(cat "$bridge/device")" = 0x8233 ]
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
inventory
name_probe
slot_control before
block="/dev/${disk##*/}"
mount -t ext4 "$block" /mnt
printf 'Tomori A7 QEMU removable media check\n' >/mnt/persist
expect=$(sha256sum /mnt/persist | cut -d' ' -f1)
sync
umount /mnt
blockdev --flushbufs "$block"
echo "UNMOUNTED digest=$expect"
echo 'A7-REMOVE'
for i in $(seq 1 220); do [ -e "$disk/size" ] || break; sleep 0.1; done
[ ! -e "$disk/size" ]
slot_control namespace_gone
for i in $(seq 1 100); do [ "$(cat "$slot/power")" = 0 ] && break; sleep 0.1; done
slot_control removed
[ "$((ctl & 1024))" -eq 1024 ]
echo 'A7-INSERT'
wait_disk
block="/dev/${disk##*/}"
slot_control reinserted
[ "$((ctl & 1024))" -eq 0 ]
inventory
mount -t ext4 -o ro "$block" /mnt
actual=$(sha256sum /mnt/persist | cut -d' ' -f1)
[ "$actual" = "$expect" ]
echo "PERSISTENT digest=$actual"
umount /mnt
dmesg | grep -E 'pciehp|Attention button|Slot\(|nvme nvme' | tail -35
trap - EXIT
echo A7-PASS
poweroff -f
