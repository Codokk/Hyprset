---
name: fresh-install-test
description: Test hyprset/hyprset-desktop against a fresh Arch or Artix (OpenRC) install in QEMU. Use when asked to test the meta-package, first-run seeding, the "3-step install" story, systemd-agnostic behavior, or anything needing a clean VM of either distro.
---

# Fresh-install testing in QEMU

Boots the repo's ISOs (`archlinux-*.iso`, `artix-*openrc*.iso` at the
repo root), performs an unattended base install, installs the packages
built from this working tree, and runs an init-agnostic assertion suite.
Artix exists here precisely because it has **no systemd** — expect and
surface degradation, don't paper over it.

All host tooling verified present: qemu 11 + KVM (`/dev/kvm` is 0666),
`bsdtar`, `unsquashfs`, `xorriso`, `pexpect`. Everything runs through
`scripts/vm.sh`; artifacts live in `~/.cache/hyprset-vmtest` (override:
`HYPRSET_VMTEST_DIR`). Guests reach the host at `http://10.0.2.2:8642/`
(`repo/` → this repo, `pkgs/` → built packages, `a` → artix installer,
`t` → test suite, `authorized_keys`).

## Verified ISO facts (do not rediscover)

| | Arch 2026.07.01 | Artix base-openrc 20260402 |
|---|---|---|
| kernel/initrd in ISO | `arch/boot/x86_64/{vmlinuz-linux,initramfs-linux.img}` | `boot/{vmlinuz-x86_64,initramfs-x86_64.img}` |
| required cmdline | `archisobasedir=arch archisosearchuuid=<from 01-archiso-linux.conf>` (vm.sh parses it) | `label=ARTIX_202604` (dracut LiveOS layout) |
| cloud-init in live env | **yes** (NoCloud seed works) | no |
| serial getty in live env | yes via `console=ttyS0` + systemd getty-generator; login `root`, empty password | **no** (OpenRC; no inittab entry) |
| live console login | tty1 autologin | root / `artix` |
| drive mode | serial expect (`serial_expect.py`) | VGA console: `vm.sh type` + `vm.sh shot` |

## Arch flow (fully unattended, ~10–20 min)

```bash
S=.claude/skills/fresh-install-test/scripts
$S/vm.sh setup && $S/vm.sh build && $S/vm.sh serve && $S/vm.sh seed
$S/vm.sh boot-iso arch     # direct kernel boot, console=ttyS0
```

cloud-init picks up the seed and runs `guest-install-arch.sh`
(pacstrap → grub → sshd + vmtest key → `INSTALL-DONE` → poweroff).
Watch: `tail -f $(  $S/vm.sh serial-log arch )` — poll for
`INSTALL-DONE`, then wait for the qemu process to exit (`vm.sh status`).
pacstrap downloads ~300 MB; a Monitor/background poll beats a tight loop.

```bash
$S/vm.sh boot-disk arch && $S/vm.sh wait-ssh arch
$S/vm.sh ssh arch 'TIER=core bash -s' < $S/guest-test-hyprset.sh
```

If cloud-init ever fails to fire, fall back to serial:
`python3 $S/serial_expect.py ~/.cache/hyprset-vmtest/arch-serial.sock 300 'login:' root`
then expect `# ` and send the curl|bash line from the seed's user-data.

## Artix flow (console-driven, needs screenshot checks)

```bash
$S/vm.sh setup && $S/vm.sh build && $S/vm.sh serve
$S/vm.sh boot-iso artix
```

No serial, no cloud-init — drive the VGA console and **read screenshots**
(you can read PNGs; take one after every step):

1. `$S/vm.sh shot artix` until the GRUB menu shows → `$S/vm.sh key artix ret`
2. shot until `login:` → `$S/vm.sh type artix root` → shot →
   `$S/vm.sh type artix artix` (password)
3. `$S/vm.sh type artix 'dhcpcd'` (live net), then
   `$S/vm.sh type artix 'curl -s 10.0.2.2:8642/a | sh'`
4. The installer echoes `INSTALL-DONE` on the **serial log** too (the
   installed system's inittab gets a ttyS0 getty; during install watch
   via screenshots). VM powers off itself; then:

```bash
$S/vm.sh boot-disk artix && $S/vm.sh wait-ssh artix
$S/vm.sh ssh artix 'TIER=core bash -s' < $S/guest-test-hyprset.sh
```

## Tiers

- `TIER=core` (default): hyprset + hard deps (gtk4/libadwaita/hyprland…).
  Exercises packaging, `/usr/share/hyprset` data, first-run seeding, CLI,
  imports. Use this unless asked otherwise.
- `TIER=desktop`: full `hyprset-desktop` meta-package (multi-GB download
  — firefox, sddm, pipewire…). On Arch, follow up with the boot-to-SDDM
  check: `$S/vm.sh stop arch && $S/vm.sh boot-disk arch`, wait ~60 s,
  `$S/vm.sh shot arch` — the screenshot must show the SDDM greeter.
  On Artix this tier is **expected to degrade**: some deps
  (power-profiles-daemon, hyprpolkitagent…) may not exist in Artix repos
  and the .install's systemctl preset is a no-op. The suite reports
  these as WARN/FAIL — report them as findings, they are the point.

## Reading results

`guest-test-hyprset.sh` prints `PASS:`/`FAIL:`/`WARN:` lines and a
summary; exit code 0 iff no FAIL. Report failures with their exact
label. WARNs on Artix mean "known systemd-coupling gap" — list them in
the summary so they can become work items.

## Watching / manual access (for the user, not just you)

- Screenshots land in `~/.cache/hyprset-vmtest/<name>-screen.png` by
  default; `vm.sh shot NAME /path/out.png` puts them anywhere.
- `HYPRSET_VM_DISPLAY=gtk vm.sh boot-disk arch` opens a real QEMU window
  instead of headless (any backend from `-display help`: gtk, sdl…).
- Shell access: `vm.sh ssh NAME` (key auth), or manually
  `ssh -p 2222 root@127.0.0.1 -i ~/.cache/hyprset-vmtest/vmtest-key`
  (2223 for artix). Console/serial logins: root / `hyprtest`,
  tester / `hyprtest`.
- Serial console interactively:
  `socat -,raw,echo=0 UNIX-CONNECT:$WORK/<name>-serial.sock`.

## Gotchas

- Always `vm.sh stop NAME` before re-running `boot-*` (stale pidfile ⇒
  "Failed to get write lock" on the qcow2).
- `boot-iso` **recreates the disk** — never run it after an install you
  want to keep; `boot-disk` is the safe one.
- The first `vm.sh shot` after boot can be black for ~5 s while the
  kernel takes over the console; retry.
- `vm.sh type` maps printable ASCII only; keep typed commands short
  (that's what the `/a` and `/t` aliases are for).
- pacstrap mirror speed varies; if the serial log stalls >10 min on
  downloads, screenshot/serial-check before assuming a hang.
- The VMs bind SSH on 127.0.0.1:2222 (arch) / 2223 (artix) — collisions
  with an old VM mean a previous instance is still running.
- Don't run two `boot-iso arch` phases concurrently with one workdir;
  serial sockets and seed.iso are per-name but the HTTP port is shared
  (that part is fine — it's the disk names that collide).
- Everything in `~/.cache/hyprset-vmtest` is disposable; `rm -rf` it for
  a truly clean slate (keys get regenerated).
