# DroidVault

**Encrypted folder vault for Android, running in Termux. No root needed.**

DroidVault locks any folder on your phone into an encrypted vault. File names, folder structure and file contents are all encrypted. Without your password (or your recovery code), the vault is just random bytes.

```
 ╭──────────── ◈ DroidVault v0.4 ─────────────╮
 │ [1]  Lock folder (keep original)           │
 │ [2]  Lock folder + delete original (safe)  │
 │ [3]  Unlock vault                          │
 │ [4]  Close unlocked vault                  │
 │ [5]  Show files in vault                   │
 │ [6]  Check vault health                    │
 │ [7]  Change / reset password               │
 │ [8]  Run self-test                         │
 │ [0]  Exit                                  │
 ╰────────────────────────────────────────────╯
```

## Screenshots

<p align="center">
  <img src="screenshots/menu.jpg" width="250" alt="Main menu">
  <img src="screenshots/recovery.jpg" width="250" alt="Recovery code">
  <img src="screenshots/contact.jpg" width="250" alt="Contact screen">
</p>

## Features

- **Strong encryption:** Argon2id password hashing + AES-256-GCM, streamed in 1 MB chunks (large videos work fine)
- **Hidden names:** inside the vault every file has a random name. Nobody can see what you stored
- **Tamper detection:** changed, swapped, cut or damaged files are detected, never silently accepted
- **Safe delete:** the original folder is deleted only after the vault is fully verified and you type `YES`
- **Close after use:** unlocked files are checked for changes and safely locked back
- **Recovery code:** forgot your password? Your recovery code resets it. Files are not re-encrypted
- **Simple menu:** pick folders by number, no paths to type
- **Self-test:** 13 automatic security tests run on every install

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
| Vaults | `/storage/emulated/0/DroidVault/` |
| Unlocked files | `/storage/emulated/0/DroidVault_Unlocked/` |
| Program | Termux (`$PREFIX/opt/droidvault`) |

Vaults live in normal phone storage on purpose, so uninstalling Termux never deletes them.

## How it works

Each vault contains:

- `vault.key`: a random 256-bit master key, encrypted with a key derived from your password (Argon2id, 64 MB memory, 3 passes)
- `recovery.key`: the same master key, encrypted with your recovery code
- `index.dvx`: encrypted list of file paths, sizes and SHA-256 hashes
- `data/xx/<random>.dvb`: each file encrypted with AES-256-GCM using its own key (HKDF from the master key)

Every chunk is authenticated together with its position and a "last chunk" flag, so reordering, cutting or swapping files is detected.

## Honest limitations

- Anyone with access to your phone storage can **delete** a vault (they cannot read it). Keep backups.
- Unlocked files are normal files until you close the vault (menu option 4).
- The number of files and their rough sizes are visible.
- Deleted originals may be recoverable with special tools, because flash storage cannot be reliably wiped.
- A weak password weakens everything. Use a long one.
- This project has not had an independent security audit yet.

## License

GPL-3.0. See [LICENSE](LICENSE).

## Contact

Developed by **Machchhindra Kalingada**

- Email: mkalingada841@gmail.com
- WhatsApp: [wa.me/919545651849](https://wa.me/919545651849)

For support, custom tools or feedback, contact anytime.
