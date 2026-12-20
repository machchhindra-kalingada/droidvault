#!/usr/bin/env python3
"""DroidVault folder vault v0.5
Locks a whole folder into an encrypted vault. File names, folder structure and
contents are all encrypted. Original folder is NEVER deleted by this version.

Usage:
  python dv_vault.py lock <folder> <vault_dir>     create vault from folder (then verifies it)
  python dv_vault.py unlock <vault_dir> <out_dir>  restore folder (out_dir must not exist)
  python dv_vault.py seal <folder> <vault_dir>     lock + verify + delete original (asks YES)
  python dv_vault.py list <vault_dir>              show files inside vault
  python dv_vault.py verify <vault_dir>            check every file in vault is intact
  python dv_vault.py selftest                      automatic test in a temp folder

Vault layout (format v2):
  vault.key   two key slots (Argon2id + AES-256-GCM). One opens with your
              password; the other is random or holds a decoy password.
  data/xx/<random>.dvb   encrypted files, encrypted indexes and random
              padding. All look the same.
Legacy v1 vaults (index.dvx) are still supported and upgraded on demand.
"""
import io
import os
import sys
import json
import time
import shutil
import struct
import hashlib
import secrets
import tempfile
import tarfile
import re

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag

from dv_core import (VaultError, derive_key, ask_password, _cleanup,
                     CHUNK, TAG, KDF_MEM, KDF_ITER, KDF_LANES, SALT_LEN)

KEY_MAGIC = b"DVKY"
BLOB_MAGIC = b"DVBL"
FMT_VERSION = 1
KEY_HDR_FMT = ">4sBIIB16s12s"
KEY_HDR_LEN = struct.calcsize(KEY_HDR_FMT)
WRAPPED_LEN = 32 + TAG
BLOB_HDR_FMT = ">4sB16s7sI"
BLOB_HDR_LEN = struct.calcsize(BLOB_HDR_FMT)
INDEX_ID = b"\x00" * 16
KEY_FILE = "vault.key"
INDEX_FILE = "index.dvx"
DATA_DIR = "data"


# ---------- helpers ----------

class _NoProgress:
    """Default progress hook (does nothing). The menu swaps in a live progress bar."""
    def start(self, total, label):
        pass

    def tick(self, n):
        pass

    def done(self):
        pass


PROGRESS = _NoProgress()


def fsync_write(path, data):
    tmp = path + ".part"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        _cleanup(tmp)
        raise


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def subkey(master, file_id):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=b"DroidVault blob v1" + file_id).derive(master)


def blob_path(vault, file_id):
    h = file_id.hex()
    return os.path.join(vault, DATA_DIR, h[:2], h + ".dvb")


def safe_relpath(rel):
    parts = rel.split("/")
    if rel.startswith("/") or any(p in ("", ".", "..") for p in parts):
        raise VaultError(f"Unsafe path in index: {rel!r}")
    return os.path.join(*parts)


# ---------- master key ----------

KEY2_VERSION = 2
KEY2_HDR_FMT = ">4sBIIB"
KEY2_HDR_LEN = struct.calcsize(KEY2_HDR_FMT)
SLOT_LEN = SALT_LEN + 12 + WRAPPED_LEN
NSLOTS = 2


def _key2_header():
    return struct.pack(KEY2_HDR_FMT, KEY_MAGIC, KEY2_VERSION, KDF_MEM, KDF_ITER, KDF_LANES)


def _make_slot(hdr, idx, password, master):
    salt = secrets.token_bytes(SALT_LEN)
    nonce = secrets.token_bytes(12)
    kek = derive_key(password, salt, KDF_MEM, KDF_ITER, KDF_LANES)
    return salt + nonce + AESGCM(kek).encrypt(nonce, master, hdr + bytes([idx]))


def create_key_file(vault, password, master=None):
    """New v2 key file. Password goes into a random slot; the other slot is random bytes.
    Returns (master, slot)."""
    master = master or secrets.token_bytes(32)
    slot = secrets.randbelow(NSLOTS)
    hdr = _key2_header()
    slots = [secrets.token_bytes(SLOT_LEN) for _ in range(NSLOTS)]
    slots[slot] = _make_slot(hdr, slot, password, master)
    fsync_write(os.path.join(vault, KEY_FILE), hdr + b"".join(slots))
    return master, slot


def write_slot(vault, slot, password, master):
    """Replace one slot of a v2 key file, keeping the other slot exactly as it is."""
    path = os.path.join(vault, KEY_FILE)
    with open(path, "rb") as f:
        data = f.read()
    if len(data) != KEY2_HDR_LEN + NSLOTS * SLOT_LEN:
        raise VaultError("vault.key is not a v2 key file")
    hdr = data[:KEY2_HDR_LEN]
    start = KEY2_HDR_LEN + slot * SLOT_LEN
    new = data[:start] + _make_slot(hdr, slot, password, master) + data[start + SLOT_LEN:]
    fsync_write(path, new)


def open_key_slot(vault, password):
    """Returns (master, slot). slot is None for legacy v1 key files."""
    path = os.path.join(vault, KEY_FILE)
    if not os.path.isfile(path):
        raise VaultError("Not a DroidVault vault (vault.key missing)")
    with open(path, "rb") as f:
        data = f.read()
    if len(data) == KEY_HDR_LEN + WRAPPED_LEN:
        hdr = data[:KEY_HDR_LEN]
        magic, ver, mem, iters, lanes, salt, nonce = struct.unpack(KEY_HDR_FMT, hdr)
        if magic != KEY_MAGIC or ver != FMT_VERSION:
            raise VaultError("vault.key is not a supported DroidVault key")
        if not (8 * lanes <= mem <= 1048576 and 1 <= iters <= 20 and 1 <= lanes <= 16):
            raise VaultError("vault.key has invalid parameters")
        kek = derive_key(password, salt, mem, iters, lanes)
        try:
            return AESGCM(kek).decrypt(nonce, data[KEY_HDR_LEN:], hdr), None
        except InvalidTag:
            raise VaultError("Wrong password")
    if len(data) != KEY2_HDR_LEN + NSLOTS * SLOT_LEN:
        raise VaultError("vault.key is damaged")
    hdr = data[:KEY2_HDR_LEN]
    magic, ver, mem, iters, lanes = struct.unpack(KEY2_HDR_FMT, hdr)
    if magic != KEY_MAGIC or ver != KEY2_VERSION:
        raise VaultError("vault.key is not a supported DroidVault key")
    if not (8 * lanes <= mem <= 1048576 and 1 <= iters <= 20 and 1 <= lanes <= 16):
        raise VaultError("vault.key has invalid parameters")
    for i in range(NSLOTS):
        s = data[KEY2_HDR_LEN + i * SLOT_LEN: KEY2_HDR_LEN + (i + 1) * SLOT_LEN]
        salt, nonce, ct = s[:SALT_LEN], s[SALT_LEN:SALT_LEN + 12], s[SALT_LEN + 12:]
        kek = derive_key(password, salt, mem, iters, lanes)
        try:
            return AESGCM(kek).decrypt(nonce, ct, hdr + bytes([i])), i
        except InvalidTag:
            continue
    raise VaultError("Wrong password")


def open_key_file(vault, password):
    return open_key_slot(vault, password)[0]


# ---------- blob stream encryption ----------

