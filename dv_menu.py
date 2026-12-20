#!/usr/bin/env python3
"""DroidVault menu v0.3 - simple numbered menu on top of dv_vault.py"""
import os
import re
import sys

from dv_core import VaultError, ask_password
from dv_vault import lock, seal, unlock, list_vault, verify, selftest, human, KEY_FILE
from dv_vault import open_key_file, read_index, check_source_matches
from dv_vault import create_recovery, open_with_recovery, set_password, has_recovery, RECOVERY_FILE
from dv_vault import update_vault, add_decoy, quick_add, remove_added_originals
from dv_vault import export_backup, restore_backup, BACKUP_EXT, extract_entries
import getpass
import shutil
import hashlib
import dv_ui
import dv_vault
import dv_timer
import time

STORAGE = os.environ.get("DV_STORAGE", "/storage/emulated/0")
VAULT_ROOT = os.path.join(STORAGE, "DroidVault")
UNLOCK_ROOT = os.path.join(STORAGE, "DroidVault_Unlocked")
BACKUP_ROOT = os.path.join(STORAGE, "DroidVault_Backups")
EXTRACT_ROOT = os.path.join(STORAGE, "DroidVault_Extracted")
PROTECTED = {"Android"}

C = {"r": "\033[91m", "g": "\033[92m", "y": "\033[93m", "c": "\033[96m", "b": "\033[1m", "x": "\033[0m"}


def say(color, text):
    print(f"{C[color]}{text}{C['x']}")


def ask(prompt):
    try:
        return input(f"{C['y']}{prompt}{C['x']}").strip()
    except EOFError:
        return "q"


def pause():
    ask("\nPress Enter to continue...")


def storage_ok():
    try:
        os.listdir(STORAGE)
        return True
    except OSError:
        say("r", "\n[!] DroidVault cannot read your phone storage.")
        print("    Fix:")
        print("    1. Run: termux-setup-storage")
        print("    2. Settings > Apps > Termux > Permissions > Files and media > Allow")
        print("    3. Force stop Termux, open it again (restart phone if needed)")
        return False


def is_vault(path):
    return os.path.isfile(os.path.join(path, KEY_FILE))


def folder_size(path):
    total, count = 0, 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
                count += 1
            except OSError:
                pass
    return total, count


def browse_folder():
    """Let user pick a folder by numbers. Returns path or None."""
    cur = STORAGE
    msg = ""
    while True:
        try:
            subs = sorted(d for d in os.listdir(cur)
                          if not d.startswith(".") and os.path.isdir(os.path.join(cur, d)))
        except OSError as e:
            say("r", f"[!] Cannot open folder: {e}")
            cur = os.path.dirname(cur) if cur != STORAGE else STORAGE
            continue
        rel = os.path.relpath(cur, STORAGE)
        dv_ui.clear()
        print()
        where = "/" + ("" if rel == "." else rel)
        dv_ui.box([(where, "\033[1m" + where + "\033[0m")], title="\U0001F4C2 Choose a folder", align="center")
        print()
        num = dv_ui.fg(dv_ui.PAL[2]) + dv_ui.BOLD
        dim, rst = dv_ui.DIM, dv_ui.RST
        for i, d in enumerate(subs, 1):
            full = os.path.join(cur, d)
            if cur == STORAGE and d in PROTECTED:
                print(f" {num}{i:>3}{rst}  \U0001F6AB {dim}{d}  (system){rst}")
            elif os.path.realpath(full) == os.path.realpath(VAULT_ROOT):
                print(f" {num}{i:>3}{rst}  \U0001F510 {dim}{d}  (your vaults){rst}")
            elif os.path.realpath(full) == os.path.realpath(UNLOCK_ROOT):
                print(f" {num}{i:>3}{rst}  \U0001F513 {dim}{d}  (unlocked files){rst}")
            else:
                print(f" {num}{i:>3}{rst}  \U0001F4C1 {d}")
        if not subs:
            print(f"      {dim}(no sub-folders here){rst}")
        print()
        g, y, r = dv_ui.fg(82) + dv_ui.BOLD, dv_ui.fg(214) + dv_ui.BOLD, dv_ui.fg(196) + dv_ui.BOLD
        print(f"  {g}[0]{rst} \u2714 Select this folder")
        print(f"  {y}[b]{rst} \u2b05 Back      {r}[q]{rst} \u2718 Cancel")
        if msg:
            say("r", msg)
            msg = ""
        choice = ask(" Choose: ").lower()
        if choice == "q":
            return None
        if choice == "b":
            if cur != STORAGE:
                cur = os.path.dirname(cur)
            continue
        if choice == "0":
            return cur
        if choice.isdigit() and 1 <= int(choice) <= len(subs):
            cur = os.path.join(cur, subs[int(choice) - 1])
        else:
            msg = "[X] Invalid choice"


