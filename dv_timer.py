#!/usr/bin/env python3
"""DroidVault auto-lock: one small background watcher per unlocked vault.

The password is passed through a pipe and kept only in the watcher's memory.
The state file holds just the process id and the deadline, never the password.
At the deadline the watcher saves changes into the vault, verifies it and
removes the unlocked folder, exactly like 'Close unlocked vault'.
"""
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time

TIMER_DIR = os.path.join(os.path.expanduser("~"), ".config", "droidvault", "timers")
LOG_FILE = os.path.join(TIMER_DIR, "autolock.log")
WARN_BEFORE = 60
BUSY = False


def _paths(name):
    base = os.path.join(TIMER_DIR, name)
    return base + ".json", base + ".lock"


def _alive(pid):
    try:
        with open(f"/proc/{int(pid)}/cmdline", "rb") as f:
            return b"dv_timer" in f.read()
    except (OSError, ValueError, TypeError):
        return False


def _read_state(name):
    try:
        with open(_paths(name)[0], encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def set_deadline(name, deadline):
    """Move a running timer's lock time. The timer reads it within a few seconds."""
    s = _read_state(name)
    if not s or not _alive(s.get("pid")):
        return False
    s["deadline"] = deadline
    state = _paths(name)[0]
    with open(state + ".part", "w", encoding="utf-8") as f:
        json.dump(s, f)
    os.replace(state + ".part", state)
    return True


def time_left(name):
    """Seconds until auto-lock, or None if no timer is running for this vault."""
    s = _read_state(name)
    if not s or not _alive(s.get("pid")):
        return None
    return max(0.0, s["deadline"] - time.time())


def fmt_left(sec):
    if sec < 60:
        return "<1m"
    m = int((sec + 59) // 60)
    return f"{m // 60}h{m % 60:02d}m" if m >= 60 else f"{m}m"


def cancel(name):
    """Stop the timer. If it is saving right now, wait until it has finished.
    Returns the old deadline, or None if no timer was running."""
    s = _read_state(name)
    if not s:
        return None
    pid = s.get("pid")
    running = _alive(pid)
    if running:
        try:
            os.kill(int(pid), signal.SIGTERM)
        except OSError:
            pass
    os.makedirs(TIMER_DIR, mode=0o700, exist_ok=True)
    with open(_paths(name)[1], "a") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)   # a running auto-lock holds this until it is done
        fcntl.flock(lf, fcntl.LOCK_UN)
    for _ in range(50):
        if not _alive(pid):
            break
        time.sleep(0.1)
    try:
        os.remove(_paths(name)[0])
    except OSError:
        pass
    return s.get("deadline") if running else None


def start(vault, folder, password, minutes=None, deadline=None):
    """Start (or restart) the auto-lock watcher for an unlocked folder."""
    os.makedirs(TIMER_DIR, mode=0o700, exist_ok=True)
    name = os.path.basename(folder)
    cancel(name)
    if deadline is None:
        deadline = time.time() + minutes * 60
    here = os.path.dirname(os.path.abspath(__file__))
    with open(LOG_FILE, "ab") as log:
        p = subprocess.Popen([sys.executable, os.path.join(here, "dv_timer.py"),
                              os.path.abspath(vault), os.path.abspath(folder), repr(deadline)],
                             stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log,
                             cwd=here, start_new_session=True)
    p.stdin.write(password)
    p.stdin.close()
    state = _paths(name)[0]
    with open(state + ".part", "w", encoding="utf-8") as f:
        json.dump({"pid": p.pid, "deadline": deadline}, f)
    os.replace(state + ".part", state)
    return deadline


def _notify(name, title, text):
    if not shutil.which("termux-notification"):
        return
    try:
        subprocess.Popen(["termux-notification", "--id", f"droidvault-{name}",
                          "--title", title, "--content", text],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)   # never wait for it
    except (OSError, subprocess.SubprocessError):
        pass


def _log(text):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


class _LockNow(Exception):
    pass


def _on_lock_now(signum, frame):
    if not BUSY:
        raise _LockNow()


def _progress_path(name):
    return os.path.join(TIMER_DIR, name + ".progress")


class _FileProgress:
    """Progress hook for the background timer: writes its progress to a small file,
    so the menu can show a live bar while the timer saves and locks."""
    def __init__(self, path):
        self.path, self.seq, self.label, self.total, self.done_b, self.last = path, 0, "", 0, 0, 0

    def _write(self, force=False):
        if force or time.time() - self.last >= 0.2:
            try:
                with open(self.path + ".part", "w") as f:
                    json.dump({"seq": self.seq, "label": self.label,
                               "total": self.total, "done": self.done_b}, f)
                os.replace(self.path + ".part", self.path)
            except OSError:
                pass
            self.last = time.time()

    def start(self, total, label):
        self.seq += 1
        self.label, self.total, self.done_b = label, total, 0
        self._write(True)

    def tick(self, n):
        self.done_b += n
        self._write()

    def done(self):
        self.done_b = self.total
        self._write(True)


def lock_now(name, bar=None):
    """Tell a running timer to save and lock right now, and wait until it has finished,
    showing its progress on `bar`. Returns True if a timer did it, False if none was running."""
    s = _read_state(name)
    if not s or not _alive(s.get("pid")):
        return False
    try:
        os.kill(int(s["pid"]), signal.SIGUSR1)
    except OSError:
        return False
    seq, shown = None, 0
    with open(_paths(name)[1], "a") as lf:
        while True:
            try:
                fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)   # free = timer has finished
                break
            except OSError:
                pass
            if bar is not None:
                try:
                    with open(_progress_path(name)) as f:
                        p = json.load(f)
                except (OSError, ValueError):
                    p = None
                if p and p["seq"] != seq:
                    if seq is not None:
                        bar.done()
                    seq, shown = p["seq"], 0
                    bar.start(p["total"], p["label"])
                if p and p["seq"] == seq:
                    bar.tick(p["done"] - shown)
                    shown = p["done"]
            time.sleep(0.15)
        fcntl.flock(lf, fcntl.LOCK_UN)
    if bar is not None and seq is not None:
        bar.done()
    return True