def blob_encrypt(master, file_id, fin, fout, track=True):
    """Encrypt stream fin -> fout. Returns (sha256_hex, size) of plaintext."""
    prefix = secrets.token_bytes(7)
    hdr = struct.pack(BLOB_HDR_FMT, BLOB_MAGIC, FMT_VERSION, file_id, prefix, CHUNK)
    aead = AESGCM(subkey(master, file_id))
    h = hashlib.sha256()
    size = 0
    fout.write(hdr)
    counter = 0
    cur = fin.read(CHUNK)
    while True:
        nxt = fin.read(CHUNK)
        last = len(nxt) == 0
        h.update(cur)
        size += len(cur)
        nonce = prefix + struct.pack(">IB", counter, 1 if last else 0)
        fout.write(aead.encrypt(nonce, cur, hdr))
        if track:
            PROGRESS.tick(len(cur))
        if last:
            break
        cur = nxt
        counter += 1
    return h.hexdigest(), size


def blob_decrypt(master, expected_id, fin, fout=None, track=True):
    """Decrypt stream fin -> fout (or just verify if fout is None). Returns (sha256_hex, size)."""
    hdr = fin.read(BLOB_HDR_LEN)
    if len(hdr) != BLOB_HDR_LEN:
        raise VaultError("Encrypted file is truncated")
    magic, ver, file_id, prefix, chunk = struct.unpack(BLOB_HDR_FMT, hdr)
    if magic != BLOB_MAGIC or ver != FMT_VERSION:
        raise VaultError("Encrypted file has unknown format")
    if file_id != expected_id:
        raise VaultError("Encrypted file was swapped or renamed")
    if not (4096 <= chunk <= 64 * 1024 * 1024):
        raise VaultError("Encrypted file has invalid chunk size")
    aead = AESGCM(subkey(master, file_id))
    h = hashlib.sha256()
    size = 0
    counter = 0
    cur = fin.read(chunk + TAG)
    if len(cur) == 0:
        raise VaultError("Encrypted file is truncated")
    while True:
        nxt = fin.read(chunk + TAG)
        last = len(nxt) == 0
        nonce = prefix + struct.pack(">IB", counter, 1 if last else 0)
        try:
            pt = aead.decrypt(nonce, cur, hdr)
        except InvalidTag:
            raise VaultError(f"Encrypted file corrupted or tampered (chunk {counter})")
        h.update(pt)
        size += len(pt)
        if fout is not None:
            fout.write(pt)
        if track:
            PROGRESS.tick(len(pt))
        if last:
            break
        cur = nxt
        counter += 1
    return h.hexdigest(), size


# ---------- index ----------

def index_id(master):
    return HKDF(algorithm=hashes.SHA256(), length=16, salt=None,
                info=b"DroidVault index v2").derive(master)


