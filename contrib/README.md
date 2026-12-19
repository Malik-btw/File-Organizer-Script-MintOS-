# Configuration & Linux Mint Integration

Optional extras for configuring `file-organizer` and integrating it with Linux Mint (Nemo and systemd).

## 1. Install with `pipx`

From the repository root:

```bash
pipx install .
```

This installs the `file-organizer` command into `~/.local/bin/file-organizer`.

## 2. Example Configuration

Copy the example config into the default config directory and adjust it to taste:

```bash
mkdir -p ~/.config/file-organizer
cp contrib/config.example.json ~/.config/file-organizer/config.json
```

Settings in `config.example.json`:

- `categories` — custom category-to-extension mappings (for example, `"3DModels": [".stl", ".obj", ".3mf"]`).
- `extend_categories` — when `true`, merges your categories with the built-in defaults instead of replacing them.
- `exclude` — folder names or glob patterns to skip.
- `min_size` — minimum file size for duplicate *file* matching (for example, `"1B"`); 0-byte files still participate in folder structure checks.
- `by_date` — when `true`, sorts files into date-based subfolders.

## 3. Nemo Right-Click Action (Linux Mint)

Install the preview-only right-click action for folders:

```bash
mkdir -p ~/.local/share/nemo/actions
cp contrib/file-organizer.nemo_action ~/.local/share/nemo/actions/
nemo -q
```

Right-click any folder in Nemo and choose **Preview File Organizer**. It opens a terminal and runs a safe dry-run preview (`--folder "$1"`) without moving files—it never auto-applies changes. If `file-organizer` is not on `PATH` in the GUI session, the action falls back to `~/.local/bin/file-organizer`.

## 4. systemd User Timer (Weekly Preview)

Install and enable the weekly user timer:

```bash
mkdir -p ~/.config/systemd/user
cp contrib/file-organizer.service contrib/file-organizer.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now file-organizer.timer
```

Check timer status and logs:

```bash
systemctl --user list-timers file-organizer.timer
journalctl --user -u file-organizer.service
```

By default the service runs with `--summary-only` (preview only). To apply moves automatically, edit `~/.config/systemd/user/file-organizer.service` and append `--apply` to `ExecStart`, then run `systemctl --user daemon-reload`.