def _on_term(signum, frame):
    if not BUSY:          # never stop in the middle of writing the vault
        sys.exit(0)


def _watch(vault, folder, deadline):
    global BUSY
    password = sys.stdin.buffer.read()
    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGUSR1, _on_lock_now)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    name = os.path.basename(folder)
    lf = open(_paths(name)[1], "a")
    fcntl.flock(lf, fcntl.LOCK_EX)
    warned = False
    try:
        while True:
            if not os.path.isdir(folder):
                return 0                       # closed by hand
            s = _read_state(name)
            if s and s.get("pid") == os.getpid():
                deadline = s["deadline"]       # the user may have changed the time
            left = deadline - time.time()
            if left > WARN_BEFORE:
                warned = False
            if left <= 0:
                break
            if left <= WARN_BEFORE and not warned:
                _notify(name, "DroidVault", f"{name} will auto-lock in 1 minute. Save your work.")
                warned = True
            time.sleep(min(left, 5))
    except _LockNow:
        pass                                   # Close all: lock right now
    BUSY = True
    import dv_vault
    dv_vault.PROGRESS = _FileProgress(_progress_path(name))
    try:
        from dv_vault import update_vault, check_source_matches, read_index, open_key_file
        from dv_menu import find_changes
        index = read_index(vault, open_key_file(vault, password))
        cache = {}
        changes = find_changes(folder, index, cache)
        if changes:
            update_vault(vault, folder, password, cache=cache, final_verify=False)
        check_source_matches(folder, vault, password, cache)
        shutil.rmtree(folder)
        _log(f"auto-locked {name} ({len(changes)} change(s) saved)")
        _notify(name, "DroidVault", f"\U0001F510 {name} auto-locked"
                + (f", {len(changes)} change(s) saved." if changes else "."))
        return 0
    except Exception as e:  # keep files open rather than lose anything
        _log(f"auto-lock FAILED for {name}: {e}")
        _notify(name, "DroidVault", f"Auto-lock failed for {name}. Open DroidVault and close it.")
        return 1
    finally:
        for p in (_paths(name)[0], _progress_path(name)):
            try:
                os.remove(p)
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(_watch(sys.argv[1], sys.argv[2], float(sys.argv[3])))
