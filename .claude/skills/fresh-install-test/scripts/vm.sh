#!/usr/bin/env bash
# Host-side VM lifecycle for the fresh-install-test skill.
# Everything lives in $WORK (default ~/.cache/hyprset-vmtest): disks,
# sockets, serial logs, built packages, extracted kernels. The repo is
# exposed to guests over HTTP as http://10.0.2.2:8642/repo/.
#
#   vm.sh setup                 workdir, ssh key, repo symlink
#   vm.sh build                 makepkg hyprset + hyprset-desktop into pkgs/
#   vm.sh serve | stop-serve    HTTP server for guests (background)
#   vm.sh seed                  cloud-init NoCloud seed.iso (arch installs)
#   vm.sh boot-iso  arch|artix  boot the live ISO (fresh disk)
#   vm.sh boot-disk arch|artix  boot the installed system
#   vm.sh mon  NAME 'command'   send one QEMU monitor (HMP) command
#   vm.sh type NAME 'text'      type text into the guest console (sendkey)
#   vm.sh key  NAME name        press one raw key (e.g. ret, esc, f2)
#   vm.sh shot NAME [out.png]   screenshot the guest display
#   vm.sh ssh  NAME 'cmd'       run a command in the guest over ssh
#   vm.sh wait-ssh NAME [secs]  block until sshd answers (default 300)
#   vm.sh serial-log NAME       path of the serial log (tail -f it)
#   vm.sh stop NAME | status    power off / list running VMs

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../../.." && pwd)"
WORK="${HYPRSET_VMTEST_DIR:-$HOME/.cache/hyprset-vmtest}"
HTTP_PORT=8642
MEM=4096 SMP=4 DISK_GB=25

iso_for() {
    case "$1" in
        arch)  ls "$REPO"/archlinux-*-x86_64.iso 2>/dev/null | tail -1 ;;
        artix) ls "$REPO"/artix-*-x86_64.iso 2>/dev/null | tail -1 ;;
    esac
}
ssh_port() { [ "$1" = arch ] && echo 2222 || echo 2223; }

qemu_common() {  # $1 = name
    local n="$1"
    echo "-enable-kvm -machine q35 -cpu host -m $MEM -smp $SMP
          -drive file=$WORK/$n.qcow2,if=virtio,format=qcow2
          -netdev user,id=n0,hostfwd=tcp:127.0.0.1:$(ssh_port "$n")-:22
          -device virtio-net-pci,netdev=n0
          -chardev socket,id=ser0,path=$WORK/$n-serial.sock,server=on,wait=off,logfile=$WORK/$n-serial.log
          -serial chardev:ser0
          -monitor unix:$WORK/$n-mon.sock,server,nowait
          -display ${HYPRSET_VM_DISPLAY:-none} -vga std
          -pidfile $WORK/$n.pid -daemonize"
}

cmd_setup() {
    mkdir -p "$WORK/pkgs"
    ln -sfn "$REPO" "$WORK/repo"
    # Short aliases so console-typed commands stay short:
    #   dhcpcd; curl -s 10.0.2.2:8642/a | sh      (artix install)
    #   curl -s 10.0.2.2:8642/t | sh              (test suite)
    ln -sfn "$HERE/guest-install-artix.sh" "$WORK/a"
    ln -sfn "$HERE/guest-test-hyprset.sh" "$WORK/t"
    [ -f "$WORK/vmtest-key" ] || ssh-keygen -t ed25519 -N "" \
        -f "$WORK/vmtest-key" -C hyprset-vmtest -q
    cp "$WORK/vmtest-key.pub" "$WORK/authorized_keys"
    echo "workdir ready: $WORK"
}

