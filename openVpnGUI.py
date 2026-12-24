#!/usr/bin/env python3
"""OpenVPN Control - a small Tkinter front-end for OpenVPN on Linux.

Every *.ovpn / *.conf file in ./configs/ (next to this script) shows up in the
server dropdown; anything else can be picked with Browse.  OpenVPN is started
and stopped through polkit (pkexec), so no sudoers edits are needed.  The
optional "Remember my credentials" keeps the password in the desktop keyring
(Secret Service API via secret-tool) - never in plain text - and only the
username / last server in ~/.config/openvpn-linux/settings.json.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

APP_NAME = "OpenVPN Control"
APP_DIR = Path(__file__).resolve().parent
CONFIG_DIR = APP_DIR / "configs"
CONFIG_SUFFIXES = (".ovpn", ".conf")

USER_DIR = Path.home() / ".config" / "openvpn-linux"
SETTINGS_FILE = USER_DIR / "settings.json"
FALLBACK_PASSWORD_FILE = USER_DIR / "password"  # only used when no keyring tool exists
ICON_FILE = APP_DIR / "openvpn-linux.png"  # Tk can't read SVG; used for the window icon

OPENVPN_BIN = shutil.which("openvpn") or "/usr/sbin/openvpn"
PKEXEC_BIN = shutil.which("pkexec") or "/usr/bin/pkexec"
PGREP_BIN = shutil.which("pgrep") or "/usr/bin/pgrep"

# secret-tool attribute pairs identifying our item in the keyring
KEYRING_ATTRS = ("app", "openvpn-linux", "service", "openvpn")


def load_settings() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(settings: dict) -> None:
    USER_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(settings, indent=2) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(SETTINGS_FILE)


def openvpn_pids() -> list[int]:
    """PIDs of every running `openvpn` process (pgrep needs no privileges to see them)."""
    try:
        result = subprocess.run([PGREP_BIN, "-x", "openvpn"], capture_output=True, text=True)
    except OSError:
        return []
    return [int(pid) for pid in result.stdout.split()]


class CredentialStore:
    """Password storage.

    Prefers the desktop keyring (GNOME Keyring or any Secret Service provider)
    through the `secret-tool` CLI.  Without it, falls back to a 0600 file in
    ~/.config/openvpn-linux/.
    """

    def __init__(self) -> None:
        self.tool = shutil.which("secret-tool")

    @property
    def backend(self) -> str:
        return "desktop keyring" if self.tool else "private file"

    def _keyring(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                [self.tool, *args, *KEYRING_ATTRS],
                input=stdin, text=True, capture_output=True, timeout=30,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("keyring request timed out (is the keyring locked?)") from exc

    def save_password(self, password: str) -> tuple[bool, str]:
        """Store the password; returns (ok, human readable message)."""
        if self.tool:
            try:
                result = self._keyring("store", "--label=OpenVPN Control", stdin=password)
            except RuntimeError as exc:
                return False, str(exc)
            if result.returncode == 0:
                return True, "Password stored in the desktop keyring."
            return False, result.stderr.strip() or result.stdout.strip() or f"secret-tool exit {result.returncode}"
        USER_DIR.mkdir(parents=True, exist_ok=True)
        fd = os.open(FALLBACK_PASSWORD_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(password)
        os.chmod(FALLBACK_PASSWORD_FILE, 0o600)
        return True, f"secret-tool not found - password stored in {FALLBACK_PASSWORD_FILE} (mode 600)."

    def load_password(self) -> str | None:
        if self.tool:
            try:
                result = self._keyring("lookup")
                if result.returncode == 0:
                    return result.stdout.rstrip("\n") or None
            except RuntimeError:
                pass
        try:
            return FALLBACK_PASSWORD_FILE.read_text()
        except OSError:
            return None

    def clear(self) -> None:
        if self.tool:
            try:
                self._keyring("clear")
            except RuntimeError:
                pass
        try:
            FALLBACK_PASSWORD_FILE.unlink()
        except OSError:
            pass


class OpenVPNControlGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_NAME)
        self.root.geometry("580x720")
        self.root.minsize(480, 560)
        self.set_window_icon()

        # VPN state
        self.vpn_running = False
        self.vpn_process = None
        self.auth_file = None
        self.config_file = None
        self.stop_requested = False
        self.ever_connected = False
        self.auth_failed = False
        self.events: queue.Queue = queue.Queue()  # worker threads -> Tk thread

        self.settings = load_settings()
        self.store = CredentialStore()

        self._build_ui()
        self._restore_state()
        self.update_output(f"Config directory: {CONFIG_DIR}\n")
        self.update_output(f"Password storage: {self.store.backend}\n")

        # Bind window closing event + start the event pump
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.poll_id = self.root.after(100, self._poll_events)

    # ----------------------------------------------------------------- UI
    def set_window_icon(self) -> None:
        """Give the window itself an icon (alt-tab / dock); the SVG theme icon
        covers the app grid, this PNG covers the running window."""
        try:
            icon = tk.PhotoImage(file=str(ICON_FILE))
        except tk.TclError:
            return
        self.root.iconphoto(True, icon)
        self._icon_image = icon  # Tk doesn't own the image; keep a reference

    def _build_ui(self) -> None:
        self.root.rowconfigure(0, weight=1)
        self.root.columnconfigure(0, weight=1)

        main_frame = ttk.Frame(self.root, padding="20")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        main_frame.columnconfigure(0, weight=1)
        main_frame.rowconfigure(4, weight=1)  # the log area soaks up extra height

        # Title Label
        ttk.Label(main_frame, text="OpenVPN Connection Manager", font=('Helvetica', 12, 'bold')) \
            .grid(row=0, column=0, pady=(0, 20))

        # Configuration: dropdown of configs/ + Browse
        self.config_frame = ttk.LabelFrame(main_frame, text="Configuration", padding="10")
        self.config_frame.grid(row=1, column=0, pady=10, sticky=(tk.W, tk.E))
        self.config_frame.columnconfigure(1, weight=1)

        ttk.Label(self.config_frame, text="Server:") \
            .grid(row=0, column=0, padx=5, pady=(0, 5), sticky=tk.W)

        # values are refreshed every time the list drops down (postcommand)
        self.config_combo = ttk.Combobox(self.config_frame, state="readonly",
                                         postcommand=self.refresh_configs)
        self.config_combo.grid(row=0, column=1, padx=5, pady=(0, 5), sticky=(tk.W, tk.E))
        self.config_combo.bind("<<ComboboxSelected>>", self.on_config_selected)

        self.browse_button = ttk.Button(self.config_frame, text="Browse", command=self.browse_config)
        self.browse_button.grid(row=0, column=2, padx=5, pady=(0, 5))

        # full path of the selected file (display only)
        self.config_path = ttk.Entry(self.config_frame, state="readonly")
        self.config_path.grid(row=1, column=0, columnspan=3, padx=5, sticky=(tk.W, tk.E))

        # Credentials
        self.cred_frame = ttk.LabelFrame(main_frame, text="Credentials", padding="10")
        self.cred_frame.grid(row=2, column=0, pady=10, sticky=(tk.W, tk.E))
        self.cred_frame.columnconfigure(1, weight=1)

        ttk.Label(self.cred_frame, text="Username:") \
            .grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.username_entry = ttk.Entry(self.cred_frame)  # plain text
        self.username_entry.grid(row=0, column=1, padx=5, pady=5, sticky=(tk.W, tk.E))

        ttk.Label(self.cred_frame, text="Password:") \
            .grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        self.password_entry = ttk.Entry(self.cred_frame, show="●")  # masked
        self.password_entry.grid(row=1, column=1, padx=5, pady=5, sticky=(tk.W, tk.E))

        self.remember_var = tk.BooleanVar(value=bool(self.settings.get("remember_credentials")))
        self.remember_check = ttk.Checkbutton(self.cred_frame, text="Remember my credentials",
                                              variable=self.remember_var,
                                              command=self.on_remember_toggled)
        self.remember_check.grid(row=2, column=0, columnspan=2, padx=5, pady=(2, 0), sticky=tk.W)

        # Control Frame for button and status
        control_frame = ttk.Frame(main_frame)
        control_frame.grid(row=3, column=0, pady=20)

        self.vpn_button = ttk.Button(control_frame, text="Connect VPN", command=self.toggle_vpn, width=20)
        self.vpn_button.grid(row=0, column=0, pady=5)

        self.status_label = ttk.Label(control_frame, text="Status: Disconnected", font=('Helvetica', 10))
        self.status_label.grid(row=1, column=0, pady=5)

        # Output Frame
        output_frame = ttk.LabelFrame(main_frame, text="Connection Log", padding="10")
        output_frame.grid(row=4, column=0, pady=10, sticky=(tk.W, tk.E, tk.N, tk.S))
        output_frame.columnconfigure(0, weight=1)
        output_frame.rowconfigure(0, weight=1)

        self.output_text = tk.Text(output_frame, height=12, wrap=tk.WORD)
        self.output_text.grid(row=0, column=0, pady=5, sticky=(tk.W, tk.E, tk.N, tk.S))
        self.output_text.config(state=tk.DISABLED)

        scrollbar = ttk.Scrollbar(output_frame, orient="vertical", command=self.output_text.yview)
        scrollbar.grid(row=0, column=1, sticky=(tk.N, tk.S))
        self.output_text.configure(yscrollcommand=scrollbar.set)

    # --------------------------------------------------------- configuration
    def list_configs(self) -> list[str]:
        if not CONFIG_DIR.is_dir():
            return []
        return sorted(p.name for p in CONFIG_DIR.iterdir()
                      if p.is_file() and p.suffix.lower() in CONFIG_SUFFIXES)

    def refresh_configs(self) -> None:
        """Re-scan configs/ (runs every time the dropdown opens, so newly
        dropped-in files appear without restarting)."""
        self.config_combo["values"] = self.list_configs()

    def on_config_selected(self, _event=None) -> None:
        name = self.config_combo.get()
        if name:
            self.select_config(CONFIG_DIR / name)

    def select_config(self, path) -> None:
        path = Path(path)
        self.config_file = str(path)
        self.config_path.config(state="normal")
        self.config_path.delete(0, tk.END)
        self.config_path.insert(0, str(path))
        self.config_path.config(state="readonly")
        self.config_combo.set(path.name)
        self.settings["last_config"] = str(path)
        save_settings(self.settings)

    def browse_config(self) -> None:
        if self.vpn_running:
            return
        filename = filedialog.askopenfilename(
            parent=self.root,
            title="Select OpenVPN config file",
            initialdir=str(CONFIG_DIR if CONFIG_DIR.is_dir() else Path.home()),
            filetypes=(("OpenVPN files", "*.ovpn *.conf"), ("All files", "*.*")),
        )
        if filename:
            self.select_config(filename)

    # ------------------------------------------------------------ credentials
    def on_remember_toggled(self) -> None:
        remember = self.remember_var.get()
        self.settings["remember_credentials"] = remember
        if not remember:
            self.store.clear()
            self.settings.pop("username", None)
            self.update_output("Saved credentials cleared.\n")
        save_settings(self.settings)

    def save_credentials(self) -> None:
        ok, message = self.store.save_password(self.password_entry.get())
        self.update_output(message + "\n")
        if ok:
            self.settings.update(remember_credentials=True,
                                 username=self.username_entry.get().strip())
        else:
            self.settings["remember_credentials"] = False
            self.remember_var.set(False)
        save_settings(self.settings)

    def _restore_state(self) -> None:
        """Re-select the last server and refill remembered credentials."""
        self.refresh_configs()
        last = self.settings.get("last_config")
        if last and Path(last).is_file():
            self.select_config(Path(last))
        elif self.config_combo["values"]:
            self.config_combo.current(0)
            self.on_config_selected()

        if self.settings.get("remember_credentials"):
            self.username_entry.insert(0, self.settings.get("username", ""))
            password = self.store.load_password()
            if password:
                self.password_entry.insert(0, password)
            else:
                self.remember_var.set(False)
                self.update_output("Remembered password not found - please re-enter it.\n")

    # ---------------------------------------------------------------- VPN
    def create_auth_file(self, username: str, password: str) -> str | None:
        try:
            fd, name = tempfile.mkstemp(prefix="openvpn-auth-")  # created with mode 600
            with os.fdopen(fd, "w") as handle:
                handle.write(f"{username}\n{password}\n")
            return name
        except OSError as exc:
            self.update_output(f"Error creating auth file: {exc}\n")
            return None

    def cleanup_auth_file(self) -> None:
        if self.auth_file:
            try:
                os.unlink(self.auth_file)
            except OSError:
                pass
            self.auth_file = None

    def toggle_vpn(self) -> None:
        if self.vpn_running:
            self.stop_vpn()
        else:
            self.start_vpn()

    def start_vpn(self) -> None:
        if not Path(PKEXEC_BIN).is_file():
            messagebox.showerror("Error", "pkexec (polkit) was not found - install the 'policykit-1' package.")
            return
        if not Path(OPENVPN_BIN).is_file():
            messagebox.showerror("Error", "openvpn was not found - install it with: sudo apt install openvpn")
            return
        if not self.config_file or not Path(self.config_file).is_file():
            messagebox.showerror("Error", "Please select a config file first")
            return
        username = self.username_entry.get().strip()
        password = self.password_entry.get()
        if not username or not password:
            messagebox.showerror("Error", "Please enter both username and password")
            return

        if self.remember_var.get():
            self.save_credentials()

        self.auth_file = self.create_auth_file(username, password)
        if not self.auth_file:
            messagebox.showerror("Error", "Failed to create authentication file")
            return

        self.vpn_running = True
        self.stop_requested = False
        self.ever_connected = False
        self.auth_failed = False
        self.vpn_button.config(text="Disconnect VPN")
        self.set_status("Connecting...", "orange")

        for widget in (self.username_entry, self.password_entry, self.remember_check):
            widget.config(state="disabled")
        self.config_combo.config(state="disabled")
        self.browse_button.config(state="disabled")

        self.update_output(f"Starting OpenVPN with config: {self.config_file}\n")
        threading.Thread(target=self.run_vpn, args=(self.config_file, self.auth_file), daemon=True).start()

    def stop_vpn(self) -> None:
        if not self.vpn_running:
            return
        self.stop_requested = True
        self.set_status("Disconnecting...", "orange")
        threading.Thread(target=self.stop_process, args=(self.vpn_process,), daemon=True).start()

    def run_vpn(self, config_path: str, auth_file: str) -> None:
        """Worker thread: launch openvpn via pkexec and stream its output to the UI queue."""
        command = [PKEXEC_BIN, OPENVPN_BIN, "--config", config_path, "--auth-user-pass", auth_file]
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, bufsize=1)
        except OSError as exc:
            self.events.put(("log", f"Error launching OpenVPN: {exc}\n"))
            self.events.put(("exit", 127))
            return
        self.events.put(("started", process))
        try:
            for line in process.stdout:
                self.events.put(("log", line))
        except OSError:
            pass
        self.events.put(("exit", process.wait()))

    def stop_process(self, process) -> None:
        """Worker thread, no Tk calls.  Terminate the pkexec/openvpn pipeline; if
        openvpn survives as root, ask polkit once more to kill it by PID."""
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        pids = openvpn_pids()
        if pids:
            self.events.put(("log", "Authorization needed to stop the OpenVPN process.\n"))
            try:
                subprocess.run([PKEXEC_BIN, "kill", *(str(pid) for pid in pids)],
                               capture_output=True, text=True)
            except OSError:
                pass
            if openvpn_pids():
                self.events.put(("log", "WARNING: OpenVPN is still running - stopping it was not authorized.\n"))
                self.events.put(("stop_failed", None))
                return
        self.events.put(("exit", process.returncode if process else 0))

    # --------------------------------------------------------- UI plumbing
    def _poll_events(self) -> None:
        """Marshal worker-thread events onto the Tk thread (Tkinter is not thread-safe)."""
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self.update_output(payload)
                    self.inspect_log_line(payload)
                elif kind == "started":
                    self.vpn_process = payload
                elif kind == "exit":
                    self.finish(payload)
                elif kind == "stop_failed":
                    self.set_status("OpenVPN still running - press Disconnect again", "red")
        except queue.Empty:
            pass
        self.poll_id = self.root.after(100, self._poll_events)

    def inspect_log_line(self, line: str) -> None:
        """Derive the real status from OpenVPN's own output."""
        if "Initialization Sequence Completed" in line:
            self.ever_connected = True
            self.set_status("Connected", "green")
        elif "AUTH_FAILED" in line:
            self.auth_failed = True
            self.set_status("Authentication failed - check username/password", "red")
        elif "SIGTERM" in line or "SIGINT" in line:
            self.set_status("Disconnecting...", "orange")

    def finish(self, exit_code: int) -> None:
        """Reset the UI after OpenVPN has exited (idempotent)."""
        if not self.vpn_running:
            return
        self.vpn_running = False
        self.vpn_process = None
        self.cleanup_auth_file()

        for widget in (self.username_entry, self.password_entry, self.remember_check):
            widget.config(state="normal")
        self.config_combo.config(state="readonly")
        self.browse_button.config(state="normal")
        self.vpn_button.config(text="Connect VPN")

        if self.auth_failed and not self.ever_connected:
            self.set_status("Authentication failed", "red")
        elif exit_code in (126, 127) and not self.ever_connected:
            self.set_status("Not authorized (polkit) or openvpn missing", "red")
        elif self.stop_requested or exit_code in (0, 15, -15):
            self.set_status("Disconnected")
        else:
            self.set_status(f"Disconnected (openvpn exit code {exit_code})")
        self.update_output(f"OpenVPN exited with code {exit_code}.\n")

    def set_status(self, text: str, color: str = "") -> None:
        self.status_label.config(text=f"Status: {text}", foreground=color)

    def update_output(self, text: str) -> None:
        self.output_text.config(state=tk.NORMAL)
        self.output_text.insert(tk.END, text)
        self.output_text.see(tk.END)
        self.output_text.config(state=tk.DISABLED)

    def on_closing(self) -> None:
        if self.vpn_running:
            if not messagebox.askyesno(APP_NAME, "The VPN is still running. Disconnect and exit?",
                                       parent=self.root):
                return
            self.stop_requested = True
            self.stop_process(self.vpn_process)  # synchronous so the tunnel doesn't outlive us
            self.cleanup_auth_file()
        self.root.after_cancel(self.poll_id)
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk(className="OpenvpnControl")  # WM_CLASS, matches StartupWMClass in the .desktop file
    app = OpenVPNControlGUI(root)
    root.mainloop()
