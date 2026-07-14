#!/bin/sh
# Unattended Artix (OpenRC) base install, run INSIDE the artix live
# environment. Fetched by typing something short on the VGA console
# (served as /a):   dhcpcd; curl -s 10.0.2.2:8642/a | sh
# Installs to /dev/vda, BIOS/MBR, serial getty via inittab, sshd with the
# host's vmtest key, then powers off.
set -eux

HOST=http://10.0.2.2:8642

sfdisk /dev/vda <<'EOF'
label: dos
,,L,*
EOF
mkfs.ext4 -qF /dev/vda1
mount /dev/vda1 /mnt

basestrap /mnt base openrc elogind-openrc linux grub \
    networkmanager networkmanager-openrc openssh openssh-openrc sudo

fstabgen -U /mnt >> /mnt/etc/fstab
mkdir -p /mnt/root/.ssh
curl -s "$HOST/authorized_keys" > /mnt/root/.ssh/authorized_keys
chmod 700 /mnt/root/.ssh
chmod 600 /mnt/root/.ssh/authorized_keys

artix-chroot /mnt sh -eux <<'CHROOT'
ln -sf /usr/share/zoneinfo/UTC /etc/localtime
sed -i 's/^#en_US.UTF-8/en_US.UTF-8/' /etc/locale.gen && locale-gen
echo LANG=en_US.UTF-8 > /etc/locale.conf
echo hyprtest > /etc/hostname
echo 'hostname="hyprtest"' > /etc/conf.d/hostname
echo root:hyprtest | chpasswd
useradd -m -G wheel tester
echo tester:hyprtest | chpasswd
echo '%wheel ALL=(ALL:ALL) NOPASSWD: ALL' > /etc/sudoers.d/99-wheel
rc-update add NetworkManager default
rc-update add sshd default
# sysvinit serial console so the host can watch boot over the socket
echo 's0:12345:respawn:/sbin/agetty -L 115200 ttyS0 vt100' >> /etc/inittab
sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="console=tty0 console=ttyS0,115200"/' /etc/default/grub
grub-install --target=i386-pc /dev/vda
grub-mkconfig -o /boot/grub/grub.cfg
CHROOT

echo INSTALL-DONE
sleep 2
poweroff -f
