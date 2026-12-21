<p align="center">
  <img src="assets/banner.svg" alt="File Organizer for Linux banner: Preview-First CLI, Zero-Overwrite Hard-Link Moves, SHA-256 Duplicate Scanner" width="864"/>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Platform-Linux-1e1c2e?style=flat-square&logo=linux&logoColor=cba6f7&labelColor=11111b" alt="Platform: Linux"/>
  <img src="https://img.shields.io/badge/Python-3.10%2B-1e1c2e?style=flat-square&logo=python&logoColor=b4befe&labelColor=11111b" alt="Python 3.10+"/>
  <img src="https://img.shields.io/badge/Dependencies-Stdlib%20Only-1e1c2e?style=flat-square&labelColor=11111b&color=cba6f7" alt="Dependencies: Stdlib Only"/>
  <img src="https://img.shields.io/badge/Extensions-102%20%2B%20Others-1e1c2e?style=flat-square&labelColor=11111b&color=b4befe" alt="102 Extensions plus Others"/>
  <img src="https://img.shields.io/badge/Version-2.0.0-1e1c2e?style=flat-square&labelColor=11111b&color=cba6f7" alt="Version 2.0.0"/>
  <img src="https://img.shields.io/badge/License-MIT-1e1c2e?style=flat-square&labelColor=11111b&color=b4befe" alt="License: MIT"/>
</p>

A preview-first Python command-line utility for Linux that organizes loose files into category folders (with full undo support) and detects duplicate files and folders using a two-pass SHA-256 scanner without deleting anything automatically.

## Highlights

| Feature | How It Works |
| --- | --- |
| **Preview-First Workflow & Undo Journal** | Default execution prints the full move plan and leaves every file untouched until `--apply` is passed. Applied runs append to a private JSONL undo journal supporting `--undo` and `--undo --dry-run`. |
| **Zero-Overwrite Hard-Link Moves** | Links each file inside `dir_fd`-pinned category (or `--by-date` `<Category>/<YYYY>/<MM>/`) folders with `NAME_MAX`/eCryptfs-safe UTF-8 truncation, re-stats source and destination, and unlinks the original without copying file data. |
| **102 Compound-Aware Extensions + JSON Config** | Matches 102 built-in extensions across 11 categories longest-first so `.tar.gz`, `.tar.bz2`, `.tar.xz`, and `.tar.zst` sort cleanly into `Archives` while preserving original case on rename, customizable via JSON config. |
| **Two-Pass SHA-256 Duplicate Scanner** | Performs a metadata-only pass followed by a 64 KiB head + 64 KiB tail partial-hash pre-filter for size collisions over 128 KiB and full SHA-256 confirmation, with `--min-size`, `--format json|csv`, `--exclude`, and `--include-hidden`. |

<p align="center">
  <img src="assets/safe-move-flow.svg" alt="Four-step safe move pipeline: 1. PREVIEW snapshots content_signature, 2. LINK uses os.link via dir_fd with (2) collision rename, 3. VERIFY re-stats source and destination, 4. UNLINK drops the original entry with zero extra copy" width="864"/>
</p>

## Quick Start

**Requirements:** Linux and Python 3.10 or newer. Zero third-party packages are required.

```bash
git clone https://github.com/Malik-btw/File-Organizer-Script-MintOS-.git
cd File-Organizer-Script-MintOS-
```

Note the trailing hyphen in the repository and directory name (`File-Organizer-Script-MintOS-`).

You can run the script directly as a standalone file or install the `file-organizer` console command with `pipx`:

```bash
# Standalone
python3 file_organizer.py

# Or install the CLI entry point with pipx
pipx install .
file-organizer
```

### Common Examples

```bash
# Preview loose files in your Downloads folder (default; makes zero changes)
python3 file_organizer.py

# Apply the previewed moves
python3 file_organizer.py --apply

# Apply moves bucketed into <Category>/<YYYY>/<MM>/ by modification time
python3 file_organizer.py --by-date --apply

# Print counts and totals without listing every file
python3 file_organizer.py --summary-only

# Simulate reverting the most recent applied run
python3 file_organizer.py --undo --dry-run

# Revert the most recent applied run
python3 file_organizer.py --undo

# Run a read-only duplicate file and folder report
python3 file_organizer.py --duplicates

# Export duplicate groups >= 1 MiB as JSON
python3 file_organizer.py --duplicates --min-size 1M --format json

# Exclude node_modules while including dotfiles/hidden folders during duplicate scans
python3 file_organizer.py --duplicates --exclude node_modules --include-hidden

# Use a custom JSON config file
python3 file_organizer.py --config contrib/config.example.json

# Print version
python3 file_organizer.py --version
```

