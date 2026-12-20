#!/usr/bin/env python3
"""DroidVault core engine v0.1
Single-file encrypt/decrypt: Argon2id key derivation + chunked AES-256-GCM (STREAM-style nonces).
Usage:
  python dv_core.py enc <file>              -> <file>.dvlt
  python dv_core.py dec <file.dvlt> [out]   -> original file
  python dv_core.py selftest <file>         -> automatic encrypt/decrypt/tamper test
"""
import os
import sys
import time
import struct
import hashlib
import getpass
import secrets
import tempfile

from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag

MAGIC = b"DVLT"
VERSION = 1
CHUNK = 1024 * 1024          # 1 MiB plaintext per chunk
TAG = 16                     # GCM tag size
SALT_LEN = 16
PREFIX_LEN = 7               # nonce = prefix(7) + counter(4) + last_flag(1)
KDF_MEM = 65536              # KiB (64 MiB)
KDF_ITER = 3
KDF_LANES = 4
MIN_PASSWORD = 8
HEADER_FMT = ">4sBIIB16s7sI"
HEADER_LEN = struct.calcsize(HEADER_FMT)
EXT = ".dvlt"


class VaultError(Exception):
    pass


def derive_key(password, salt, mem, iters, lanes):
    kdf = Argon2id(salt=salt, length=32, iterations=iters, lanes=lanes, memory_cost=mem)
    return kdf.derive(password)


def make_nonce(prefix, counter, last):
    if counter > 0xFFFFFFFF:
        raise VaultError("File too large for this format")
    return prefix + struct.pack(">IB", counter, 1 if last else 0)


def _cleanup(path):
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def encrypt_file(src, dst, password):
    if os.path.exists(dst):
        raise VaultError(f"Output already exists: {dst}")
    salt = secrets.token_bytes(SALT_LEN)
    prefix = secrets.token_bytes(PREFIX_LEN)
    header = struct.pack(HEADER_FMT, MAGIC, VERSION, KDF_MEM, KDF_ITER, KDF_LANES, salt, prefix, CHUNK)
    aead = AESGCM(derive_key(password, salt, KDF_MEM, KDF_ITER, KDF_LANES))
    tmp = dst + ".part"
    try:
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            fo.write(header)
            counter = 0
            cur = fi.read(CHUNK)
            while True:
                nxt = fi.read(CHUNK)
                last = len(nxt) == 0
                fo.write(aead.encrypt(make_nonce(prefix, counter, last), cur, header))
                if last:
                    break
                cur = nxt
                counter += 1
            fo.flush()
            os.fsync(fo.fileno())
        os.replace(tmp, dst)
    except BaseException:
        _cleanup(tmp)
        raise


def read_header(fi):
    header = fi.read(HEADER_LEN)
    if len(header) != HEADER_LEN:
        raise VaultError("Not a DroidVault file (too short)")
    magic, ver, mem, iters, lanes, salt, prefix, chunk = struct.unpack(HEADER_FMT, header)
    if magic != MAGIC:
        raise VaultError("Not a DroidVault file")
    if ver != VERSION:
        raise VaultError(f"Unsupported format version: {ver}")
    if not (8 * lanes <= mem <= 1048576 and 1 <= iters <= 20 and 1 <= lanes <= 16):
        raise VaultError("Invalid key-derivation parameters in header")
    if not (4096 <= chunk <= 64 * 1024 * 1024):
        raise VaultError("Invalid chunk size in header")
    return header, mem, iters, lanes, salt, prefix, chunk


