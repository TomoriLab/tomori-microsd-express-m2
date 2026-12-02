#!/bin/sh
# Build an offline initramfs with a Debian kernel and BusyBox from a signed APT index.
set -eu
cache=${1:?usage: prepare.sh CACHE}
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
mkdir -p "$cache/packages" "$cache/stage" "$cache/initramfs"
cache=$(cd "$cache" && pwd)
cd "$cache/packages"
kernel=${KERNEL_PACKAGE:-linux-image-6.12.118+deb13-cloud-amd64=6.12.118-1}
busybox=${BUSYBOX_PACKAGE:-busybox-static=1:1.37.0-6+b9}
# Runtime for Debian trixie's dynamically linked pciutils, copied into this guest only.
set -- "$kernel" "$busybox" pci.ids pciutils libpci3 libkmod2 libc6 zlib1g libudev1 libssl3t64 libcap2 libzstd1
apt-get download "$@"
: > "$cache/sources.txt"
for spec in "$@"; do
    path=$(apt-cache show "$spec" | awk '/^Filename: / { print $2; exit }')
    sha=$(apt-cache show "$spec" | awk '/^SHA256: / { print $2; exit }')
    # APT escapes the epoch in downloaded filenames.
    name=${spec%%=*}
    item=$(find . -name "${name}_*.deb" -type f | while read -r f; do
        if printf '%s  %s\n' "$sha" "$f" | sha256sum -c --status; then printf '%s\n' "$f"; break; fi
    done)
    test -n "$item"
    printf '%s  %s\n' "$sha" "$path" >> "$cache/sources.txt"
    dpkg-deb -x "$item" "$cache/stage"
done
rel=${kernel%%=*}; rel=${rel#linux-image-}
for cfg in HOTPLUG_PCI_PCIE NVME_CORE BLK_DEV_NVME EXT4_FS; do
    grep -qx "CONFIG_$cfg=y" "$cache/stage/boot/config-$rel"
done
cp "$cache/stage/boot/vmlinuz-$rel" "$cache/vmlinuz"
root="$cache/initramfs"
mkdir -p "$root/bin" "$root/proc" "$root/sys" "$root/dev" "$root/mnt" "$root/lib/x86_64-linux-gnu" "$root/lib64"
cp "$cache/stage/usr/bin/busybox" "$root/bin/busybox"
cp "$cache/stage/usr/bin/lspci" "$root/bin/lspci"
libs="$cache/stage/usr/lib/x86_64-linux-gnu"
for lib in libpci.so.3 libkmod.so.2 libc.so.6 libz.so.1 libudev.so.1 libcrypto.so.3 libcap.so.2 libzstd.so.1; do
    cp -L "$libs/$lib" "$root/lib/x86_64-linux-gnu/$lib"
done
cp -L "$libs/ld-linux-x86-64.so.2" "$root/lib64/"
cp "$here/guest-init.sh" "$root/init"
cp "$(find "$cache/stage/usr/share" -name pci.ids -type f | head -1)" "$root/pci.ids"
chmod 755 "$root/init" "$root/bin/busybox"
(cd "$root" && find . -print0 | LC_ALL=C sort -z | cpio --null --owner=0:0 -o -H newc --quiet | gzip -n > "$cache/initrd.gz")
cat "$cache/sources.txt"