Replace `python3 file_organizer.py` with `file-organizer` if installed via `pipx`. `--apply`, `--undo`, and `--duplicates` are mutually exclusive flags.

<p align="center">
  <img src="assets/terminal-demo.svg" alt="Mint-themed terminal showing illustrative preview moves, skipped entries, intact directory, and duplicate scan ignoring hard-link aliases" width="864"/>
</p>

## Technical Reference

<details>
<summary><strong>All 102 extensions &amp; skip rules</strong></summary>
<p>Extensions are sorted by length descending before matching so compound archive extensions match before single-dot suffixes. Any regular file that matches zero listed extensions routes to <code>Others</code>.</p>
<table>
  <thead>
    <tr><th>Category Folder</th><th>Count</th><th>Extensions</th></tr>
  </thead>
  <tbody>
    <tr><td><code>Documents</code></td><td>15</td><td><code>.pdf</code> <code>.doc</code> <code>.docx</code> <code>.odt</code> <code>.txt</code> <code>.md</code> <code>.rtf</code> <code>.xls</code> <code>.xlsx</code> <code>.ods</code> <code>.csv</code> <code>.tsv</code> <code>.ppt</code> <code>.pptx</code> <code>.odp</code></td></tr>
    <tr><td><code>Ebooks</code></td><td>6</td><td><code>.epub</code> <code>.mobi</code> <code>.azw3</code> <code>.djvu</code> <code>.cbz</code> <code>.cbr</code></td></tr>
    <tr><td><code>Images</code></td><td>12</td><td><code>.jpg</code> <code>.jpeg</code> <code>.png</code> <code>.gif</code> <code>.webp</code> <code>.svg</code> <code>.bmp</code> <code>.tif</code> <code>.tiff</code> <code>.avif</code> <code>.heic</code> <code>.ico</code></td></tr>
    <tr><td><code>Videos</code></td><td>9</td><td><code>.mp4</code> <code>.mov</code> <code>.avi</code> <code>.mkv</code> <code>.webm</code> <code>.m4v</code> <code>.mpeg</code> <code>.mpg</code> <code>.wmv</code></td></tr>
    <tr><td><code>Music</code></td><td>9</td><td><code>.mp3</code> <code>.wav</code> <code>.flac</code> <code>.ogg</code> <code>.opus</code> <code>.aac</code> <code>.m4a</code> <code>.wma</code> <code>.aiff</code></td></tr>
    <tr><td><code>Archives</code></td><td>15</td><td><code>.tar.gz</code> <code>.tar.bz2</code> <code>.tar.xz</code> <code>.tar.zst</code> <code>.zip</code> <code>.rar</code> <code>.7z</code> <code>.tar</code> <code>.tgz</code> <code>.tbz2</code> <code>.txz</code> <code>.gz</code> <code>.bz2</code> <code>.xz</code> <code>.zst</code></td></tr>
    <tr><td><code>Packages</code></td><td>12</td><td><code>.deb</code> <code>.rpm</code> <code>.appimage</code> <code>.flatpak</code> <code>.flatpakref</code> <code>.snap</code> <code>.iso</code> <code>.img</code> <code>.dmg</code> <code>.exe</code> <code>.msi</code> <code>.apk</code></td></tr>
    <tr><td><code>Code</code></td><td>16</td><td><code>.py</code> <code>.js</code> <code>.ts</code> <code>.jsx</code> <code>.tsx</code> <code>.json</code> <code>.yaml</code> <code>.yml</code> <code>.toml</code> <code>.xml</code> <code>.sql</code> <code>.sh</code> <code>.html</code> <code>.css</code> <code>.ipynb</code> <code>.parquet</code></td></tr>
    <tr><td><code>Fonts</code></td><td>4</td><td><code>.ttf</code> <code>.otf</code> <code>.woff</code> <code>.woff2</code></td></tr>
    <tr><td><code>Subtitles</code></td><td>3</td><td><code>.srt</code> <code>.vtt</code> <code>.ass</code></td></tr>
    <tr><td><code>Torrents</code></td><td>1</td><td><code>.torrent</code></td></tr>
    <tr><td><code>Others</code></td><td>Fallback</td><td>Regular files outside the 102 extensions above</td></tr>
  </tbody>
