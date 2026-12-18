<p align="center">
  <img src="assets/banner.svg" alt="File Organizer for Linux banner: Preview-First CLI, Zero-Overwrite Hard-Link Moves, SHA-256 Duplicate Scanner" width="864"/>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Platform-Linux-1b2429?style=flat-square&logo=linux&logoColor=86be43&labelColor=11181c" alt="Platform: Linux"/>
  <img src="https://img.shields.io/badge/Python-3.10%2B-1b2429?style=flat-square&logo=python&logoColor=6ee7b7&labelColor=11181c" alt="Python 3.10+"/>
  <img src="https://img.shields.io/badge/Dependencies-Stdlib%20Only-1b2429?style=flat-square&labelColor=11181c&color=86be43" alt="Dependencies: Stdlib Only"/>
  <img src="https://img.shields.io/badge/Extensions-61%20%2B%20Others-1b2429?style=flat-square&labelColor=11181c&color=6ee7b7" alt="61 Extensions plus Others"/>
</p>

A preview-first Python command-line utility for Linux that organizes loose files into category folders and detects duplicate files and folders using SHA-256 hashing without deleting anything automatically.

## Highlights

| Feature | How It Works |
| --- | --- |
| **Preview-First Workflow** | Default execution prints the full move plan and leaves every file untouched until `--apply` is passed. |
| **Zero-Overwrite Hard-Link Moves** | Links each file inside a `dir_fd`-pinned category folder, re-stats source and destination, and unlinks the original entry without copying file data. |
| **Compound Extension Routing** | Matches 61 extensions longest-first so `.tar.gz`, `.tar.bz2`, `.tar.xz`, and `.tar.zst` sort cleanly into `Archives` while preserving original case on rename. |
| **Read-Only SHA-256 Duplicate Scanner** | Recursively hashes regular files and computes canonical JSON digests for subfolders while ignoring hard-link aliases in file groups. |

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

```bash
# Preview loose files in ~/Downloads (default target; makes zero changes)
python3 file_organizer.py

# Apply the previewed moves
python3 file_organizer.py --apply

# Run a read-only duplicate file and folder report
python3 file_organizer.py --duplicates

# Target a specific directory
python3 file_organizer.py --folder "/path/to/folder"
python3 file_organizer.py --folder "/path/to/folder" --duplicates

# Display all command-line options
python3 file_organizer.py --help
```

`--apply` and `--duplicates` are mutually exclusive flags.

<p align="center">
  <img src="assets/terminal-demo.svg" alt="Mint-themed terminal showing illustrative preview moves, skipped entries, intact directory, and duplicate scan ignoring hard-link aliases" width="864"/>
</p>

## Technical Reference

<details>
<summary><strong>All 61 extensions &amp; skip rules</strong></summary>
<p>Extensions are sorted by length descending before matching so compound archive extensions match before single-dot suffixes. Any regular file that matches zero listed extensions routes to <code>Others</code>.</p>
<table>
  <thead>
    <tr><th>Category Folder</th><th>Count</th><th>Extensions</th></tr>
  </thead>
  <tbody>
    <tr><td><code>Documents</code></td><td>16</td><td><code>.pdf</code> <code>.doc</code> <code>.docx</code> <code>.odt</code> <code>.txt</code> <code>.md</code> <code>.rtf</code> <code>.xls</code> <code>.xlsx</code> <code>.ods</code> <code>.csv</code> <code>.tsv</code> <code>.ppt</code> <code>.pptx</code> <code>.odp</code> <code>.epub</code></td></tr>
    <tr><td><code>Images</code></td><td>12</td><td><code>.jpg</code> <code>.jpeg</code> <code>.png</code> <code>.gif</code> <code>.webp</code> <code>.svg</code> <code>.bmp</code> <code>.tif</code> <code>.tiff</code> <code>.avif</code> <code>.heic</code> <code>.ico</code></td></tr>
    <tr><td><code>Videos</code></td><td>9</td><td><code>.mp4</code> <code>.mov</code> <code>.avi</code> <code>.mkv</code> <code>.webm</code> <code>.m4v</code> <code>.mpeg</code> <code>.mpg</code> <code>.wmv</code></td></tr>
    <tr><td><code>Music</code></td><td>9</td><td><code>.mp3</code> <code>.wav</code> <code>.flac</code> <code>.ogg</code> <code>.opus</code> <code>.aac</code> <code>.m4a</code> <code>.wma</code> <code>.aiff</code></td></tr>
    <tr><td><code>Archives</code></td><td>15</td><td><code>.tar.gz</code> <code>.tar.bz2</code> <code>.tar.xz</code> <code>.tar.zst</code> <code>.zip</code> <code>.rar</code> <code>.7z</code> <code>.tar</code> <code>.tgz</code> <code>.tbz2</code> <code>.txz</code> <code>.gz</code> <code>.bz2</code> <code>.xz</code> <code>.zst</code></td></tr>
    <tr><td><code>Others</code></td><td>Fallback</td><td>Regular files outside the 61 extensions above</td></tr>
  </tbody>
</table>
<p><strong>Skip rules during organization:</strong></p>
<ul>
  <li>Symbolic links (<code>symbolic link</code>)</li>
  <li>Hidden entries / dotfiles starting with <code>.</code> (<code>hidden entry</code>)</li>
  <li>The organizer script itself (<code>file_organizer.py</code> or matching resolved path)</li>
  <li>Non-regular files such as FIFOs, sockets, and device nodes (<code>not a regular file</code>)</li>
  <li>8 unfinished or temporary suffixes: <code>.part</code> <code>.partial</code> <code>.crdownload</code> <code>.download</code> <code>.tmp</code> <code>.temp</code> <code>.swp</code> <code>.swx</code></li>
  <li>Existing directories stay intact in place (neither moved nor listed as skipped)</li>