def decrypt_file(src, dst, password):
    if os.path.exists(dst):
        raise VaultError(f"Output already exists: {dst}")
    tmp = dst + ".part"
    try:
        with open(src, "rb") as fi:
            header, mem, iters, lanes, salt, prefix, chunk = read_header(fi)
            aead = AESGCM(derive_key(password, salt, mem, iters, lanes))
            with open(tmp, "wb") as fo:
                counter = 0
                cur = fi.read(chunk + TAG)
                if len(cur) == 0:
                    raise VaultError("File is truncated (no data)")
                while True:
                    nxt = fi.read(chunk + TAG)
                    last = len(nxt) == 0
                    try:
                        fo.write(aead.decrypt(make_nonce(prefix, counter, last), cur, header))
                    except InvalidTag:
                        if counter == 0:
                            raise VaultError("Wrong password, or file is corrupted")
                        raise VaultError(f"File corrupted or tampered (chunk {counter})")
                    if last:
                        break
                    cur = nxt
                    counter += 1
                fo.flush()
                os.fsync(fo.fileno())
        os.replace(tmp, dst)
    except BaseException:
        _cleanup(tmp)
        raise


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def ask_password(confirm):
    pw = getpass.getpass("Password: ")
    if confirm:
        if len(pw) < MIN_PASSWORD:
            raise VaultError(f"Password must be at least {MIN_PASSWORD} characters")
        if pw != getpass.getpass("Confirm password: "):
            raise VaultError("Passwords do not match")
    return pw.encode("utf-8")


def selftest(src):
    print(f"[*] Self-test on: {src} ({os.path.getsize(src)} bytes)")
    pw = secrets.token_urlsafe(16).encode()
    work = tempfile.mkdtemp(prefix="dvtest_", dir=os.path.dirname(os.path.abspath(src)))
    enc = os.path.join(work, "t" + EXT)
    out = os.path.join(work, "t.out")
    results = []
    try:
        t = time.time()
        encrypt_file(src, enc, pw)
        print(f"[+] Encrypted in {time.time() - t:.1f}s")
        t = time.time()
        decrypt_file(enc, out, pw)
        print(f"[+] Decrypted in {time.time() - t:.1f}s")
        results.append(("Round-trip SHA-256 match", sha256_of(src) == sha256_of(out)))
        _cleanup(out)

        try:
            decrypt_file(enc, out, b"wrong-password-123")
            results.append(("Wrong password rejected", False))
        except VaultError:
            results.append(("Wrong password rejected", not os.path.exists(out) and not os.path.exists(out + ".part")))

        size = os.path.getsize(enc)
        with open(enc, "r+b") as f:
            f.seek(size - 1)
            b = f.read(1)
            f.seek(size - 1)
            f.write(bytes([b[0] ^ 1]))
        try:
            decrypt_file(enc, out, pw)
            results.append(("Tampering detected", False))
        except VaultError:
            results.append(("Tampering detected", not os.path.exists(out)))

        with open(enc, "r+b") as f:
            f.truncate(size - TAG - 1)
        try:
            decrypt_file(enc, out, pw)
            results.append(("Truncation detected", False))
        except VaultError:
            results.append(("Truncation detected", not os.path.exists(out)))
    finally:
        for p in (enc, out, enc + ".part", out + ".part"):
            _cleanup(p)
        try:
            os.rmdir(work)
        except OSError:
            pass
    ok = all(r for _, r in results)
    for name, r in results:
        print(f"    {'PASS' if r else 'FAIL'}  {name}")
    print("[OK] All tests passed" if ok else "[!!] Some tests FAILED")
    return 0 if ok else 1


def main(argv):
    if len(argv) < 3 or argv[1] not in ("enc", "dec", "selftest"):
        print(__doc__)
        return 2
    cmd, src = argv[1], argv[2]
    if not os.path.isfile(src):
        print(f"[!] File not found: {src}")
        return 1
    try:
        if cmd == "selftest":
            return selftest(src)
        if cmd == "enc":
            dst = src + EXT
            encrypt_file(src, dst, ask_password(confirm=True))
            print(f"[+] Encrypted -> {dst}")
            print("[i] Original file was NOT deleted.")
        else:
            if len(argv) > 3:
                dst = argv[3]
            elif src.endswith(EXT):
                dst = src[: -len(EXT)]
            else:
                dst = src + ".out"
            decrypt_file(src, dst, ask_password(confirm=False))
            print(f"[+] Decrypted -> {dst}")
        return 0
    except VaultError as e:
        print(f"[!] {e}")
        return 1
    except KeyboardInterrupt:
        print("\n[!] Cancelled")
        return 130


if __name__ == "__main__":
    sys.exit(main(sys.argv))