def write_index(vault, master, index):
    """v2: the index is stored as a normal-looking blob whose name only the master key knows."""
    raw = json.dumps(index, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    out = io.BytesIO()
    iid = index_id(master)
    blob_encrypt(master, iid, io.BytesIO(raw), out, track=False)
    bp = blob_path(vault, iid)
    os.makedirs(os.path.dirname(bp), exist_ok=True)
    fsync_write(bp, out.getvalue())


def read_index(vault, master):
    iid = index_id(master)
    path, expected = blob_path(vault, iid), iid
    if not os.path.isfile(path):
        path, expected = os.path.join(vault, INDEX_FILE), INDEX_ID
        if not os.path.isfile(path):
            raise VaultError("Vault index missing (vault incomplete or damaged)")
    out = io.BytesIO()
    with open(path, "rb") as f:
        try:
            blob_decrypt(master, expected, f, out, track=False)
        except VaultError as e:
            raise VaultError(f"Vault index damaged: {e}")
    index = json.loads(out.getvalue().decode("utf-8"))
    if index.get("version") != FMT_VERSION:
        raise VaultError("Unsupported vault index version")
    return index


# ---------- operations ----------

def scan_folder(folder):
    files, dirs, skipped = [], [], []
    for root, dnames, fnames in os.walk(folder, followlinks=False):
        dnames.sort()
        rel_root = os.path.relpath(root, folder)
        for d in dnames:
            full = os.path.join(root, d)
            rel = os.path.normpath(os.path.join(rel_root, d)).replace(os.sep, "/")
            if os.path.islink(full):
                skipped.append(rel)
            else:
                dirs.append(rel)
        for name in sorted(fnames):
            full = os.path.join(root, name)
            rel = os.path.normpath(os.path.join(rel_root, name)).replace(os.sep, "/")
            if os.path.islink(full) or not os.path.isfile(full):
                skipped.append(rel)
            else:
                files.append((rel, full))
    return files, dirs, skipped


def pick_only(folder, only):
    """Chosen file names inside `folder` -> scan_folder style list. Only real files."""
    files = []
    for name in only:
        full = os.path.join(folder, name)
        if "/" in name or name in (".", "..") or os.path.islink(full) or not os.path.isfile(full):
            raise VaultError(f"Not a normal file: {name}")
        files.append((name, full))
    return files


def lock(folder, vault, password, quiet=False, master=None, only=None):
    """Lock a folder. only: list of file names inside it, to lock just those files."""
    folder = os.path.abspath(folder)
    vault = os.path.abspath(vault)
    if not os.path.isdir(folder):
        raise VaultError(f"Folder not found: {folder}")
    if os.path.exists(vault):
        raise VaultError(f"Vault path already exists: {vault}")
    if only is None and (vault == folder or vault.startswith(folder + os.sep)):
        raise VaultError("Vault cannot be created inside the folder being locked")
    if only is not None:
        files, dirs, skipped = pick_only(folder, only), [], []
    else:
        files, dirs, skipped = scan_folder(folder)
    total = sum(os.path.getsize(full) for _, full in files)
    log = (lambda *a: None) if quiet else print
    log(f"[*] {len(files)} files, {len(dirs)} folders, {human(total)}")
    os.makedirs(os.path.join(vault, DATA_DIR))
    try:
        return _lock_into(folder, vault, password, files, dirs, skipped, log, master)
    except BaseException:
        shutil.rmtree(vault, ignore_errors=True)
        raise


def _lock_into(folder, vault, password, files, dirs, skipped, log, master=None):
    master, slot = create_key_file(vault, password, master)
    entries = []
    t = time.time()
    PROGRESS.start(sum(os.path.getsize(full) for _, full in files), "Encrypting")
    try:
        _encrypt_files(vault, master, files, entries, log)
    finally:
        PROGRESS.done()
    _finish_lock(vault, master, slot, entries, dirs, skipped, log, t)
    return len(files)


def _encrypt_files(vault, master, files, entries, log):
    for i, (rel, full) in enumerate(files, 1):
        fid = secrets.token_bytes(16)
        bp = blob_path(vault, fid)
        os.makedirs(os.path.dirname(bp), exist_ok=True)
        tmp = bp + ".part"
        try:
            with open(full, "rb") as fi, open(tmp, "wb") as fo:
                digest, size = blob_encrypt(master, fid, fi, fo)
                fo.flush()
                os.fsync(fo.fileno())
            os.replace(tmp, bp)
        except BaseException:
            _cleanup(tmp)
            raise
        entries.append({"id": fid.hex(), "path": rel, "size": size,
                        "sha256": digest, "mtime": int(os.path.getmtime(full))})
        log(f"    [{i}/{len(files)}] locked {rel} ({human(size)})")


def _finish_lock(vault, master, slot, entries, dirs, skipped, log, t):
    write_index(vault, master, {"version": FMT_VERSION, "created": int(time.time()),
                                "files": entries, "dirs": dirs, "key_slot": slot})
    add_padding(vault)
    log(f"[+] Encrypted in {time.time() - t:.1f}s")
    for s in skipped:
        log(f"[!] Skipped (link/special file): {s}")
    log("[*] Verifying vault ...")
    bad = verify(vault, None, master=master, quiet=True)
    if bad:
        raise VaultError(f"Verification FAILED for {bad} file(s). Original folder untouched.")
    log("[+] Verification passed. Original folder was NOT deleted.")


def verify(vault, password, master=None, quiet=False, silent=False):
    vault = os.path.abspath(vault)
    if master is None:
        master = open_key_file(vault, password)
    index = read_index(vault, master)
    bad = 0
    PROGRESS.start(sum(e["size"] for e in index["files"]), "Checking")
    try:
        bad = _verify_entries(vault, master, index, quiet, silent)
    finally:
        PROGRESS.done()
    return bad


def _verify_entries(vault, master, index, quiet, silent):
    bad = 0
    for e in index["files"]:
        fid = bytes.fromhex(e["id"])
        try:
            with open(blob_path(vault, fid), "rb") as f:
                digest, size = blob_decrypt(master, fid, f)
            ok = digest == e["sha256"] and size == e["size"]
            err = "" if ok else "content mismatch"
        except (OSError, VaultError) as ex:
            ok, err = False, str(ex)
        if not ok:
            bad += 1
            if not silent:
                print(f"    FAIL {e['path']}: {err}")
        elif not quiet:
            print(f"    OK   {e['path']}")
    return bad


def list_vault(vault, password):
    master = open_key_file(os.path.abspath(vault), password)
    index = read_index(os.path.abspath(vault), master)
    for d in index["dirs"]:
        print(f"    [DIR]  {d}/")
    for e in index["files"]:
        print(f"    {human(e['size']):>9}  {e['path']}")
    total = sum(e["size"] for e in index["files"])
    print(f"[*] {len(index['files'])} files, {len(index['dirs'])} folders, {human(total)}")


MEDIA_MARKER = ".nomedia"   # tells Android's Gallery to skip a folder


def unlock(vault, out_dir, password, quiet=False, hide_media=False):
    vault = os.path.abspath(vault)
    out_dir = os.path.abspath(out_dir)
    if os.path.exists(out_dir):
        raise VaultError(f"Output folder already exists: {out_dir}")
    master = open_key_file(vault, password)
    index = read_index(vault, master)
    log = (lambda *a: None) if quiet else print
    os.makedirs(out_dir)
    if hide_media:   # before any file is written, so Gallery never indexes them
        open(os.path.join(out_dir, MEDIA_MARKER), "wb").close()
    for d in index["dirs"]:
        os.makedirs(os.path.join(out_dir, safe_relpath(d)), exist_ok=True)
    n = len(index["files"])
    PROGRESS.start(sum(e["size"] for e in index["files"]), "Decrypting")
    try:
        _decrypt_entries(vault, master, index, out_dir, log)
    finally:
        PROGRESS.done()
    log(f"[+] Restored {n} files to {out_dir}. Vault was NOT deleted.")
    return n


def _decrypt_entries(vault, master, index, out_dir, log):
    n = len(index["files"])
    for i, e in enumerate(index["files"], 1):
        fid = bytes.fromhex(e["id"])
        dst = os.path.join(out_dir, safe_relpath(e["path"]))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = dst + ".part"
        try:
            with open(blob_path(vault, fid), "rb") as fi, open(tmp, "wb") as fo:
                digest, size = blob_decrypt(master, fid, fi, fo)
                fo.flush()
                os.fsync(fo.fileno())
            if digest != e["sha256"] or size != e["size"]:
                raise VaultError(f"Content mismatch: {e['path']}")
            os.replace(tmp, dst)
        except BaseException:
            _cleanup(tmp)
            raise
        try:
            os.utime(dst, (e["mtime"], e["mtime"]))
        except OSError:
            pass
        log(f"    [{i}/{n}] unlocked {e['path']}")


def extract_entries(vault, master, entries, out_dir, log=print):
    """Decrypt only the chosen index entries into out_dir (their folders are kept).
    Existing files are never overwritten: 'a.jpg' becomes 'a (2).jpg'. Returns written paths."""
    vault = os.path.abspath(vault)
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    taken = set()
    for root, _, files in os.walk(out_dir):
        for f in files:
            taken.add(os.path.relpath(os.path.join(root, f), out_dir).replace(os.sep, "/"))
    plan = []
    for e in entries:
        rel = _free_path(e["path"], taken)
        taken.add(rel)
        plan.append(dict(e, path=rel))
    PROGRESS.start(sum(e["size"] for e in plan), "Decrypting")
    try:
        _decrypt_entries(vault, master, {"files": plan}, out_dir, log)
    finally:
        PROGRESS.done()
    return [os.path.join(out_dir, safe_relpath(e["path"])) for e in plan]


# ---------- recovery code & password change ----------

RECOVERY_FILE = "recovery.key"
RK_MAGIC = b"DVRK"
RK_HDR_FMT = ">4sB16s12s"
RK_HDR_LEN = struct.calcsize(RK_HDR_FMT)
B32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # Crockford base32 (no I, L, O, U)


def _code_key(code_bytes, salt):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                info=b"DroidVault recovery v1").derive(code_bytes)


def format_code(raw):
    n = int.from_bytes(raw, "big")
    chars = "".join(B32[(n >> (5 * i)) & 31] for i in reversed(range(32)))
    return "-".join(chars[i:i + 4] for i in range(0, 32, 4))


def parse_code(text):
    t = text.upper().replace("-", "").replace(" ", "")
    t = t.replace("O", "0").replace("I", "1").replace("L", "1")
    if len(t) != 32 or any(c not in B32 for c in t):
        raise VaultError("Recovery code format is wrong (need 32 characters)")
    n = 0
    for c in t:
        n = (n << 5) | B32.index(c)
    return n.to_bytes(20, "big")


def has_recovery(vault):
    return os.path.isfile(os.path.join(vault, RECOVERY_FILE))


def create_recovery(vault, master):
    """Create (or replace) recovery.key. Returns the code to show the user once."""
    raw = secrets.token_bytes(20)
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    hdr = struct.pack(RK_HDR_FMT, RK_MAGIC, FMT_VERSION, salt, nonce)
    blob = AESGCM(_code_key(raw, salt)).encrypt(nonce, master, hdr)
    fsync_write(os.path.join(vault, RECOVERY_FILE), hdr + blob)
    return format_code(raw)


def open_with_recovery(vault, code_text):
    path = os.path.join(vault, RECOVERY_FILE)
    if not os.path.isfile(path):
        raise VaultError("This vault has no recovery code")
    raw = parse_code(code_text)
    with open(path, "rb") as f:
        data = f.read()
    if len(data) != RK_HDR_LEN + WRAPPED_LEN:
        raise VaultError("recovery.key is damaged")
    hdr = data[:RK_HDR_LEN]
    magic, ver, salt, nonce = struct.unpack(RK_HDR_FMT, hdr)
    if magic != RK_MAGIC or ver != FMT_VERSION:
        raise VaultError("recovery.key is not supported")
    try:
        return AESGCM(_code_key(raw, salt)).decrypt(nonce, data[RK_HDR_LEN:], hdr)
    except InvalidTag:
        raise VaultError("Wrong recovery code")