def check_lockable(path):
    real = os.path.realpath(path)
    if real == os.path.realpath(STORAGE):
        raise VaultError("Cannot lock the whole phone storage. Choose a specific folder.")
    vroot = os.path.realpath(VAULT_ROOT)
    if real == vroot or real.startswith(vroot + os.sep) or vroot.startswith(real + os.sep):
        raise VaultError("Cannot lock the DroidVault folder itself or a folder containing it.")
    top = os.path.relpath(real, os.path.realpath(STORAGE)).split(os.sep)[0]
    if top in PROTECTED:
        raise VaultError("Android system folder cannot be locked.")
    if is_vault(path):
        raise VaultError("This folder is already a vault.")


def unique_path(base):
    if not os.path.exists(base):
        return base
    n = 2
    while os.path.exists(f"{base}_{n}"):
        n += 1
    return f"{base}_{n}"


def choose_vault_name(folder):
    default = re.sub(r"[^\w\-. ]", "_", os.path.basename(folder.rstrip("/"))) or "vault"
    name = ask(f"Vault name [{default}]: ") or default
    name = re.sub(r"[^\w\-. ]", "_", name).strip(". ") or default
    return unique_path(os.path.join(VAULT_ROOT, name))


def list_vaults():
    if not os.path.isdir(VAULT_ROOT):
        return []
    return sorted(d for d in os.listdir(VAULT_ROOT) if is_vault(os.path.join(VAULT_ROOT, d)))


def pick_vault():
    vaults = list_vaults()
    if not vaults:
        say("y", f"[i] No vaults found in {VAULT_ROOT}")
        return None
    print()
    dv_ui.box([("Choose a vault", None)], title="\U0001F510 Your vaults", align="center")
    print()
    num = dv_ui.fg(dv_ui.PAL[2]) + dv_ui.BOLD
    opened = set(open_vaults())
    for i, v in enumerate(vaults, 1):
        size, _ = folder_size(os.path.join(VAULT_ROOT, v))
        icon = "\U0001F513" if v in opened else "\U0001F510"
        tag = f"  {dv_ui.fg(214)}(open){dv_ui.RST}" if v in opened else ""
        print(f" {num}{i:>3}{dv_ui.RST}  {icon} {v}  {dv_ui.DIM}{human(size)}{dv_ui.RST}{tag}")
    print()
    print(f"  {dv_ui.fg(196) + dv_ui.BOLD}[q]{dv_ui.RST} \u2718 Cancel")
    choice = ask(" Choose vault: ")
    if choice.isdigit() and 1 <= int(choice) <= len(vaults):
        return os.path.join(VAULT_ROOT, vaults[int(choice) - 1])
    return None


def vault_password(vault, prompt="Password: ", tries=3):
    """Ask until the password opens the vault (max `tries`), so a typo never throws the user out."""
    for left in range(tries - 1, -1, -1):
        pw = getpass.getpass(prompt).encode("utf-8")
        try:
            open_key_file(vault, pw)
            return pw
        except VaultError as e:
            if "Wrong password" not in str(e):
                raise
            say("r", "[X] Wrong password" + (f" ({left} {'try' if left == 1 else 'tries'} left)" if left else ""))
    raise VaultError("Wrong password 3 times. Cancelled.")


