<p align="center">
  <img src="screenshots/banner.gif" alt="DroidVault - Encrypted Folder Vault for Android" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-v0.9-2ea44f" alt="version">
  <img src="https://img.shields.io/badge/license-GPL--3.0-blue" alt="license">
  <img src="https://img.shields.io/badge/platform-Android%20%7C%20Termux-3ddc84" alt="platform">
  <img src="https://img.shields.io/badge/self--tests-25%20passing-brightgreen" alt="tests">
  <img src="https://img.shields.io/badge/root-not%20needed-success" alt="no root">
  <img src="https://img.shields.io/badge/python-3-3776ab" alt="python">
</p>

<p align="center">
  <a href="#install">Install</a> &nbsp;•&nbsp;
  <a href="#features">Features</a> &nbsp;•&nbsp;
  <a href="#how-it-works">How it works</a> &nbsp;•&nbsp;
  <a href="#contact">Contact</a>
</p>

# DroidVault

**Encrypted folder vault for Android, running in Termux. No root needed.**

DroidVault locks any folder on your phone into an encrypted vault. File names, folder structure and file contents are all encrypted. Without your password (or your recovery code), the vault is just random bytes.

```
  [1]  🔒 Lock folder (keep original)
  [2]  🔐 Lock + delete original
  [3]  ➕ Quick add to vault
  [4]  🔓 Unlock vault
  [5]  📥 Close unlocked vault
  [6]  🚨 Close all now
  [7]  📂 Show files in vault
  [8]  🔎 Find & get files
  [9]  🩺 Check vault health
 [10]  💾 Backup / restore
 [11]  🔑 Change / reset password
 [12]  🎭 Add decoy password
 [13]  📝 Rename / delete vault
 [14]  🎨 Choose theme
 [15]  🧪 Run self-test
  [0]  🚪 Exit
```

## Screenshots

<p align="center">
  <img src="screenshots/menu.jpg" width="200" alt="Main menu">
  <img src="screenshots/progress.jpg" width="200" alt="Live progress bar">
  <img src="screenshots/themes.jpg" width="200" alt="Colour themes">
  <img src="screenshots/contact.jpg" width="200" alt="Contact screen">
</p>

## Features

- **Strong encryption:** Argon2id password hashing + AES-256-GCM, streamed in 1 MB chunks (large videos work fine)
- **Hidden names:** inside the vault every file has a random name. Nobody can see what you stored
- **Tamper detection:** changed, swapped, cut or damaged files are detected, never silently accepted
- **Safe delete:** the original folder is deleted only after the vault is fully verified and you type `YES`
- **Close after use:** unlocked files are checked for changes and safely locked back
- **Close all now:** one tap saves and locks every open vault and removes extracted copies. Vaults with auto-lock need no password
- **Auto-lock:** choose 5 min, 15 min, 30 min, 1 hour, 2 hours or your own time when you unlock. When time is up, changes are saved and the vault locks itself. The password stays only in memory, never on disk. Change the time any moment by choosing Unlock on the open vault
- **Hidden from Gallery:** unlocked and extracted files stay out of the Gallery and leave no thumbnails (you can choose to show them)
- **Lock single files:** in the folder browser press `f` to pick just some files (like one PDF from Download) to lock or quick add
- **Find & get files:** type part of a file name and DroidVault searches every vault your password opens. Pick only the files you need (like `2` or `1,4` or `3-6`) without unlocking the whole vault. Existing files are never overwritten
- **Quick add:** put new photos or files straight into a vault without unlocking it. Files already in the vault are skipped automatically
- **Recovery code:** forgot your password? Your recovery code resets it. Files are not re-encrypted
- **Backup file:** pack a vault into one `.dvbak` file to keep on a pendrive or PC. Restore checks every byte before it brings the vault back. No internet needed
- **Strong passwords only:** a strength meter rejects weak and common passwords and suggests a strong one
- **Typo friendly:** a wrong password gives you 3 tries instead of throwing you out
- **Decoy password:** a second password opens a set of fake files. If someone forces you to open the vault, give the decoy. Nobody can prove the real files exist
- **Simple menu:** pick folders by number, no paths to type. The browser shows the files inside each folder before you choose
- **Rename / delete vault:** delete needs your password and the vault name, so it never happens by accident
- **Live progress:** colour progress bar with speed and time left while locking, unlocking, checking and closing
- **Themes:** 5 colour themes (Neon, Matrix, Sunset, Fire, Ice) or a random one every launch. Your choice is remembered
- **Self-test:** 29 automatic security tests run on every install

## Install

You need **Termux from F-Droid or GitHub** (not the Play Store version).

```bash
pkg install -y git
git clone https://github.com/machchhindra-kalingada/droidvault.git
cd droidvault
bash install.sh
```

Then start it any time by typing:

```bash
droidvault
```

The installer checks Python, the cryptography library and storage permission, and fixes what it can.

**Storage permission:** if DroidVault cannot read your files, go to *Settings > Apps > Termux > Permissions > Files and media > Allow*, force stop Termux and open it again.

## Where things are stored

| What | Where |
|---|---|
| Vaults | `/storage/emulated/0/DroidVault/Vaults/` |
| Unlocked files | `/storage/emulated/0/DroidVault/Unlocked/` |
| Files from Find & get | `/storage/emulated/0/DroidVault/Extracted/` |
| Backup files | `/storage/emulated/0/DroidVault/Backups/` |
| Program | Termux (`$PREFIX/opt/droidvault`) |

Vaults live in normal phone storage on purpose, so uninstalling Termux never deletes them. Older versions kept these in separate folders; v0.9 moves them into `DroidVault/` automatically on first start.

## How it works

Each vault contains:

- `vault.key`: always two key slots. A slot holds a random 256-bit master key, encrypted with a key derived from a password (Argon2id, 64 MB memory, 3 passes). Your password goes into a random slot. The other slot is random bytes, or holds the decoy password. Both look the same
- `recovery.key`: the real master key, encrypted with your recovery code
- `data/xx/<random>.dvb`: each file encrypted with AES-256-GCM using its own key (HKDF from the master key). The encrypted file list (paths, sizes, SHA-256) is stored the same way, under a name only the master key can work out
- Random padding files in every vault, so files that belong to no visible list never prove that a decoy exists

Vaults made with v0.4 keep working and are upgraded automatically when you add a decoy or change the password.

Every chunk is authenticated together with its position and a "last chunk" flag, so reordering, cutting or swapping files is detected.

## Honest limitations

- Anyone with access to your phone storage can **delete** a vault (they cannot read it). Keep backups.
- Unlocked files are normal files until you close the vault (menu option 5) or auto-lock closes it.
- Files you get with Find & get are normal copies. Delete them when you are done.
- Auto-lock runs while Termux runs. If Termux is fully closed or the phone restarts, the timer stops and DroidVault reminds you to close the vault next time.
- The number of files and their rough sizes are visible.
- Deleted originals may be recoverable with special tools, because flash storage cannot be reliably wiped.
- A weak password weakens everything. Use a long one.
- A decoy is only believable if its files look real and are a sensible size compared to the vault.
- This project has not had an independent security audit yet.

## License

GPL-3.0. See [LICENSE](LICENSE).

## Contact

Developed by **Machchhindra Kalingada**

- Email: mkalingada841@gmail.com
- WhatsApp: [wa.me/919545651849](https://wa.me/919545651849)

For support, custom tools or feedback, contact anytime.