def set_password(vault, master, new_password):
    """Re-wrap the same master key with a new password. Files and the other key slot are not touched."""
    index = read_index(vault, master)
    if "key_slot" not in index:
        upgrade_to_v2(vault, master, new_password)
    else:
        write_slot(vault, index["key_slot"], new_password, master)
    if open_key_file(vault, new_password) != master:
        raise VaultError("Password change verification failed")


# ---------- format v2: padding, upgrade, update, decoy ----------

def add_padding(vault, count=None):
    """Random blobs that belong to no index. Every vault has them, so unexplained
    blobs never prove that a hidden (decoy) vault exists."""
    count = count if count is not None else 1 + secrets.randbelow(3)
    for _ in range(count):
        fid = secrets.token_bytes(16)
        size = 32 * 1024 + secrets.randbelow(1024 * 1024)
        bp = blob_path(vault, fid)
        os.makedirs(os.path.dirname(bp), exist_ok=True)
        out = io.BytesIO()
        blob_encrypt(secrets.token_bytes(32), fid, io.BytesIO(os.urandom(size)), out, track=False)
        fsync_write(bp, out.getvalue())


def upgrade_to_v2(vault, master, password):
    """Convert a legacy v1 vault in place. Files are not re-encrypted."""
    index = read_index(vault, master)
    slot = secrets.randbelow(NSLOTS)
    index["key_slot"] = slot
    write_index(vault, master, index)
    hdr = _key2_header()
    slots = [secrets.token_bytes(SLOT_LEN) for _ in range(NSLOTS)]
    slots[slot] = _make_slot(hdr, slot, password, master)
    fsync_write(os.path.join(vault, KEY_FILE), hdr + b"".join(slots))
    _cleanup(os.path.join(vault, INDEX_FILE))
    add_padding(vault)


def _encrypt_into(vault, master, full):
    fid = secrets.token_bytes(16)
    bp = blob_path(vault, fid)
    os.makedirs(os.path.dirname(bp), exist_ok=True)
    tmp = bp + ".part"
    try:
        with open(full, "rb") as fi, open(tmp, "wb") as fo:
            digest, size = blob_encrypt(master, fid, fi, fo)
            fo.flush()
            os.fsync(fo.fileno())
        os.replace(tmp, bp)
    except BaseException:
        _cleanup(tmp)
        raise
    return fid, digest, size


def stat_key(path):
    """(size, mtime in ns): if this is unchanged, a file's earlier hash is still valid."""
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


def update_vault(vault, folder, password, cache=None, final_verify=True):
    """Save changes from an unlocked folder into the SAME vault, in place.
    Only this password's files change; other slots and padding are untouched.
    cache: {path: (size, mtime_ns, sha256)} from an earlier pass, so unchanged files are not
    read again; files encrypted here are added to it. final_verify=False only when the caller
    runs check_source_matches next (it verifies every file again)."""
    vault = os.path.abspath(vault)
    folder = os.path.abspath(folder)
    master, slot = open_key_slot(vault, password)
    if slot is None:
        upgrade_to_v2(vault, master, password)
        master, slot = open_key_slot(vault, password)
    old = read_index(vault, master)
    known = {e["path"]: e for e in old["files"]}
    files, dirs, _ = scan_folder(folder)
    files = [(rel, full) for rel, full in files if rel != MEDIA_MARKER or rel in known]
    entries, new_ids, new_size = [], [], 0
    PROGRESS.start(sum(os.path.getsize(full) for _, full in files), "Saving")
    try:
        for rel, full in files:
            e = known.get(rel)
            key = stat_key(full)
            if e and key[0] == e["size"]:
                c = cache.get(rel) if cache is not None else None
                if c and c[:2] == key:
                    digest = c[2]
                    PROGRESS.tick(key[0])
                else:
                    h = hashlib.sha256()
                    with open(full, "rb") as f:
                        for block in iter(lambda: f.read(CHUNK), b""):
                            h.update(block)
                            PROGRESS.tick(len(block))
                    digest = h.hexdigest()
                if digest == e["sha256"]:
                    entries.append(e)
                    continue
            fid, digest, size = _encrypt_into(vault, master, full)
            if cache is not None:
                cache[rel] = (key[0], key[1], digest)
            new_ids.append(fid)
            new_size += size
            entries.append({"id": fid.hex(), "path": rel, "size": size,
                            "sha256": digest, "mtime": int(os.path.getmtime(full))})
    finally:
        PROGRESS.done()
    PROGRESS.start(new_size, "Checking")
    try:
        for fid in new_ids:
            with open(blob_path(vault, fid), "rb") as f:
                blob_decrypt(master, fid, f)
    finally:
        PROGRESS.done()
    index = dict(old)
    index.update({"files": entries, "dirs": dirs, "key_slot": slot})
    write_index(vault, master, index)
    keep = {e["id"] for e in entries}
    for e in old["files"]:
        if e["id"] not in keep:
            _cleanup(blob_path(vault, bytes.fromhex(e["id"])))
    if final_verify and verify(vault, None, master=master, quiet=True, silent=True) != 0:
        raise VaultError("Verification failed after update")
    return len(entries)


def add_decoy(vault, real_password, decoy_password, decoy_folder, quiet=False):
    """Put a decoy (fake) set of files behind a second password in the free key slot."""
    vault = os.path.abspath(vault)
    log = (lambda *a: None) if quiet else print
    master, rslot = open_key_slot(vault, real_password)
    if rslot is None:
        log("[*] Upgrading vault to format v2 ...")
        upgrade_to_v2(vault, master, real_password)
        master, rslot = open_key_slot(vault, real_password)
    if decoy_password == real_password:
        raise VaultError("Decoy password must be different from the real password")
    try:
        _, s = open_key_slot(vault, decoy_password)
        if s == rslot:
            raise VaultError("Decoy password must be different from the real password")
    except VaultError as e:
        if "different" in str(e):
            raise
    dslot = 1 - rslot
    dmaster = secrets.token_bytes(32)
    files, dirs, _ = scan_folder(decoy_folder)
    if not files:
        raise VaultError("Decoy folder is empty. Put some normal-looking files in it.")
    entries = []
    for i, (rel, full) in enumerate(files, 1):
        fid, digest, size = _encrypt_into(vault, dmaster, full)
        entries.append({"id": fid.hex(), "path": rel, "size": size,
                        "sha256": digest, "mtime": int(os.path.getmtime(full))})
        log(f"    [{i}/{len(files)}] decoy {rel} ({human(size)})")
    write_index(vault, dmaster, {"version": FMT_VERSION, "created": int(time.time()),
                                 "files": entries, "dirs": dirs, "key_slot": dslot})
    if verify(vault, None, master=dmaster, quiet=True, silent=True) != 0:
        raise VaultError("Decoy verification failed. Real vault untouched.")
    write_slot(vault, dslot, decoy_password, dmaster)
    if open_key_file(vault, decoy_password) != dmaster or open_key_file(vault, real_password) != master:
        raise VaultError("Decoy password check failed")
    real_index = read_index(vault, master)
    real_index["has_decoy"] = True
    write_index(vault, master, real_index)
    log("[+] Decoy ready. Real files are untouched.")
    return len(entries)


