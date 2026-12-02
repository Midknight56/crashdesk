#!/bin/bash
# Boots the QNX 8.0 quick start image in QEMU with this entry's devices. No root needed.
# Usage: scripts/run-qemu.sh <quick start output folder> [extra qemu args]
# The folder holds ifs.bin and disk-qemu (the RAW disk). The disk is opened in snapshot mode: nothing is written to it.
# Then: ssh -p 2222 qnxuser@127.0.0.1 (password qnxuser, the image's own default).
set -e
IMG=${1:?usage: $0 <quick start output folder> [extra qemu args]}; shift
ENTRY_QEMU_ARGS=()   # this entry's devices go here
exec ${QEMU:-qemu-system-x86_64} -smp 2 -m 2G -enable-kvm -cpu host -snapshot \
  -drive file="$IMG/disk-qemu",if=ide,format=raw \
  -netdev user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22,hostfwd=tcp:127.0.0.1:8080-:8080 -device virtio-net-pci,netdev=net0 \
  -kernel "$IMG/ifs.bin" -serial mon:stdio -vga none -device virtio-vga -display none \
  -object rng-random,filename=/dev/urandom,id=rng0 -device virtio-rng-pci,rng=rng0 \
  "${ENTRY_QEMU_ARGS[@]}" "$@"