def do_lock(delete_original):
    folder = browse_folder()
    if not folder:
        return
    check_lockable(folder)
    size, count = folder_size(folder)
    say("c", f"\n Selected: {folder}\n Files: {count}, Size: {human(size)}")
    if count == 0:
        say("y", "[i] Folder is empty. Nothing to lock.")
        return
    vault = choose_vault_name(folder)
    os.makedirs(VAULT_ROOT, exist_ok=True)
    say("c", f" Vault will be created at: {vault}")
    if ask("Continue? (y/n): ").lower() != "y":
        return
    pw = ask_password(confirm=True)
    if delete_original:
        seal(folder, vault, pw)
    else:
        lock(folder, vault, pw)
    say("g", f"\n[+] Vault ready: {os.path.basename(vault)}")
    show_recovery(create_recovery(vault, open_key_file(vault, pw)))


def show_recovery(code):
    print()
    lines = [("", None),
             ("YOUR RECOVERY CODE", "\033[1m" + "YOUR RECOVERY CODE" + "\033[0m"),
             ("", None),
             (code, "\033[1;92m" + code + "\033[0m"),
             ("", None),
             ("If you forget your password, this code", None),
             ("opens the vault. Write it on paper and", None),
             ("keep it safe. Never share it.", None),
             ("", None)]
    dv_ui.box(lines, title="Recovery", align="center")
    ask("Press Enter after you have saved the code...")


def do_unlock():
    vault = pick_vault()
    if not vault:
        return
    out = os.path.join(UNLOCK_ROOT, os.path.basename(vault))
    if os.path.exists(out):
        say("y", f"[i] This vault is already open at: {out}")
        say("y", "    Use 'Close unlocked vault' when you are done.")
        return
    say("c", f" Files will be restored to: {out}")
    pw = vault_password(vault)
    os.makedirs(UNLOCK_ROOT, exist_ok=True)
    unlock(vault, out, pw)
    say("g", "\n[+] Done. Vault is still kept safely.")
    mins = ask_autolock()
    if mins:
        dv_timer.start(vault, out, pw, minutes=mins)
        say("g", f"[+] Auto-lock on: locks itself in {dv_timer.fmt_left(mins * 60)} (your changes are saved first).")
    else:
        say("y", "[i] Auto-lock off. Close the vault from the menu when you are done.")


AUTOLOCK_TIMES = [5, 15, 30, 60, 120]


def ask_autolock():
    num = dv_ui.fg(dv_ui.PAL[2]) + dv_ui.BOLD
    print(f"\n {dv_ui.BOLD}\u23F1  Auto-lock after:{dv_ui.RST}")
    for i, m in enumerate(AUTOLOCK_TIMES, 1):
        label = f"{m} min" if m < 60 else f"{m // 60} hour" + ("s" if m > 60 else "")
        tag = f"  {dv_ui.DIM}(default){dv_ui.RST}" if m == 15 else ""
        print(f"  {num}[{i}]{dv_ui.RST} {label}{tag}")
    custom = len(AUTOLOCK_TIMES) + 1
    print(f"  {num}[{custom}]{dv_ui.RST} Custom minutes")
    print(f"  {dv_ui.fg(196) + dv_ui.BOLD}[0]{dv_ui.RST} Off")
    while True:
        a = ask(" Choose [2]: ")
        if a == "":
            return 15
        if a in ("0", "q"):
            return 0
        if a.isdigit() and 1 <= int(a) <= len(AUTOLOCK_TIMES):
            return AUTOLOCK_TIMES[int(a) - 1]
        if a == str(custom):
            while True:
                c = ask(" Minutes (1-1440, Enter = back): ")
                if c in ("", "q"):
                    break
                if c.isdigit() and 1 <= int(c) <= 1440:
                    return int(c)
                say("r", "[!] Type a number from 1 to 1440")
            continue
        say("r", f"[!] Choose 0 to {custom}")


def do_list():
    vault = pick_vault()
    if vault:
        list_vault(vault, vault_password(vault))


def parse_picks(text, n):
    """'1,3,5-7' -> [0, 2, 4, 5, 6]. None if anything is invalid."""
    out = []
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        a, dash, b = part.partition("-")
        if dash and a.isdigit() and b.isdigit() and 1 <= int(a) <= int(b) <= n:
            out += range(int(a) - 1, int(b))
        elif not dash and part.isdigit() and 1 <= int(part) <= n:
            out.append(int(part) - 1)
        else:
            return None
    return sorted(set(out)) or None