def _free_path(rel, taken):
    """'a/b.jpg' -> 'a/b (2).jpg' if the name is already used in the vault."""
    if rel not in taken:
        return rel
    head, _, name = rel.rpartition("/")
    stem, dot, ext = name.rpartition(".")
    if not stem:
        stem, dot, ext = name, "", ""
    n = 2
    while True:
        cand = f"{stem} ({n}){dot}{ext}"
        full = f"{head}/{cand}" if head else cand
        if full not in taken:
            return full
        n += 1


def quick_add(vault, password, folder, quiet=False, only=None, base=None):
    """Add all files of `folder` into the vault under '<folder name>/...' without unlocking it.
    Returns list of (source_path, entry) for every added file."""
    vault = os.path.abspath(vault)
    folder = os.path.abspath(folder)
    log = (lambda *a: None) if quiet else print
    master, slot = open_key_slot(vault, password)
    if slot is None:
        upgrade_to_v2(vault, master, password)
        master, slot = open_key_slot(vault, password)
    index = read_index(vault, master)
    if only is not None:
        files, dirs = pick_only(folder, only), []
    else:
        files, dirs, _ = scan_folder(folder)
    if not files:
        raise VaultError("Folder is empty. Nothing to add.")
    base = base or os.path.basename(folder.rstrip("/")) or "added"
    taken = {e["path"] for e in index["files"]}
    by_hash = {e["sha256"]: e for e in index["files"]}
    added, dups = [], []
    PROGRESS.start(sum(os.path.getsize(full) for _, full in files), "Adding")
    try:
        _quick_add_files(vault, master, files, base, taken, by_hash, added, dups, log)
    finally:
        PROGRESS.done()
    return _quick_add_finish(vault, master, index, base, dirs, slot, added, dups, log)


def _quick_add_files(vault, master, files, base, taken, by_hash, added, dups, log):
    for i, (rel, full) in enumerate(files, 1):
        h = hashlib.sha256()
        with open(full, "rb") as f:
            for block in iter(lambda: f.read(CHUNK), b""):
                h.update(block)
        same = by_hash.get(h.hexdigest())
        if same and same["size"] == os.path.getsize(full):
            PROGRESS.tick(same["size"])
            dups.append((full, same))
            log(f"    [{i}/{len(files)}] already in vault: {rel}")
            continue
        dest = _free_path(f"{base}/{rel}", taken)
        taken.add(dest)
        fid, digest, size = _encrypt_into(vault, master, full)
        with open(blob_path(vault, fid), "rb") as f:
            check, _ = blob_decrypt(master, fid, f, track=False)
        if check != digest:
            raise VaultError(f"Verification failed for {rel}. Vault not changed.")
        entry = {"id": fid.hex(), "path": dest, "size": size,
                 "sha256": digest, "mtime": int(os.path.getmtime(full))}
        added.append((full, entry))
        by_hash[digest] = entry
        log(f"    [{i}/{len(files)}] added {dest} ({human(size)})")


def _quick_add_finish(vault, master, index, base, dirs, slot, added, dups, log):
    if not added:
        log(f"[i] All {len(dups)} file(s) are already in the vault. Nothing new added.")
        return dups
    new_dirs = set(index["dirs"]) | {base} | {f"{base}/{d}" for d in dirs}
    for _, e in added:
        parts = e["path"].split("/")[:-1]
        for k in range(1, len(parts) + 1):
            new_dirs.add("/".join(parts[:k]))
    index["files"] = index["files"] + [e for _, e in added]
    index["dirs"] = sorted(new_dirs)
    index["key_slot"] = slot
    write_index(vault, master, index)
    if verify(vault, None, master=master, quiet=True, silent=True) != 0:
        raise VaultError("Vault verification failed after adding")
    log(f"[+] Added {len(added)} file(s) into the vault.")
    if dups:
        log(f"[i] Skipped {len(dups)} file(s) already in the vault.")
    return added + dups


def remove_added_originals(added):
    """Delete source files that were added, only if they are unchanged since adding."""
    removed, kept = 0, []
    for full, e in added:
        try:
            h = hashlib.sha256()
            with open(full, "rb") as f:
                for block in iter(lambda: f.read(CHUNK), b""):
                    h.update(block)
            if os.path.getsize(full) == e["size"] and h.hexdigest() == e["sha256"]:
                os.remove(full)
                removed += 1
            else:
                kept.append(full)
        except OSError:
            kept.append(full)
    return removed, kept


# ---------- backup file (for pendrive / PC / anywhere) ----------

BACKUP_EXT = ".dvbak"
BACKUP_MANIFEST = "droidvault_backup.json"


class _HashReader:
    """File wrapper that hashes and counts bytes while tarfile reads it."""
    def __init__(self, f):
        self.f, self.h = f, hashlib.sha256()

    def read(self, n=-1):
        b = self.f.read(n)
        self.h.update(b)
        PROGRESS.tick(len(b))
        return b


def export_backup(vault, dest_dir):
    """Pack an (already encrypted) vault into one .dvbak file. No password needed."""
    vault = os.path.abspath(vault)
    if not os.path.isfile(os.path.join(vault, KEY_FILE)):
        raise VaultError("Not a DroidVault vault")
    name = os.path.basename(vault)
    os.makedirs(dest_dir, exist_ok=True)
    out = os.path.join(dest_dir, f"{name}_{time.strftime('%Y%m%d-%H%M')}{BACKUP_EXT}")
    n = 2
    while os.path.exists(out):
        out = os.path.join(dest_dir, f"{name}_{time.strftime('%Y%m%d-%H%M')}_{n}{BACKUP_EXT}")
        n += 1
    files = []
    for root, _, fnames in os.walk(vault):
        for fn in sorted(fnames):
            if fn.endswith(".part"):
                continue
            full = os.path.join(root, fn)
            files.append((os.path.relpath(full, vault).replace(os.sep, "/"), full))
    tmp = out + ".part"
    hashes = {}
    PROGRESS.start(sum(os.path.getsize(f) for _, f in files), "Packing")
    try:
        with tarfile.open(tmp, "w", format=tarfile.PAX_FORMAT) as tar:
            for rel, full in files:
                info = tar.gettarinfo(full, arcname=f"{name}/{rel}")
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                with open(full, "rb") as f:
                    hr = _HashReader(f)
                    tar.addfile(info, hr)
                hashes[rel] = hr.h.hexdigest()
            meta = json.dumps({"format": "droidvault-backup-1", "vault": name,
                               "created": int(time.time()), "files": hashes}).encode()
            info = tarfile.TarInfo(BACKUP_MANIFEST)
            info.size, info.mtime = len(meta), int(time.time())
            tar.addfile(info, io.BytesIO(meta))
        with open(tmp, "rb+") as f:
            os.fsync(f.fileno())
        os.replace(tmp, out)
    except BaseException:
        _cleanup(tmp)
        raise
    finally:
        PROGRESS.done()
    return out, len(files)


