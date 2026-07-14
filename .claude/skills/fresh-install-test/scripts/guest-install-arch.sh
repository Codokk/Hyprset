#!/bin/bash
# Unattended Arch base install, run INSIDE the archiso live environment
# (cloud-init runcmd fetches it, or paste over serial). Installs to
# /dev/vda, BIOS/MBR, serial console enabled, sshd up with the host's
# vmtest key, then powers off. Progress goes to the caller's stdout
# (cloud-init redirects it to ttyS0 → the host's serial log).
set -euxo pipefail

HOST=http://10.0.2.2:8642

sfdisk /dev/vda <<'EOF'
label: dos
,,L,*
EOF
mkfs.ext4 -qF /dev/vda1
mount /dev/vda1 /mnt

# linux-firmware is pointless in a VM and pacstrap's biggest download
pacstrap -K /mnt base linux grub networkmanager openssh sudo

genfstab -U /mnt >> /mnt/etc/fstab
mkdir -p /mnt/root/.ssh
curl -s "$HOST/authorized_keys" > /mnt/root/.ssh/authorized_keys
chmod 700 /mnt/root/.ssh && chmod 600 /mnt/root/.ssh/authorized_keys

arch-chroot /mnt bash -euxs <<'CHROOT'
ln -sf /usr/share/zoneinfo/UTC /etc/localtime
sed -i 's/^#en_US.UTF-8/en_US.UTF-8/' /etc/locale.gen && locale-gen
echo LANG=en_US.UTF-8 > /etc/locale.conf
echo hyprtest > /etc/hostname
echo root:hyprtest | chpasswd
useradd -m -G wheel tester
echo tester:hyprtest | chpasswd
echo '%wheel ALL=(ALL:ALL) NOPASSWD: ALL' > /etc/sudoers.d/99-wheel
systemctl enable NetworkManager sshd serial-getty@ttyS0
sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="console=tty0 console=ttyS0,115200"/' /etc/default/grub
grub-install --target=i386-pc /dev/vda
grub-mkconfig -o /boot/grub/grub.cfg
CHROOT

echo INSTALL-DONE
sleep 2
systemctl poweroff