def do_find():
    vaults = list_vaults()
    if not vaults:
        say("y", f"[i] No vaults found in {VAULT_ROOT}")
        return
    opened = []
    for left in (2, 1, 0):
        pw = getpass.getpass("Password (searches every vault it opens): ").encode("utf-8")
        say("c", " Checking vaults ...")
        for v in vaults:
            path = os.path.join(VAULT_ROOT, v)
            try:
                opened.append((v, path, open_key_file(path, pw)))
            except VaultError:
                pass
        if opened:
            break
        say("r", "[X] This password opens none of your vaults"
            + (f" ({left} {'try' if left == 1 else 'tries'} left)" if left else ""))
    if not opened:
        raise VaultError("Wrong password 3 times. Cancelled.")
    say("g", f"[+] Searching {len(opened)} vault(s): " + ", ".join(v for v, _, _ in opened))
    files = [(v, path, m, e) for v, path, m in opened for e in read_index(path, m)["files"]]
    while True:
        q = ask("\n Part of file name (Enter = show all, q = back): ")
        if q.lower() == "q":
            return
        hits = [h for h in files if q.lower() in h[3]["path"].lower()]
        if hits:
            break
        say("y", f"[i] No file matches '{q}'. Try a shorter word.")
    shown = hits[:50]
    num = dv_ui.fg(dv_ui.PAL[2]) + dv_ui.BOLD
    nw = len(str(len(shown)))
    print()
    for i, (v, _, _, e) in enumerate(shown, 1):
        print(f" {num}{i:>{nw}}{dv_ui.RST}  {e['path']}  {dv_ui.DIM}{human(e['size'])}  [{v}]{dv_ui.RST}")
    if len(hits) > len(shown):
        say("y", f"   ... and {len(hits) - len(shown)} more. Type a longer word to narrow it down.")
    while True:
        c = ask(" Files to get (e.g. 1,3,5-7  a = all  Enter = cancel): ")
        if c == "":
            return
        idx = list(range(len(hits))) if c.lower() == "a" else parse_picks(c, len(shown))
        if idx is not None:
            break
        say("r", f"[!] Type numbers from 1 to {len(shown)}, like 2 or 1,4 or 3-6")
    chosen = [hits[i] for i in idx]
    say("c", f" Getting {len(chosen)} file(s), {human(sum(h[3]['size'] for h in chosen))} ...")
    got = []
    for v, path, m in opened:
        mine = [h[3] for h in chosen if h[0] == v]
        if mine:
            got += extract_entries(path, m, mine, os.path.join(EXTRACT_ROOT, v))
    say("g", f"\n[+] {len(got)} file(s) ready in: {EXTRACT_ROOT}")
    say("y", "    These copies are NOT encrypted. Delete them when you are done.")
    say("y", "    The vault itself was not changed.")


def do_verify():
    vault = pick_vault()
    if vault:
        bad = verify(vault, vault_password(vault))
        if bad == 0:
            say("g", "[+] All files intact")
        else:
            say("r", f"[X] {bad} file(s) damaged")


def open_vaults():
    if not os.path.isdir(UNLOCK_ROOT):
        return []
    names = set(list_vaults())
    return sorted(d for d in os.listdir(UNLOCK_ROOT)
                  if d in names and os.path.isdir(os.path.join(UNLOCK_ROOT, d)))


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def find_changes(folder, index):
    """Compare unlocked folder with vault index. Returns list of change descriptions."""
    known = {e["path"]: e for e in index["files"]}
    changes, seen = [], set()
    dirs = set()
    for root, dnames, fnames in os.walk(folder):
        for d in dnames:
            dirs.add(os.path.relpath(os.path.join(root, d), folder).replace(os.sep, "/"))
        for name in fnames:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, folder).replace(os.sep, "/")
            seen.add(rel)
            e = known.get(rel)
            if e is None:
                changes.append(f"new      {rel}")
            elif os.path.getsize(full) != e["size"] or file_sha256(full) != e["sha256"]:
                changes.append(f"changed  {rel}")
    for rel in known:
        if rel not in seen:
            changes.append(f"removed  {rel}")
    old_dirs = set(index["dirs"])
    for d in sorted(dirs - old_dirs):
        changes.append(f"new dir  {d}/")
    for d in sorted(old_dirs - dirs):
        changes.append(f"removed  {d}/")
    return changes