def restore_backup(path, vault_root):
    """Unpack a .dvbak into vault_root after checking every file. Returns the new vault path."""
    path = os.path.abspath(path)
    try:
        tar = tarfile.open(path, "r")
    except (tarfile.TarError, OSError) as e:
        raise VaultError(f"Not a DroidVault backup file: {e}")
    with tar:
        try:
            meta = json.loads(tar.extractfile(BACKUP_MANIFEST).read().decode())
        except (KeyError, AttributeError, ValueError, tarfile.TarError):
            raise VaultError("Backup file is damaged (manifest missing)")
        if meta.get("format") != "droidvault-backup-1":
            raise VaultError("Unsupported backup format")
        name = re.sub(r"[^\w\-. ]", "_", meta.get("vault", "restored")).strip(". ") or "restored"
        expected = meta.get("files", {})
        os.makedirs(vault_root, exist_ok=True)
        work = tempfile.mkdtemp(prefix=".restore_", dir=vault_root)
        try:
            members = [m for m in tar.getmembers() if m.name != BACKUP_MANIFEST]
            PROGRESS.start(sum(m.size for m in members), "Restoring")
            try:
                seen = set()
                for m in members:
                    if not m.isfile() or not m.name.startswith(name + "/"):
                        raise VaultError(f"Unexpected item in backup: {m.name}")
                    rel = m.name[len(name) + 1:]
                    dst = os.path.join(work, safe_relpath(rel))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    h = hashlib.sha256()
                    src = tar.extractfile(m)
                    with open(dst, "wb") as fo:
                        for block in iter(lambda: src.read(CHUNK), b""):
                            h.update(block)
                            fo.write(block)
                            PROGRESS.tick(len(block))
                    if expected.get(rel) != h.hexdigest():
                        raise VaultError(f"Backup file is damaged ({rel})")
                    seen.add(rel)
                if seen != set(expected):
                    raise VaultError("Backup file is incomplete")
                if KEY_FILE not in seen:
                    raise VaultError("Backup has no vault.key")
            finally:
                PROGRESS.done()
            final = os.path.join(vault_root, name)
            n = 2
            while os.path.exists(final):
                final = os.path.join(vault_root, f"{name}_restored{'' if n == 2 else n - 1}")
                n += 1
            os.replace(work, final)
            return final
        except tarfile.TarError as e:
            shutil.rmtree(work, ignore_errors=True)
            raise VaultError(f"Backup file is damaged: {e}")
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)
            raise


# ---------- safe removal of original ----------

def check_source_matches(folder, vault, password, cache=None):
    """Re-open vault from disk and confirm every indexed file still matches the source.
    cache: hashes from earlier in this close; a file is read again only if it changed since."""
    master = open_key_file(vault, password)
    index = read_index(vault, master)
    if verify(vault, None, master=master, quiet=True) != 0:
        raise VaultError("Vault verification failed. Original NOT deleted.")
    PROGRESS.start(sum(e["size"] for e in index["files"]), "Comparing")
    try:
        for e in index["files"]:
            src = os.path.join(folder, safe_relpath(e["path"]))
            if not os.path.isfile(src) or os.path.getsize(src) != e["size"]:
                raise VaultError(f"Source changed during lock: {e['path']}. Original NOT deleted.")
            c = cache.get(e["path"]) if cache is not None else None
            if c and c[:2] == stat_key(src) and c[2] == e["sha256"]:
                PROGRESS.tick(e["size"])
                continue
            h = hashlib.sha256()
            with open(src, "rb") as f:
                for block in iter(lambda: f.read(CHUNK), b""):
                    h.update(block)
                    PROGRESS.tick(len(block))
            if h.hexdigest() != e["sha256"]:
                raise VaultError(f"Source changed during lock: {e['path']}. Original NOT deleted.")
    finally:
        PROGRESS.done()
    return index


def remove_original(folder, vault, password, confirm=None, quiet=False, only=None):
    folder = os.path.abspath(folder)
    vault = os.path.abspath(vault)
    log = (lambda *a: None) if quiet else print
    log("[*] Independent re-check: vault from disk vs original files ...")
    index = check_source_matches(folder, vault, password)
    total = sum(e["size"] for e in index["files"])
    log(f"[+] All {len(index['files'])} files ({human(total)}) safely inside vault.")
    if only is None:
        log(f"[!] About to DELETE original folder: {folder}")
    else:
        log(f"[!] About to DELETE only these {len(index['files'])} file(s) from {folder}:")
        for e in index["files"][:10]:
            log(f"    {e['path']}")
    log("[!] Note: deleted files on flash storage may be recoverable with special tools.")
    if confirm is None:
        answer = input("Type YES (capital) to delete original, anything else to keep it: ")
        ok = answer.strip() == "YES"
    else:
        ok = confirm()
    if not ok:
        log("[i] Kept original folder. Vault is ready.")
        return False
    for e in index["files"]:
        os.remove(os.path.join(folder, safe_relpath(e["path"])))
    if only is not None:        # single files: the folder and everything else stay as they are
        log(f"[+] {len(index['files'])} original file(s) removed. Use 'unlock' to restore them.")
        return True
    kept = []
    for root, dnames, fnames in os.walk(folder, topdown=False):
        for name in fnames:
            kept.append(os.path.relpath(os.path.join(root, name), folder))
        try:
            os.rmdir(root)
        except OSError:
            pass
    if kept:
        log(f"[!] {len(kept)} item(s) were not in the vault and were KEPT:")
        for k in kept:
            log(f"    {k}")
    log("[+] Original removed. Use 'unlock' to restore it.")
    return True


def seal(folder, vault, password, confirm=None, quiet=False, only=None):
    lock(folder, vault, password, quiet=quiet, only=only)
    return remove_original(folder, vault, password, confirm=confirm, quiet=quiet, only=only)


# ---------- self-test ----------

def tree_hashes(root):
    result = {}
    for dirpath, dnames, fnames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        if rel_dir != ".":
            result[rel_dir.replace(os.sep, "/") + "/"] = "DIR"
        for name in fnames:
            p = os.path.join(dirpath, name)
            with open(p, "rb") as f:
                result[os.path.relpath(p, root).replace(os.sep, "/")] = hashlib.sha256(f.read()).hexdigest()
    return result


def expect_fail(fn):
    try:
        fn()
        return False
    except VaultError:
        return True