cmd_build() {
    rm -f "$WORK"/pkgs/*.pkg.tar.*
    # The split PKGBUILD builds both hyprset and hyprset-desktop;
    # build.sh honors PKGDEST and packs the working tree itself.
    PKGDEST="$WORK/pkgs" "$REPO/build.sh"
}

cmd_serve() {
    [ -f "$WORK/http.pid" ] && kill "$(cat "$WORK/http.pid")" 2>/dev/null || true
    (cd "$WORK" && python3 -m http.server $HTTP_PORT --bind 0.0.0.0 \
        >/dev/null 2>&1 & echo $! > "$WORK/http.pid")
    sleep 0.5
    curl -sf "http://127.0.0.1:$HTTP_PORT/" >/dev/null \
        && echo "serving $WORK on :$HTTP_PORT (guest: http://10.0.2.2:$HTTP_PORT/)"
}

cmd_stop_serve() {
    [ -f "$WORK/http.pid" ] && kill "$(cat "$WORK/http.pid")" 2>/dev/null || true
    rm -f "$WORK/http.pid"
}

cmd_seed() {
    cat > "$WORK/meta-data" <<EOF
instance-id: hyprset-vmtest
local-hostname: hyprtest
EOF
    cat > "$WORK/user-data" <<EOF
#cloud-config
runcmd:
  - [sh, -c, "curl -s http://10.0.2.2:$HTTP_PORT/repo/.claude/skills/fresh-install-test/scripts/guest-install-arch.sh | bash > /dev/ttyS0 2>&1"]
EOF
    (cd "$WORK" && xorriso -as mkisofs -output seed.iso -volid cidata \
        -joliet -rock user-data meta-data >/dev/null 2>&1)
    echo "seed.iso written"
}

cmd_boot_iso() {
    local n="$1" iso; iso="$(iso_for "$n")"
    [ -f "$iso" ] || { echo "no $n ISO in $REPO" >&2; exit 1; }
    rm -f "$WORK/$n.qcow2" "$WORK/$n-serial.log"
    qemu-img create -f qcow2 "$WORK/$n.qcow2" ${DISK_GB}G >/dev/null

    if [ "$n" = arch ]; then
        # Direct kernel boot so we control the cmdline: serial console on,
        # archiso params parsed from the ISO's own loader entry.
        bsdtar -xOf "$iso" arch/boot/x86_64/vmlinuz-linux \
            > "$WORK/arch-vmlinuz"
        bsdtar -xOf "$iso" arch/boot/x86_64/initramfs-linux.img \
            > "$WORK/arch-initrd"
        local opts
        opts="$(bsdtar -xOf "$iso" loader/entries/01-archiso-linux.conf |
                awk '/^options/ {sub(/^options[ \t]+/, ""); print}')"
        # shellcheck disable=SC2046
        qemu-system-x86_64 $(qemu_common arch) \
            -cdrom "$iso" \
            -drive file="$WORK/seed.iso",media=cdrom,read-only=on \
            -kernel "$WORK/arch-vmlinuz" -initrd "$WORK/arch-initrd" \
            -append "$opts console=ttyS0,115200"
        echo "arch ISO booting; install progress: tail -f $WORK/arch-serial.log"
    else
        # Artix has no serial getty or cloud-init: boot its own GRUB and
        # drive the VGA console with `vm.sh type/key/shot`.
        # shellcheck disable=SC2046
        qemu-system-x86_64 $(qemu_common artix) -cdrom "$iso" -boot d
        echo "artix ISO booting; watch with: vm.sh shot artix"
    fi
}

cmd_boot_disk() {
    local n="$1"
    [ -f "$WORK/$n.qcow2" ] || { echo "no disk for $n" >&2; exit 1; }
    # shellcheck disable=SC2046
    qemu-system-x86_64 $(qemu_common "$n") -boot c
    echo "$n booting from disk; ssh port $(ssh_port "$n")"
}

_mon() {  # $1 name, $2 command — HMP over the unix monitor socket
    python3 - "$WORK/$1-mon.sock" "$2" <<'EOF'
import socket, sys, time
s = socket.socket(socket.AF_UNIX); s.connect(sys.argv[1])
s.settimeout(2); time.sleep(0.1)
try: s.recv(4096)
except TimeoutError: pass
s.sendall((sys.argv[2] + "\n").encode())
time.sleep(0.3)
try: print(s.recv(65536).decode(errors="replace"))
except TimeoutError: pass
EOF
}

cmd_shot() {
    local n="$1" out="${2:-$WORK/$1-screen.png}"
    _mon "$n" "screendump $WORK/$n-screen.ppm" >/dev/null
    sleep 0.4
    python3 "$HERE/ppm2png.py" "$WORK/$n-screen.ppm" "$out"
    echo "$out"
}

cmd_ssh() {
    local n="$1"; shift
    ssh -p "$(ssh_port "$n")" -i "$WORK/vmtest-key" \
        -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
        -o ConnectTimeout=10 -o LogLevel=ERROR root@127.0.0.1 "$@"
}

cmd_wait_ssh() {
    local n="$1" limit="${2:-300}" t=0
    while ! cmd_ssh "$n" true 2>/dev/null; do
        sleep 5; t=$((t + 5))
        [ "$t" -ge "$limit" ] && { echo "ssh timeout for $n" >&2; return 1; }
    done
    echo "$n ssh is up"
}

cmd_stop() {
    local n="$1"
    _mon "$n" system_powerdown >/dev/null 2>&1 || true
    sleep 3
    if [ -f "$WORK/$n.pid" ] && kill -0 "$(cat "$WORK/$n.pid")" 2>/dev/null; then
        _mon "$n" quit >/dev/null 2>&1 || true
        sleep 1
        kill "$(cat "$WORK/$n.pid")" 2>/dev/null || true
    fi
    rm -f "$WORK/$n.pid"
    echo "$n stopped"
}

case "${1:-}" in
    setup)      cmd_setup ;;
    build)      cmd_build ;;
    serve)      cmd_serve ;;
    stop-serve) cmd_stop_serve ;;
    seed)       cmd_seed ;;
    boot-iso)   cmd_boot_iso "$2" ;;
    boot-disk)  cmd_boot_disk "$2" ;;
    mon)        _mon "$2" "$3" ;;
    type)       python3 "$HERE/sendkeys.py" "$WORK/$2-mon.sock" "$3" ;;
    key)        _mon "$2" "sendkey $3" >/dev/null ;;
    shot)       cmd_shot "$2" "${3:-}" ;;
    ssh)        n="$2"; shift 2; cmd_ssh "$n" "$@" ;;
    wait-ssh)   cmd_wait_ssh "$2" "${3:-300}" ;;
    serial-log) echo "$WORK/$2-serial.log" ;;
    stop)       cmd_stop "$2" ;;
    status)     pgrep -af "qemu-system-x86_64.*hyprset-vmtest" || echo "no VMs" ;;
    *)          sed -n '2,25p' "$0"; exit 1 ;;
esac