def do_close():
    opened = open_vaults()
    if not opened:
        say("g", "[+] No unlocked vaults. Everything is locked.")
        return
    if len(opened) == 1:
        name = opened[0]
    else:
        say("c", "\n Open vaults:")
        for i, v in enumerate(opened, 1):
            print(f"  {i:>3}. {v}")
        choice = ask("Choose number (q = cancel): ")
        if not (choice.isdigit() and 1 <= int(choice) <= len(opened)):
            return
        name = opened[int(choice) - 1]
    vault = os.path.join(VAULT_ROOT, name)
    folder = os.path.join(UNLOCK_ROOT, name)
    say("c", f" Closing: {name}")
    pw = vault_password(vault)
    deadline = dv_timer.cancel(name)
    if not os.path.isdir(folder):
        say("g", "[+] Auto-lock already closed this vault. Your changes were saved.")
        return
    index = read_index(vault, open_key_file(vault, pw))
    say("c", " Checking for changes ...")
    changes = find_changes(folder, index)
    if not changes:
        check_source_matches(folder, vault, pw)
        shutil.rmtree(folder)
        say("g", "[+] Closed. Nothing changed, vault is safe.")
        return
    say("y", f"\n {len(changes)} change(s) found:")
    for c in changes[:15]:
        print(f"    {c}")
    if len(changes) > 15:
        print(f"    ... and {len(changes) - 15} more")
    answer = ask("\nSave changes into vault and close? (Y/n): ").lower()
    if answer not in ("", "y", "yes"):
        say("y", "[i] Left open. Nothing was changed.")
        if deadline:
            dv_timer.start(vault, folder, pw, deadline=max(deadline, time.time() + 60))
            say("y", "    Auto-lock is still on.")
        return
    say("c", " Saving changes securely ...")
    update_vault(vault, folder, pw)
    check_source_matches(folder, vault, pw)
    shutil.rmtree(folder)
    say("g", "[+] Changes saved and vault closed.")


def do_password():
    vault = pick_vault()
    if not vault:
        return
    master = None
    for left in (2, 1, 0):
        cur = getpass.getpass("Current password (press Enter if forgotten): ")
        if not cur:
            break
        try:
            master = open_key_file(vault, cur.encode("utf-8"))
            break
        except VaultError:
            say("r", "[X] Wrong password" + (f" ({left} {'try' if left == 1 else 'tries'} left)" if left else ""))
    if master is None:
        if not has_recovery(vault):
            raise VaultError("This vault has no recovery code. Password cannot be reset.")
        for left in (2, 1, 0):
            try:
                master = open_with_recovery(vault, ask("Enter recovery code: "))
                say("g", "[+] Recovery code accepted.")
                break
            except VaultError as e:
                say("r", f"[X] {e}" + (f" ({left} {'try' if left == 1 else 'tries'} left)" if left else ""))
        if master is None:
            raise VaultError("Cancelled. Password not changed.")
    say("c", " Set a new password:")
    set_password(vault, master, ask_password(confirm=True))
    say("g", "[+] Password changed. Your files were not touched.")
    if dv_timer.cancel(os.path.basename(vault)):
        say("y", "[i] Auto-lock stopped for this vault (password changed). Close it from the menu when done.")
    if not has_recovery(vault):
        if ask("This vault has no recovery code. Create one now? (Y/n): ").lower() in ("", "y", "yes"):
            show_recovery(create_recovery(vault, master))


