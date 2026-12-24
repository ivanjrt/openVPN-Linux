# openVPN Linux
<img width="580" height="758" alt="image" src="https://github.com/user-attachments/assets/0bd26f46-998d-4b94-a455-2f7e865b8506" />

This Python App was created because Linux does not have a proper method to add `.openvpn` in its Network Settings, this can be time consuming trying to adjust the right tweak. <br/>
the second option is to install `OpenVPN` then a command like: `sudo openvpn --config /path/to/config.ovpn....` although it requires, opening Terminal typing everytime, going into the right path,  and becoming tedious work.

# What it does
- **Server dropdown** listing every `.ovpn` / `.conf` in `configs/` (re-scanned each time you open it), with **Browse** kept for files that live elsewhere.
- **Credentials**: username in plain text, password masked. Tick **Remember my credentials** and the password goes into the desktop keyring (GNOME Keyring / Secret Service) - never into a plain-text file. Untick it and it is deleted again.
- **Real status** parsed from OpenVPN's own output (`Connected` / `Authentication failed` / `Disconnected`) instead of assuming success on launch.
- Starts OpenVPN through polkit (`pkexec`) - no sudoers edits, no terminal - and stops it gracefully through OpenVPN's management socket, so Disconnect needs no second password prompt.
- **Restart VPN** button: disconnects and reconnects with the same server and credentials in one click.
- Remembers the last server you used.

# Requirements
```
sudo apt install openvpn python3-tk policykit-1 libsecret-tools procps
```
`libsecret-tools` (the `secret-tool` CLI) is only for the keyring; without it the password falls back to a mode-600 file in `~/.config/openvpn-linux/`.

# Install
```
git clone https://github.com/ivanjrt/openVPN-Linux.git
cd openVPN-Linux
sudo bash install.sh /path/to/folder/with/your/.ovpn/files
```
This installs the app to `/opt/openvpn-linux` (root-owned, the usual place for third-party software), moves the configs into `/opt/openvpn-linux/configs/`, adds **OpenVPN Control** (with its shield icon) to the app grid and an `openvpn-linux` command on your `PATH`.

# Adding servers later
```
sudo cp newserver.ovpn /opt/openvpn-linux/configs/
```
It shows up in the dropdown next time you open it - no restart needed. Or just hit **Browse**.

# Where things live
| What                                   | Where                                                                         |
|----------------------------------------|-------------------------------------------------------------------------------|
| App + configs                          | `/opt/openvpn-linux/` (root-owned)                                            |
| Last server, username, "remember" flag | `~/.config/openvpn-linux/settings.json`                                       |
| Password (only if remembered)          | desktop keyring, item `OpenVPN Control`                                       |
| Launcher                               | `/usr/share/applications/openvpn-linux.desktop`, `/usr/local/bin/openvpn-linux` |

# NOTES:
Init Release so far it does what it should.

Implementations to be done:
- ~~Add Images as is pretty dull~~ (icon added)
- ~~The **Status Message** needs to be changed to read verbose from its console, to determine its real status, rather than just working on assumption~~
