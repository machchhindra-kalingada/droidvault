#!/data/data/com.termux/files/usr/bin/bash
# DroidVault installer for Termux
# Usage: bash install.sh   (run from the folder that has the dv_*.py files)

set -u
APP="droidvault"
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
DEST="$PREFIX/opt/$APP"
BIN="$PREFIX/bin/$APP"
STORAGE="${DV_STORAGE:-/storage/emulated/0}"
FILES="dv_core.py dv_vault.py dv_menu.py dv_ui.py dv_timer.py"

G="\033[92m"; R="\033[91m"; Y="\033[93m"; C="\033[96m"; B="\033[1m"; X="\033[0m"
ok()   { printf "  ${G}[OK]${X} %s\n" "$1"; }
warn() { printf "  ${Y}[!]${X} %s\n" "$1"; }
fail() { printf "\n  ${R}[X] %s${X}\n\n" "$1"; exit 1; }
step() { printf "\n${C}${B}==> %s${X}\n" "$1"; }

printf "\n${C}${B}  DroidVault Installer${X}\n"
printf "  Encrypted Folder Vault for Android\n"

step "1/5 Checking Termux"
[ -d "$PREFIX" ] || fail "Termux not found. Install Termux from F-Droid first."
ok "Termux found"

step "2/5 Checking files"
for f in $FILES; do
    [ -f "$SRC_DIR/$f" ] || fail "Missing file: $f (run this from the DroidVault folder)"
done
ok "All program files present"

step "3/5 Checking Python + cryptography"
need_pkg=0
command -v python >/dev/null 2>&1 || need_pkg=1
if [ $need_pkg -eq 0 ]; then
    python -c "from cryptography.hazmat.primitives.kdf.argon2 import Argon2id; from cryptography.hazmat.primitives.ciphers.aead import AESGCM" >/dev/null 2>&1 || need_pkg=1
fi
if [ $need_pkg -eq 1 ]; then
    warn "Installing python + python-cryptography (one time, needs internet)..."
    pkg update -y >/dev/null 2>&1
    pkg install -y python python-cryptography || fail "Package install failed. Check internet and run again."
    python -c "from cryptography.hazmat.primitives.kdf.argon2 import Argon2id" >/dev/null 2>&1 \
        || fail "cryptography is too old (needs Argon2id). Run: pkg upgrade -y  then install again."
fi
ok "$(python --version 2>&1) with Argon2id + AES-GCM"

step "4/5 Installing DroidVault"
mkdir -p "$DEST" || fail "Cannot create $DEST"
for f in $FILES; do
    cp "$SRC_DIR/$f" "$DEST/$f" || fail "Copy failed: $f"
done
for f in $FILES; do
    python -m py_compile "$DEST/$f" || fail "File is damaged: $f"
done
printf '#!%s/bin/sh\nexec python "%s/dv_menu.py" "$@"\n' "$PREFIX" "$DEST" > "$BIN" || fail "Cannot create command"
chmod 755 "$BIN"
ok "Installed to $DEST"
ok "Command created: $APP"

step "5/5 Checking phone storage access"
if ls "$STORAGE" >/dev/null 2>&1; then
    ok "Storage access OK"
else
    warn "Storage permission missing. Asking Android for it..."
    command -v termux-setup-storage >/dev/null 2>&1 && termux-setup-storage
    sleep 3
    if ls "$STORAGE" >/dev/null 2>&1; then
        ok "Storage access OK"
    else
        warn "Still no storage access. Do this once:"
        printf "      1. Settings > Apps > Termux > Permissions\n"
        printf "      2. Files and media (Storage) > Allow\n"
        printf "      3. Force stop Termux, open it again\n"
        printf "      4. If still blocked, restart the phone\n"
    fi
fi

printf "\n${C}${B}  Running self-test...${X}\n"
if python "$DEST/dv_vault.py" selftest; then
    printf "\n${G}${B}  DroidVault installed successfully!${X}\n"
    printf "  Start it any time by typing:  ${B}${APP}${X}\n\n"
else
    fail "Self-test failed. Please contact support."
fi