def selftest():
    work = tempfile.mkdtemp(prefix="dvvault_test_", dir=os.path.expanduser("~"))
    src = os.path.join(work, "src")
    pw = secrets.token_urlsafe(16).encode()
    results = []
    try:
        os.makedirs(os.path.join(src, "Photos", "2026"))
        os.makedirs(os.path.join(src, "रिकामा फोल्डर"))
        with open(os.path.join(src, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("DroidVault test नमस्कार\n")
        open(os.path.join(src, "empty.dat"), "wb").close()
        with open(os.path.join(src, "Photos", "2026", "video.mp4"), "wb") as f:
            f.write(os.urandom(3 * CHUNK + 12345))
        with open(os.path.join(src, "Photos", "माझा फोटो.jpg"), "wb") as f:
            f.write(os.urandom(200000))

        v1 = os.path.join(work, "vault1")
        lock(src, v1, pw, quiet=True)
        names = []
        for dp, _, fn in os.walk(v1):
            names += fn
        results.append(("File names hidden in vault",
                        not any(x in n for n in names for x in ("notes", "video", "फोटो"))))

        out = os.path.join(work, "out")
        unlock(v1, out, pw, quiet=True)
        results.append(("Full folder restored exactly", tree_hashes(src) == tree_hashes(out)))
        results.append(("Wrong password rejected",
                        expect_fail(lambda: unlock(v1, os.path.join(work, "o2"), b"wrong-pass-123", quiet=True))
                        and not os.path.exists(os.path.join(work, "o2"))))

        m1 = open_key_file(v1, pw)
        pick = [e for e in read_index(v1, m1)["files"] if e["path"].endswith(".jpg")]
        ex = os.path.join(work, "ex")
        os.makedirs(os.path.join(ex, "Photos"))
        with open(os.path.join(ex, "Photos", "माझा फोटो.jpg"), "wb") as f:
            f.write(b"keep me")
        got = extract_entries(v1, m1, pick, ex, log=lambda *a: None)
        with open(os.path.join(src, "Photos", "माझा फोटो.jpg"), "rb") as f:
            want = f.read()
        with open(got[0], "rb") as f:
            same = f.read() == want
        with open(os.path.join(ex, "Photos", "माझा फोटो.jpg"), "rb") as f:
            kept = f.read() == b"keep me"
        results.append(("Single file extract, never overwrites",
                        len(got) == 1 and got[0].endswith("माझा फोटो (2).jpg") and same and kept
                        and not os.path.exists(os.path.join(ex, "notes.txt"))))

        hm = os.path.join(work, "hm")
        unlock(v1, hm, pw, quiet=True, hide_media=True)
        marked = os.path.isfile(os.path.join(hm, MEDIA_MARKER))
        with open(os.path.join(hm, "added.txt"), "w", encoding="utf-8") as f:
            f.write("new")
        update_vault(v1, hm, pw)
        paths = {e["path"] for e in read_index(v1, open_key_file(v1, pw))["files"]}
        results.append(("Gallery hide marker never saved into vault",
                        marked and "added.txt" in paths and MEDIA_MARKER not in paths))

        cache = {}
        for e in read_index(v1, open_key_file(v1, pw))["files"]:
            full = os.path.join(hm, safe_relpath(e["path"]))
            cache[e["path"]] = stat_key(full) + (e["sha256"],)
        victim = os.path.join(hm, "notes.txt")
        size = os.path.getsize(victim)
        with open(victim, "r+b") as f:
            f.write(b"X" * min(size, 4))
        st = os.stat(victim)
        os.utime(victim, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        results.append(("Edit during close is caught (no stale hash)",
                        expect_fail(lambda: check_source_matches(hm, v1, pw, cache))))

        sf = os.path.join(work, "sf")
        shutil.copytree(src, sf)
        seal(sf, os.path.join(work, "vf"), pw, confirm=lambda: True, quiet=True, only=["notes.txt"])
        got = [e["path"] for e in read_index(os.path.join(work, "vf"),
                                             open_key_file(os.path.join(work, "vf"), pw))["files"]]
        results.append(("Single file lock: only that file locked and removed",
                        got == ["notes.txt"] and not os.path.exists(os.path.join(sf, "notes.txt"))
                        and os.path.exists(os.path.join(sf, "empty.dat"))
                        and os.path.isdir(os.path.join(sf, "रिकामा फोल्डर"))))

        v2 = os.path.join(work, "vault2")
        lock(src, v2, pw, quiet=True)
        master = open_key_file(v2, pw)
        entries = read_index(v2, master)["files"]
        a, b = (blob_path(v2, bytes.fromhex(e["id"])) for e in entries[:2])
        ta, tb = a + ".swap", b
        os.replace(a, ta)
        os.replace(b, a)
        os.replace(ta, b)
        results.append(("Swapped files detected", verify(v2, None, master=master, quiet=True, silent=True) == 2))

        v3 = os.path.join(work, "vault3")
        lock(src, v3, pw, quiet=True)
        ip = blob_path(v3, index_id(open_key_file(v3, pw)))
        with open(ip, "r+b") as f:
            f.seek(-1, 2)
            last = f.read(1)
            f.seek(-1, 2)
            f.write(bytes([last[0] ^ 1]))
        results.append(("Tampered index detected",
                        expect_fail(lambda: unlock(v3, os.path.join(work, "o3"), pw, quiet=True))))

        v4 = os.path.join(work, "vault4")
        lock(src, v4, pw, quiet=True)
        master3 = open_key_file(v4, pw)
        e = read_index(v4, master3)["files"][-1]
        bp = blob_path(v4, bytes.fromhex(e["id"]))
        with open(bp, "r+b") as f:
            f.truncate(os.path.getsize(bp) - 5)
        results.append(("Damaged file detected", verify(v4, None, master=master3, quiet=True, silent=True) == 1))

        results.append(("Refuses vault inside source",
                        expect_fail(lambda: lock(src, os.path.join(src, "v"), pw, quiet=True))))

        rv = os.path.join(work, "rv")
        lock(src, rv, pw, quiet=True)
        code = create_recovery(rv, open_key_file(rv, pw))
        new_pw = b"brand-new-pass-1"
        set_password(rv, open_with_recovery(rv, code.lower().replace("-", " ")), new_pw)
        results.append(("Recovery code resets password",
                        expect_fail(lambda: open_key_file(rv, pw))
                        and verify(rv, new_pw, quiet=True) == 0))
        results.append(("Recovery code still valid after change",
                        open_with_recovery(rv, code) == open_key_file(rv, new_pw)))
        bad = ("0000-" + code[5:]) if not code.startswith("0000") else ("1111-" + code[5:])
        results.append(("Wrong recovery code rejected", expect_fail(lambda: open_with_recovery(rv, bad))))

        dv = os.path.join(work, "dv")
        lock(src, dv, pw, quiet=True)
        key_size_before = os.path.getsize(os.path.join(dv, KEY_FILE))
        fake = os.path.join(work, "fake")
        os.makedirs(fake)
        with open(os.path.join(fake, "shopping.txt"), "w") as f:
            f.write("milk, bread")
        dpw = b"decoy-pass-123"
        add_decoy(dv, pw, dpw, fake, quiet=True)
        o_real, o_fake = os.path.join(work, "o_real"), os.path.join(work, "o_fake")
        unlock(dv, o_real, pw, quiet=True)
        unlock(dv, o_fake, dpw, quiet=True)
        results.append(("Decoy: each password opens its own files",
                        tree_hashes(o_real) == tree_hashes(src) and tree_hashes(o_fake) == tree_hashes(fake)))
        results.append(("Decoy: key file looks the same",
                        os.path.getsize(os.path.join(dv, KEY_FILE)) == key_size_before
                        and not os.path.exists(os.path.join(dv, INDEX_FILE))))
        results.append(("Decoy: same password refused", expect_fail(lambda: add_decoy(dv, pw, pw, fake, quiet=True))))
        results.append(("Decoy: real index knows, decoy index does not",
                        read_index(dv, open_key_file(dv, pw)).get("has_decoy") is True
                        and "has_decoy" not in read_index(dv, open_key_file(dv, dpw))))
        with open(os.path.join(o_real, "notes.txt"), "a", encoding="utf-8") as f:
            f.write("edit")
        update_vault(dv, o_real, pw)
        set_password(dv, open_key_file(dv, pw), b"real-new-pass-9")
        o2 = os.path.join(work, "o_fake2")
        unlock(dv, o2, dpw, quiet=True)
        results.append(("Decoy survives update + password change",
                        tree_hashes(o2) == tree_hashes(fake)
                        and verify(dv, b"real-new-pass-9", quiet=True) == 0))

        lv = os.path.join(work, "legacy")
        os.makedirs(os.path.join(lv, DATA_DIR))
        lm = secrets.token_bytes(32)
        salt, nonce = secrets.token_bytes(SALT_LEN), secrets.token_bytes(12)
        hdr = struct.pack(KEY_HDR_FMT, KEY_MAGIC, FMT_VERSION, KDF_MEM, KDF_ITER, KDF_LANES, salt, nonce)
        kek = derive_key(pw, salt, KDF_MEM, KDF_ITER, KDF_LANES)
        fsync_write(os.path.join(lv, KEY_FILE), hdr + AESGCM(kek).encrypt(nonce, lm, hdr))
        fid, dg, sz = _encrypt_into(lv, lm, os.path.join(src, "notes.txt"))
        raw = json.dumps({"version": FMT_VERSION, "created": 0, "dirs": [],
                          "files": [{"id": fid.hex(), "path": "notes.txt", "size": sz,
                                     "sha256": dg, "mtime": 0}]}).encode()
        buf = io.BytesIO()
        blob_encrypt(lm, INDEX_ID, io.BytesIO(raw), buf)
        fsync_write(os.path.join(lv, INDEX_FILE), buf.getvalue())
        ok_old = verify(lv, pw, quiet=True) == 0
        add_decoy(lv, pw, dpw, fake, quiet=True)
        results.append(("Old v1 vault works and upgrades",
                        ok_old and verify(lv, pw, quiet=True) == 0 and verify(lv, dpw, quiet=True) == 0
                        and not os.path.exists(os.path.join(lv, INDEX_FILE))))

        qv = os.path.join(work, "qv")
        lock(src, qv, pw, quiet=True)
        newf = os.path.join(work, "Camera")
        os.makedirs(newf)
        with open(os.path.join(newf, "notes.txt"), "w") as f:
            f.write("first")
        added = quick_add(qv, pw, newf, quiet=True)
        with open(os.path.join(newf, "notes.txt"), "w") as f:
            f.write("second")
        added2 = quick_add(qv, pw, newf, quiet=True)
        oq = os.path.join(work, "oq")
        unlock(qv, oq, pw, quiet=True)
        ok_tree = all(tree_hashes(oq).get(k) == v for k, v in tree_hashes(src).items())
        with open(os.path.join(oq, "Camera", "notes.txt")) as f1, open(os.path.join(oq, "Camera", "notes (2).txt")) as f2:
            ok_names = f1.read() == "first" and f2.read() == "second"
        results.append(("Quick add: adds without unlocking, keeps old files", ok_tree and ok_names))
        count_before = len(read_index(qv, open_key_file(qv, pw))["files"])
        again = quick_add(qv, pw, newf, quiet=True)
        results.append(("Quick add: same files are not added twice",
                        len(again) == 1 and len(read_index(qv, open_key_file(qv, pw))["files"]) == count_before))
        removed, kept = remove_added_originals(added2)
        results.append(("Quick add: deletes only verified originals", removed == 1 and not kept
                        and not os.path.exists(os.path.join(newf, "notes.txt"))))
        quick_add(dv, dpw, src, quiet=True)
        o3 = os.path.join(work, "o_fake3")
        unlock(dv, o3, b"real-new-pass-9", quiet=True)
        results.append(("Quick add into decoy leaves real files alone",
                        "src/notes.txt" not in tree_hashes(o3) and verify(dv, dpw, quiet=True) == 0))

        bdir = os.path.join(work, "backups")
        bfile, _ = export_backup(qv, bdir)
        rroot = os.path.join(work, "restored")
        rv2 = restore_backup(bfile, rroot)
        ok_rest = verify(rv2, pw, quiet=True) == 0
        orr = os.path.join(work, "o_rest")
        unlock(rv2, orr, pw, quiet=True)
        results.append(("Backup file restores a working vault", ok_rest and tree_hashes(orr) == tree_hashes(oq)))
        with open(bfile, "r+b") as f:
            f.seek(4096)
            b = f.read(1)
            f.seek(4096)
            f.write(bytes([b[0] ^ 1]))
        before_dirs = set(os.listdir(rroot))
        results.append(("Damaged backup file is refused",
                        expect_fail(lambda: restore_backup(bfile, rroot)) and set(os.listdir(rroot)) == before_dirs))

        before = tree_hashes(src)
        s1 = os.path.join(work, "s1")
        shutil.copytree(src, s1)
        seal(s1, os.path.join(work, "sv1"), pw, confirm=lambda: False, quiet=True)
        results.append(("Seal: answer NO keeps original", tree_hashes(s1) == before))

        s2 = os.path.join(work, "s2")
        shutil.copytree(src, s2)
        lock(s2, os.path.join(work, "sv2"), pw, quiet=True)
        with open(os.path.join(s2, "notes.txt"), "a", encoding="utf-8") as f:
            f.write("changed")
        results.append(("Seal: changed source blocks delete",
                        expect_fail(lambda: remove_original(s2, os.path.join(work, "sv2"), pw,
                                                            confirm=lambda: True, quiet=True))
                        and os.path.exists(os.path.join(s2, "notes.txt"))))

        s3 = os.path.join(work, "s3")
        shutil.copytree(src, s3)
        seal(s3, os.path.join(work, "sv3"), pw, confirm=lambda: True, quiet=True)
        gone = not os.path.exists(s3)
        unlock(os.path.join(work, "sv3"), os.path.join(work, "r3"), pw, quiet=True)
        results.append(("Seal: YES deletes, unlock restores", gone and tree_hashes(os.path.join(work, "r3")) == before))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    ok = all(r for _, r in results)
    for name, r in results:
        print(f"    {'PASS' if r else 'FAIL'}  {name}")
    print("[OK] All tests passed" if ok else "[!!] Some tests FAILED")
    return 0 if ok else 1


def main(argv):
    cmds = {"lock": 4, "seal": 4, "unlock": 4, "list": 3, "verify": 3, "selftest": 2}
    if len(argv) < 2 or argv[1] not in cmds or len(argv) != cmds[argv[1]]:
        print(__doc__)
        return 2
    cmd = argv[1]
    try:
        if cmd == "selftest":
            return selftest()
        if cmd == "lock":
            lock(argv[2], argv[3], ask_password(confirm=True))
        elif cmd == "seal":
            seal(argv[2], argv[3], ask_password(confirm=True))
        elif cmd == "unlock":
            unlock(argv[2], argv[3], ask_password(confirm=False))
        elif cmd == "list":
            list_vault(argv[2], ask_password(confirm=False))
        elif cmd == "verify":
            bad = verify(argv[2], ask_password(confirm=False))
            print("[+] All files intact" if bad == 0 else f"[!] {bad} file(s) damaged")
            return 0 if bad == 0 else 1
        return 0
    except VaultError as e:
        print(f"[!] {e}")
        return 1
    except KeyboardInterrupt:
        print("\n[!] Cancelled. Original folder untouched.")
        return 130


if __name__ == "__main__":
    sys.exit(main(sys.argv))