</table>
<p><strong>Skip rules during organization:</strong></p>
<ul>
  <li>Symbolic links (<code>symbolic link</code>)</li>
  <li>Hidden entries / dotfiles starting with <code>.</code> (<code>hidden entry</code>)</li>
  <li>The organizer script itself, detected by inode identity via <code>SCRIPT_STAT</code> and <code>os.path.samestat()</code> (<code>organizer script</code>)</li>
  <li>Entries matching any <code>exclude</code> / <code>--exclude</code> glob pattern on name or relative path (<code>excluded by pattern</code>)</li>
  <li>Non-regular files such as FIFOs, sockets, and device nodes (<code>not a regular file</code>)</li>
  <li>15 unfinished or temporary suffixes (<code>unfinished/temporary entry</code>): <code>.part</code> <code>.partial</code> <code>.crdownload</code> <code>.download</code> <code>.tmp</code> <code>.temp</code> <code>.swp</code> <code>.swx</code> <code>.aria2</code> <code>.opdownload</code> <code>.!qb</code> <code>.!ut</code> <code>.filepart</code> <code>.lock</code> <code>~</code></li>
  <li>Existing directories stay intact in place (neither moved nor listed as skipped)</li>
</ul>
<p>Printed skipped-entry notes are capped at 20 lines, followed by <code>... and N more</code> when additional entries were skipped (omitted when <code>--summary-only</code> is set).</p>
</details>

<details>
<summary><strong>Configuration &amp; XDG paths</strong></summary>
<p>Default XDG locations (customizable with <code>--config</code> and <code>--history-file</code>):</p>
<table>
  <thead>
    <tr><th>Purpose</th><th>Default Path</th></tr>
  </thead>
  <tbody>
    <tr><td>JSON configuration</td><td><code>$XDG_CONFIG_HOME/file-organizer/config.json</code> (fallback: <code>~/.config/file-organizer/config.json</code>)</td></tr>
    <tr><td>Undo journal (JSONL)</td><td><code>$XDG_STATE_HOME/file-organizer/history.jsonl</code> (fallback: <code>~/.local/state/file-organizer/history.jsonl</code>)</td></tr>
    <tr><td>Default target folder</td><td><code>--folder</code> &rarr; config <code>default_folder</code> &rarr; <code>$XDG_DOWNLOAD_DIR</code> &rarr; <code>XDG_DOWNLOAD_DIR</code> in <code>$XDG_CONFIG_HOME/user-dirs.dirs</code> (parsed safely without executing shell code) &rarr; <code>~/Downloads</code></td></tr>
  </tbody>
</table>
<p>A starter file is available at <a href="contrib/config.example.json"><code>contrib/config.example.json</code></a>. Unknown keys are rejected with a validation error. All 7 supported keys:</p>
<table>
  <thead>
    <tr><th>Key</th><th>Type</th><th>Description</th></tr>
  </thead>
  <tbody>
    <tr><td><code>categories</code></td><td>object</td><td>Maps safe category folder names (no <code>/</code>, <code>\0</code>, <code>.</code>, <code>..</code>, or leading <code>.</code>) to lists of dot-prefixed extensions (lowercased). Reassigning an extension removes it from other categories to prevent ambiguity.</td></tr>
    <tr><td><code>extend_categories</code></td><td>boolean</td><td>Default <code>true</code>. Merges <code>categories</code> with the built-in defaults; when <code>false</code>, replaces them entirely.</td></tr>
    <tr><td><code>unfinished_suffixes</code></td><td>list[str]</td><td>Replaces the 15 built-in temporary/unfinished suffixes (lowercased on load).</td></tr>
    <tr><td><code>exclude</code></td><td>list[str]</td><td>Glob patterns matching entry names or relative POSIX paths to skip. Combined with CLI <code>--exclude</code> values.</td></tr>
    <tr><td><code>default_folder</code></td><td>string</td><td>Default target directory (tilde-expanded) when <code>--folder</code> is not passed.</td></tr>
    <tr><td><code>min_size</code></td><td>int | string</td><td>Minimum file size for duplicate file matching (e.g., <code>0</code>, <code>"1B"</code>, <code>"512KiB"</code>, <code>"1M"</code>). Overridden by CLI <code>--min-size</code>.</td></tr>
    <tr><td><code>by_date</code></td><td>boolean</td><td>Default <code>false</code>. When <code>true</code>, sorts moved files into <code>&lt;Category&gt;/&lt;YYYY&gt;/&lt;MM&gt;/</code> subfolders based on <code>mtime</code> in the local timezone (while <code>history.jsonl</code> timestamps use UTC).</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>Duplicate detection internals</strong></summary>