</ul>
<p>Printed skipped-entry notes are capped at 20 lines, followed by <code>... and N more</code> when additional entries were skipped.</p>
</details>

<details>
<summary><strong>Duplicate detection internals</strong></summary>
<p>Running <code>--duplicates</code> performs a read-only recursive scan and never moves, renames, or deletes any file or folder.</p>
<ul>
  <li><strong>Safe file opening:</strong> Files open with <code>os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK</code> to avoid symlink traversal and prevent blocking on named pipes (FIFOs).</li>
  <li><strong>Stability checks:</strong> Each file is read in 1 MiB chunks for SHA-256 hashing. A full metadata signature <code>(st_dev, st_ino, st_mode, st_size, st_mtime_ns, st_ctime_ns)</code> is checked before hashing, via <code>os.fstat</code> after reading, and again with <code>lstat</code> to reject files that changed mid-scan.</li>
  <li><strong>Hard-link alias deduplication:</strong> Matching file groups key entries by <code>(st_dev, st_ino)</code>. Extra directory entries pointing to the same inode are counted as ignored aliases because they already share storage.</li>
  <li><strong>Canonical JSON folder digest:</strong> Subfolder records store child types, names, sizes, and child digests serialized with <code>json.dumps(records, ensure_ascii=True, separators=(",", ":"))</code> and hashed with SHA-256. Permissions and timestamps are excluded from folder matching.</li>
  <li><strong>Completeness rule:</strong> If a folder contains any skipped or unreadable entry, or changes during the scan, it is excluded from duplicate folder matching. Empty folders contribute to their parent digest and stay out of standalone duplicate folder listings.</li>
  <li><strong>Progress &amp; overlap note:</strong> Progress prints to <code>stderr</code> every 100 scanned files. Nested duplicate folder groups can overlap, so displayed group sizes should never be summed as reclaimable disk space.</li>
</ul>
</details>

<details>
<summary><strong>Safety guarantees, CLI flags &amp; exit codes</strong></summary>
<p><strong>Move safety guarantees:</strong></p>
<ul>
  <li><strong>Pinned directory descriptors:</strong> Both the target root and each category folder open with <code>os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW</code>. Category symlinks raise an error immediately.</li>
  <li><strong>TOCTOU re-stat checks:</strong> Moves compare <code>content_signature</code> (<code>st_dev, st_ino, st_mode, st_size, st_mtime_ns</code>) between preview and apply, then re-stat both source and newly linked destination before calling <code>os.unlink</code>. On mismatch, the original entry is kept and an error prints.</li>
  <li><strong>Collision naming:</strong> When a destination filename already exists or is reserved by an earlier planned move, the script appends <code> (2)</code>, <code> (3)</code>, and so on while keeping compound extensions and original capitalization intact (for example, <code>archive (2).tar.gz</code> and <code>PHOTO (2).JPG</code>).</li>
  <li><strong>Disk usage behavior:</strong> Moves require hard-link support on the same filesystem as the source folder. Because links share existing data blocks, organizing does not free disk space.</li>
</ul>
<table>
  <thead>
    <tr><th>Flag</th><th>Default</th><th>Description</th></tr>
  </thead>
  <tbody>
    <tr><td><code>--folder PATH</code></td><td><code>~/Downloads</code></td><td>Existing directory to organize or scan for duplicates.</td></tr>
    <tr><td><code>--apply</code></td><td>Off (preview)</td><td>Execute the planned hard-link moves. Mutually exclusive with <code>--duplicates</code>.</td></tr>
    <tr><td><code>--duplicates</code></td><td>Off</td><td>Run the read-only recursive duplicate file and folder report. Mutually exclusive with <code>--apply</code>.</td></tr>
    <tr><td><code>-h</code>, <code>--help</code></td><td>-</td><td>Show command-line usage and exit.</td></tr>
  </tbody>
</table>
<table>
  <thead>
    <tr><th>Exit Code</th><th>Meaning</th></tr>
  </thead>
  <tbody>
    <tr><td><code>0</code></td><td>Completed with zero errors.</td></tr>
    <tr><td><code>1</code></td><td>One or more filesystem, validation, or runtime errors occurred.</td></tr>
    <tr><td><code>130</code></td><td>Interrupted by user (<code>KeyboardInterrupt</code>).</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>Limitations &amp; roadmap</strong></summary>
<p><strong>Current limitations:</strong></p>
<ul>
  <li>File categories and extensions are defined inside <code>file_organizer.py</code>.</li>
  <li>Move operations target Linux filesystems that support same-filesystem hard links.</li>
  <li>Duplicate scans hash full file contents, so large directory trees take longer to process.</li>
  <li>Duplicate reports require manual inspection and removal decisions.</li>
</ul>
<p><strong>Planned improvements:</strong></p>
<ul>
  <li>Move category definitions into a user-editable configuration file.</li>
  <li>Add structured export support for duplicate reports.</li>
  <li>Add an automated test suite covering collisions, compound extensions, symlinks, and duplicate digests.</li>
  <li>Package the script as an installable shell command.</li>
</ul>
</details>

## License

No license file has been added to this repository yet. Until one is selected, the code remains under standard copyright protection.