def do_decoy():
    vault = pick_vault()
    if not vault:
        return
    print()
    lines = [("", None),
             ("A decoy password opens FAKE files.", None),
             ("Give it if someone forces you to", None),
             ("open the vault. Your real files stay", None),
             ("hidden and nobody can prove they exist.", None),
             ("", None),
             ("Enter your REAL password first.", "\033[1;93m" + "Enter your REAL password first." + "\033[0m"),
             ("Never type the decoy password there.", "\033[1;93m" + "Never type the decoy password there." + "\033[0m"),
             ("", None)]
    dv_ui.box(lines, title="Decoy vault", align="center")
    real = vault_password(vault, "REAL password: ")
    index = read_index(vault, open_key_file(vault, real))
    if index.get("has_decoy"):
        if ask("This vault already has a decoy. Replace it? (y/N): ").lower() not in ("y", "yes"):
            return
    say("c", "\n Choose a folder with normal-looking files for the decoy:")
    folder = browse_folder()
    if not folder:
        return
    check_lockable(folder)
    size, count = folder_size(folder)
    say("c", f" Decoy files: {count}, Size: {human(size)}")
    total = sum(e["size"] for e in index["files"])
    if size * 5 < total:
        say("y", f" Tip: your real files are {human(total)}. A bigger decoy looks more believable.")
    say("c", " Set the DECOY password (different from the real one):")
    add_decoy(vault, real, ask_password(confirm=True), folder)
    say("g", "    Real password opens real files, decoy password opens decoy files.")
    say("y", "    The decoy folder itself was not deleted.")


def do_quick_add():
    vault = pick_vault()
    if not vault:
        return
    name = os.path.basename(vault)
    if name in open_vaults():
        raise VaultError(f"'{name}' is open right now. Close it first, then add files.")
    say("c", "\n Choose the folder to add into the vault:")
    folder = browse_folder()
    if not folder:
        return
    check_lockable(folder)
    size, count = folder_size(folder)
    if count == 0:
        say("y", "[i] Folder is empty. Nothing to add.")
        return
    say("c", f" Adding: {folder}\n Files: {count}, Size: {human(size)}")
    pw = vault_password(vault)
    added = quick_add(vault, pw, folder)
    print()
    answer = ask("Delete these originals from the phone? Type YES to delete, Enter to keep: ")
    if answer.strip() != "YES":
        say("g", "[+] Done. Originals kept.")
        return
    removed, kept = remove_added_originals(added)
    for root, _, _ in os.walk(folder, topdown=False):
        try:
            os.rmdir(root)
        except OSError:
            pass
    say("g", f"[+] {removed} original(s) deleted. They are safe in the vault.")
    for k in kept:
        say("y", f"[!] Kept (changed after adding): {k}")


def do_theme():
    current = dv_ui.saved_theme()
    print()
    dv_ui.box([("Pick your colours", None)], title="\U0001F3A8 Themes", align="center")
    print()
    names = list(dv_ui.THEMES) + ["Random"]
    num, rst = dv_ui.fg(dv_ui.PAL[2]) + dv_ui.BOLD, dv_ui.RST
    for i, name in enumerate(names, 1):
        if name == "Random":
            cols = [p[k] for k in (0, 5) for p in dv_ui.PALETTES]
            sample = "".join(dv_ui.fg(c) + "\u2588\u2588" for c in cols)
        else:
            sample = "".join(dv_ui.fg(c) + "\u2588\u2588" for c in dv_ui.THEMES[name])
        mark = f"  {dv_ui.fg(82)}\u2714 current{rst}" if name == current else ""
        print(f" {num}{i:>3}{rst}  {sample}{rst}  {name}{mark}")
    print()
    choice = ask(" Choose theme (Enter = keep): ")
    if choice.isdigit() and 1 <= int(choice) <= len(names):
        dv_ui.set_theme(names[int(choice) - 1])
        say("g", f"[+] Theme set: {names[int(choice) - 1]}")


def do_selftest():
    hook = dv_vault.PROGRESS
    dv_vault.PROGRESS = dv_vault._NoProgress()
    try:
        selftest()
    finally:
        dv_vault.PROGRESS = hook


def find_backups():
    found = []
    for d in (BACKUP_ROOT, os.path.join(STORAGE, "Download")):
        try:
            for f in os.listdir(d):
                if f.endswith(BACKUP_EXT):
                    full = os.path.join(d, f)
                    found.append((os.path.getmtime(full), full))
        except OSError:
            pass
    return [f for _, f in sorted(found, reverse=True)]