<p>Running <code>--duplicates</code> performs a read-only recursive scan and never moves, renames, or deletes any file or folder.</p>
<ul>
  <li><strong>Pass 1 &mdash; metadata walk:</strong> Recursively inspects entries with <code>os.scandir()</code> and <code>lstat</code> without opening file contents. Hidden entries are skipped unless <code>--include-hidden</code> is passed. Every regular file (including 0-byte and sub-<code>--min-size</code> files) is still recorded in folder structural signatures so folder matching stays exact.</li>
  <li><strong><code>--min-size</code> filtering:</strong> Defaults to <code>1</code> byte so 0-byte files are excluded from standalone duplicate file groups (use <code>--min-size 0</code> to include them). Supports bare byte integers and unit suffixes (<code>B</code>, <code>K</code>/<code>KiB</code>, <code>KB</code>, <code>M</code>/<code>MiB</code>, <code>MB</code>, <code>G</code>/<code>GiB</code>, <code>GB</code>, <code>T</code>/<code>TiB</code>, <code>TB</code>).</li>
  <li><strong>Pass 2 &mdash; partial-hash pre-filter &amp; full SHA-256:</strong> Files are grouped by exact size first; unique sizes (fewer than 2 distinct inodes) are never read. For size collisions larger than 128 KiB (<code>131072</code> bytes), the scanner hashes the first 64 KiB + last 64 KiB first and runs full 1 MiB-chunk SHA-256 confirmation only on matching partial-hash buckets.</li>
  <li><strong>Safe opening &amp; stability checks:</strong> Files open with <code>os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK</code> to avoid symlink traversal and FIFO blocking. A full metadata signature <code>(st_dev, st_ino, st_mode, st_size, st_mtime_ns, st_ctime_ns)</code> is checked before reading, via <code>os.fstat</code> after reading, and again with <code>lstat</code>, alongside the Pass 1 <code>content_signature</code>, rejecting any file that changed mid-scan.</li>
  <li><strong>Hard-link alias deduplication:</strong> Matching file groups key entries by <code>(st_dev, st_ino)</code>. Extra directory entries pointing to the same inode are counted in <code>aliases_ignored</code> because they already share storage.</li>
  <li><strong>Canonical JSON folder digest:</strong> Subfolders are only content-hashed when 2 or more complete nonempty folders share the same structural signature. Child records are serialized with <code>json.dumps(records, ensure_ascii=True, separators=(",", ":"))</code> and hashed with SHA-256. Permissions and timestamps are excluded; folders containing skipped, unreadable, or changing entries are excluded from folder matching; empty folders contribute to their parent digest and stay out of standalone duplicate listings.</li>
  <li><strong>Sorting &amp; reclaimable totals:</strong> File and folder groups are sorted by reclaimable bytes descending (then first path ascending). The summary prints the non-overlapping file-level reclaimable total (<code>sum(size * (count - 1))</code> across file groups). Folder groups can overlap with each other and with file groups.</li>
  <li><strong>Progress reporting:</strong> Rate-limited progress updates (at most once per second) and CSV-mode errors write to <code>stderr</code> so machine-readable <code>stdout</code> stays clean for JSON and CSV output.</li>
