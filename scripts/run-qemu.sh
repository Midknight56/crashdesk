#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Headless judge guest. The image folder contains ifs.bin and the raw disk.
set -euo pipefail
img=${1:?usage: run-qemu.sh IMAGE_FOLDER [extra QEMU arguments]}
shift
[[ -r "$img/ifs.bin" && -r "$img/disk-qemu" ]] || { echo 'Missing kernel or raw disk' >&2; exit 2; }
exec "${QEMU:-qemu-system-x86_64}" -smp 2 -m 2G -enable-kvm -cpu host -snapshot \
    -drive "file=$img/disk-qemu,if=ide,format=raw" \
    -netdev user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22 -device virtio-net-pci,netdev=net0 \
    -kernel "$img/ifs.bin" -serial mon:stdio -vga none -display none \
    -object rng-random,filename=/dev/urandom,id=rng0 -device virtio-rng-pci,rng=rng0 "$@"
