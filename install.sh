#!/usr/bin/env bash
# Installs OpenVPN Control into /opt/openvpn-linux and registers it with the desktop.
#
#   sudo ./install.sh                      # app only (configs/ is left alone)
#   sudo ./install.sh /path/to/configs     # also moves every *.ovpn / *.conf from that folder
#
# Everything under /opt/openvpn-linux ends up root-owned: openvpn runs those
# config files as root (via pkexec), so they must not be editable without sudo.
set -euo pipefail

PREFIX=/opt/openvpn-linux
SRC="$(cd "$(dirname "${0}")" && pwd)"
CONFIG_SRC="${1:-}"

command -v openvpn >/dev/null || echo "WARNING: openvpn is not installed (sudo apt install openvpn)"
python3 -c 'import tkinter' 2>/dev/null || echo "WARNING: python3-tk is not installed (sudo apt install python3-tk)"
command -v pkexec   >/dev/null || echo "WARNING: pkexec is not installed (sudo apt install policykit-1)"
command -v secret-tool >/dev/null || echo "NOTE: libsecret-tools missing - 'remember password' will use a 0600 file instead of the keyring"

install -d -m 755 "$PREFIX" "$PREFIX/configs"
install -m 644 "$SRC/openVpnGUI.py" "$SRC/README.md" "$SRC/LICENSE.txt" "$SRC/openvpn-linux.png" "$PREFIX/"
install -m 755 "$SRC/openvpn-linux" "$PREFIX/openvpn-linux"

if [[ -n "$CONFIG_SRC" ]]; then
  if [[ -d "$CONFIG_SRC" ]]; then
    find "$CONFIG_SRC" -maxdepth 1 -type f \( -name '*.ovpn' -o -name '*.conf' \) \
      -exec mv -t "$PREFIX/configs" {} +
    chmod 644 "$PREFIX"/configs/*
    echo "Configs now in $PREFIX/configs:"
    ls -1 "$PREFIX"/configs
  else
    echo "WARNING: '$CONFIG_SRC' is not a directory - nothing moved" >&2
  fi
fi
chown -R root:root "$PREFIX"

install -D -m 644 "$SRC/openvpn-linux.svg" /usr/share/icons/hicolor/scalable/apps/openvpn-linux.svg
install -D -m 644 "$SRC/openvpn-linux.png" /usr/share/icons/hicolor/256x256/apps/openvpn-linux.png
install -D -m 644 "$SRC/openvpn-linux.desktop" /usr/share/applications/openvpn-linux.desktop
ln -sf "$PREFIX/openvpn-linux" /usr/local/bin/openvpn-linux
gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
update-desktop-database >/dev/null 2>&1 || true

echo "Installed. Launch it from the app grid ('OpenVPN Control') or run: openvpn-linux"