</ul>
<p><strong>Structured output schemas:</strong></p>
<ul>
  <li><strong>JSON (<code>--format json</code>):</strong> Top-level object with <code>root</code>, <code>version</code>, <code>scanned_files</code>, <code>hashed_files</code>, <code>min_size</code>, <code>excluded_small</code>, <code>aliases_ignored</code>, <code>reclaimable_file_bytes</code>, <code>file_groups</code> (items: <code>size</code>, <code>count</code>, <code>reclaimable_bytes</code>, <code>sha256</code>, <code>paths</code>), <code>folder_groups</code> (items: <code>file_count</code>, <code>size_per_folder</code>, <code>count</code>, <code>reclaimable_bytes</code>, <code>digest</code>, <code>paths</code>), <code>skipped</code>, and <code>errors</code>. Folder <code>reclaimable_bytes</code> accounts for hard-linked inodes.</li>
  <li><strong>CSV (<code>--format csv</code>):</strong> Header row <code>kind,group,count,item_size_bytes,reclaimable_bytes,file_count,digest,path</code> with <code>kind</code> set to <code>file</code> or <code>folder</code>. Both JSON and CSV <code>folder_groups</code> include <code>reclaimable_bytes</code> (accounting for hard-linked inodes). Errors during CSV output are written to <code>stderr</code> so CSV <code>stdout</code> stays clean. CSV outputs exact paths; spreadsheet software may interpret filenames starting with <code>=</code>, <code>+</code>, <code>-</code>, <code>@</code>, tab, or CR as formulas.</li>
</ul>
</details>

<details>
<summary><strong>Undo journal, safety guarantees, CLI flags &amp; exit codes</strong></summary>
<p><strong>Move &amp; undo safety guarantees:</strong></p>
<ul>
  <li><strong>Pinned directory descriptors:</strong> <code>dir_fd</code>-pinned scanning and traversal cover <code>plan_moves</code>, <code>move_without_overwriting</code>, <code>--undo</code>, and Pass 1/Pass 2 of <code>--duplicates</code>. The target root, category folders, and nested <code>--by-date</code> (<code>&lt;Category&gt;/&lt;YYYY&gt;/&lt;MM&gt;/</code>) segments open or create step-by-step with <code>os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW</code>. Category or parent symlinks fail immediately.</li>
  <li><strong>TOCTOU re-stat &amp; collision retry:</strong> Moves compare <code>content_signature</code> (<code>st_dev, st_ino, st_mode, st_size, st_mtime_ns</code>) between preview and apply, retry with a fresh <code>dir_fd</code>-pinned name on <code>FileExistsError</code>, and re-stat both source and newly linked destination before calling <code>os.unlink</code>. On mismatch, the original entry is kept and an error prints.</li>
  <li><strong><code>NAME_MAX</code> / eCryptfs UTF-8 truncation:</strong> Collision naming appends <code> (2)</code>, <code> (3)</code>, and so on while keeping compound extensions and original capitalization intact (for example, <code>archive (2).tar.gz</code> and <code>PHOTO (2).JPG</code>). Stems are truncated cleanly on UTF-8 character boundaries to fit the filesystem's <code>f_namemax</code> byte limit (including shorter limits such as eCryptfs's 143-byte cap).</li>
  <li><strong>Private undo journal &amp; partial-undo tombstones:</strong> Successful applied runs append a JSONL record to <code>history.jsonl</code> (newly created parent directories use mode <code>0o700</code>, newly created files use mode <code>0o600</code>, existing files are tightened to mode <code>0o600</code> on append, and the file is opened with <code>O_NOFOLLOW | O_NONBLOCK</code>). Running <code>--undo</code> reverts moves in reverse order using the same <code>dir_fd</code>-pinned hard-link + signature check + unlink pipeline, never overwrites existing files, and removes empty directories created by the run deepest-first. If some reverts fail, an <code>undo_partial</code> tombstone records the reverted destinations so a retry skips already-reverted entries while keeping the run active. If interrupted with <code>KeyboardInterrupt</code> during <code>--apply</code>, already-completed moves are flushed to <code>history.jsonl</code>. Corrupt history lines emit a warning to <code>stderr</code> and are skipped.</li>
  <li><strong>Disk usage behavior:</strong> Moves require hard-link support on the same filesystem as the source folder. Because links share existing data blocks, organizing does not free disk space.</li>