def do_backup():
    print()
    dv_ui.box([("Make a backup file, or restore one", None)],
              title="\U0001F4BE Backup", align="center")
    print()
    num, rst = dv_ui.fg(dv_ui.PAL[2]) + dv_ui.BOLD, dv_ui.RST
    print(f" {num}  1{rst}  \U0001F4E6 Create backup file")
    print(f" {num}  2{rst}  \U0001F504 Restore from backup file")
    print()
    choice = ask(" Choose (Enter = back): ")
    if choice == "1":
        vault = pick_vault()
        if not vault:
            return
        name = os.path.basename(vault)
        if name in open_vaults():
            say("y", "[!] This vault is open. The backup will NOT include unsaved changes.")
        out, n = export_backup(vault, BACKUP_ROOT)
        size = os.path.getsize(out)
        say("g", f"[+] Backup ready: {os.path.basename(out)} ({human(size)})")
        say("c", f"    Folder: {BACKUP_ROOT}")
        say("c", "    Copy this one file to a pendrive or PC. It stays encrypted.")
    elif choice == "2":
        files = find_backups()
        if not files:
            say("y", f"[i] No {BACKUP_EXT} files found.")
            say("y", f"    Copy your backup into {BACKUP_ROOT} or Download, then try again.")
            return
        print()
        for i, f in enumerate(files, 1):
            print(f" {num}{i:>3}{rst}  \U0001F4E6 {os.path.basename(f)}  {dv_ui.DIM}{human(os.path.getsize(f))}{rst}")
        print()
        pick = ask(" Choose backup (Enter = cancel): ")
        if not (pick.isdigit() and 1 <= int(pick) <= len(files)):
            return
        new = restore_backup(files[int(pick) - 1], VAULT_ROOT)
        say("g", f"[+] Restored as vault: {os.path.basename(new)}")
        say("c", "    Use 'Check vault health' with your password to confirm.")


MENU = [
    ("\U0001F512 Lock folder (keep original)", lambda: do_lock(False)),
    ("\U0001F510 Lock + delete original", lambda: do_lock(True)),
    ("\u2795 Quick add to vault", do_quick_add),
    ("\U0001F513 Unlock vault", do_unlock),
    ("\U0001F4E5 Close unlocked vault", do_close),
    ("\U0001F4C2 Show files in vault", do_list),
    ("\U0001F50E Find & get files", do_find),
    ("\U0001FA7A Check vault health", do_verify),
    ("\U0001F4BE Backup / restore", do_backup),
    ("\U0001F511 Change / reset password", do_password),
    ("\U0001F3AD Add decoy password", do_decoy),
    ("\U0001F3A8 Choose theme", do_theme),
    ("\U0001F9EA Run self-test", do_selftest),
]


def main():
    dv_ui.enable_styled_output()
    dv_vault.PROGRESS = dv_ui.BAR
    dv_ui.intro()
    if not storage_ok():
        return 1
    first = True
    while True:
        dv_ui.header()
        n = len(list_vaults())
        status = f"Storage OK  •  {n} vault{'s' if n != 1 else ''}"
        k = len(open_vaults())
        if k:
            status += f"  •  {k} open"
            lefts = [t for t in (dv_timer.time_left(v) for v in open_vaults()) if t is not None]
            if lefts:
                status += f"  •  auto-lock in {dv_timer.fmt_left(min(lefts))}"
        dv_ui.menu([label for label, _ in MENU], status, animate=first)
        first = False
        if k:
            close_no = [f for _, f in MENU].index(do_close) + 1
            say("y", f"   [!] {k} vault(s) unlocked. Use option {close_no} to close.")
        choice = ask(" Choose option: ")
        if choice in ("0", "q"):
            dv_ui.outro()
            return 0
        if not (choice.isdigit() and 1 <= int(choice) <= len(MENU)):
            say("r", "[!] Invalid choice")
            continue
        try:
            MENU[int(choice) - 1][1]()
        except VaultError as e:
            say("r", f"[X] {e}")
        except KeyboardInterrupt:
            say("y", "\n[!] Cancelled. Nothing was deleted.")
        pause()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print()
        sys.exit(130)