</ul>
<table>
  <thead>
    <tr><th>Flag</th><th>Default</th><th>Description</th></tr>
  </thead>
  <tbody>
    <tr><td><code>--folder PATH</code></td><td>Config / XDG Downloads</td><td>Existing directory to organize, scan for duplicates, or filter runs when used with <code>--undo</code>.</td></tr>
    <tr><td><code>--config PATH</code></td><td><code>$XDG_CONFIG_HOME/file-organizer/config.json</code></td><td>Path to a JSON configuration file. Explicitly passed missing paths raise an error.</td></tr>
    <tr><td><code>--history-file PATH</code></td><td><code>$XDG_STATE_HOME/file-organizer/history.jsonl</code></td><td>Path to the JSONL undo journal.</td></tr>
    <tr><td><code>--apply</code></td><td>Off (preview)</td><td>Execute the planned hard-link moves. Mutually exclusive with <code>--undo</code> and <code>--duplicates</code>.</td></tr>
    <tr><td><code>--undo</code></td><td>Off</td><td>Revert the most recent undoable run in the journal. Mutually exclusive with <code>--apply</code> and <code>--duplicates</code>.</td></tr>
    <tr><td><code>--duplicates</code></td><td>Off</td><td>Run the read-only recursive duplicate file and folder report. Mutually exclusive with <code>--apply</code> and <code>--undo</code>.</td></tr>
    <tr><td><code>--dry-run</code></td><td>Off</td><td>Simulate <code>--apply</code> or <code>--undo</code> without modifying files or writing to the journal.</td></tr>
    <tr><td><code>--by-date</code></td><td>Off (or config <code>by_date</code>)</td><td>Bucket moved files into <code>&lt;Category&gt;/&lt;YYYY&gt;/&lt;MM&gt;/</code> based on file <code>mtime</code> (local timezone; <code>history.jsonl</code> timestamps use UTC).</td></tr>
    <tr><td><code>--summary-only</code></td><td>Off</td><td>Print counts and totals without listing individual file moves or skipped entries.</td></tr>
    <tr><td><code>--min-size SIZE</code></td><td><code>1</code> (or config <code>min_size</code>)</td><td>Minimum file size for duplicate file matching (e.g., <code>0</code>, <code>1024</code>, <code>1M</code>).</td></tr>
    <tr><td><code>--format {text,json,csv}</code></td><td><code>text</code></td><td>Output format for <code>--duplicates</code>.</td></tr>
    <tr><td><code>--exclude GLOB</code></td><td>Config <code>exclude</code></td><td>Glob pattern matching entry name or relative path to skip (repeatable).</td></tr>
    <tr><td><code>--include-hidden</code></td><td>Off</td><td>Include dotfiles and hidden folders during <code>--duplicates</code>.</td></tr>
    <tr><td><code>--version</code></td><td>-</td><td>Print <code>file-organizer 2.0.0</code> and exit.</td></tr>
    <tr><td><code>-h</code>, <code>--help</code></td><td>-</td><td>Show command-line usage and exit.</td></tr>
  </tbody>
</table>
<table>
  <thead>
    <tr><th>Exit Code</th><th>Meaning</th></tr>
  </thead>
  <tbody>
    <tr><td><code>0</code></td><td>Completed with zero errors.</td></tr>
    <tr><td><code>1</code></td><td>One or more filesystem, validation, history, or runtime errors occurred.</td></tr>
    <tr><td><code>2</code></td><td>Command-line argument validation error from <code>argparse</code> (for example, an invalid option or non-directory <code>--folder</code>).</td></tr>
    <tr><td><code>130</code></td><td>Interrupted by user (<code>KeyboardInterrupt</code>); during <code>--apply</code>, already-completed moves are flushed to <code>history.jsonl</code>.</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>Linux Mint integrations &amp; tests</strong></summary>
<p>Optional Linux Mint extras (<code>pipx</code> install instructions, starter config, Nemo right-click preview action, and weekly systemd user timer) are documented in <a href="contrib/README.md"><code>contrib/README.md</code></a>.</p>
<p>Run the automated test suite with Python's standard-library runner:</p>
<pre><code>python3 -m unittest discover -s tests -v</code></pre>
</details>

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.
