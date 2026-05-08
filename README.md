# retrocart

Authentic game ROM and disk cartridge emulator with bank switching, mappers, SRAM, spin-up, seek times, and the occasional click of death.

`retrocart` produces a single-file virtual cartridge image that simulates either:

- **GAME mode** — NES / SNES / GBA / Genesis / Master System / Game Gear / 32X / Sega Pico ROM carts, complete with mappers, PRG/CHR banks, and battery-backed SRAM.
- **DISK mode** — Iomega Zip / Jaz, LS-120 SuperDisk, SyQuest, Castlewood Orb, and RDX removable cartridges, with FAT16/FAT32 filesystems you can actually mount and use.

## Features

- Two completely separate operating modes (game and disk) sharing one CLI.
- 11+ game cart presets covering NROM, MMC1, MMC3, LoROM, HiROM, GBA, SMS, GG, Genesis, 32X and Pico.
- 9+ disk cart presets from 44 MB SyQuest up to 1 TB RDX.
- Optional FAT16 / FAT32 formatting for disk carts via `mkfs.fat`.
- Mount disk cartridges as real loopback block devices for `cp` / `ls` / `tar` workflows.
- Stream mode (stdin/stdout) for tape-style sequential backup and restore.
- Game cart SRAM read/write for save-file dump and restore.
- Authentic spin-up, seek and load delays per medium.
- Optional **click of death** failure simulation.
- Per-cartridge usage hours, write protection, and metadata header.
- Pure Python 3 — no third-party Python dependencies.

## Requirements

- Python 3.8+
- Linux (the disk-mount feature uses `losetup` and `mount`)
- Optional system tools (only needed for disk-cart filesystem features):
  - `dosfstools` — provides `mkfs.fat` / `mkfs.vfat`
  - `util-linux` — provides `losetup`, `mount`, `umount`
  - `sudo` / root privileges for `mount` and `umount` subcommands

## Installation

```bash
git clone https://github.com/fpucore/retrocart.git
cd retrocart
chmod +x retrocart.py

# Optional: put it on your PATH
mkdir -p ~/.local/bin
ln -s "$PWD/retrocart.py" ~/.local/bin/retrocart
```

## Usage

### List available cartridge types

```bash
retrocart list                # all carts
retrocart list --mode game    # game carts only
retrocart list --mode disk    # disk carts only
```

### Filesystem mode (typical for Zip / Jaz / LS-120 / SyQuest / RDX)

```bash
retrocart create backup.z100 --type zip100 --fs fat16
sudo retrocart mount backup.z100 /mnt/zip
cp ~/docs/*.txt /mnt/zip/
ls /mnt/zip/
sudo retrocart umount backup.z100 /mnt/zip
```

### Stream / archive mode (tape-style sequential access)

```bash
retrocart create archive.rdx --type rdx1tb
tar cf - ./docs | retrocart write archive.rdx
retrocart read archive.rdx | tar xf -
```

### Game cart usage

```bash
retrocart create zelda.nes --type nes-mmc1
retrocart sram zelda.nes --write 0 < save.sav
retrocart sram zelda.nes --read 0 --size 8192 > save.sav
```

### Failure simulation

```bash
retrocart set-fail backup.z100 --mode click
retrocart status backup.z100
```

## Commands

| Command     | Purpose                                              |
|-------------|------------------------------------------------------|
| `list`      | List supported cartridge types (filter with `--mode`) |
| `create`    | Create a new virtual cartridge                       |
| `status`    | Show cartridge metadata, capacity used, hours used   |
| `sram`      | Read or write game-cart SRAM (save data)             |
| `set-fail`  | Enable failure-mode simulation (e.g. click of death) |
| `write`     | Stream stdin into a disk cartridge                   |
| `read`      | Stream a disk cartridge to stdout                    |
| `mount`     | Mount a disk cartridge via loopback (requires root)  |
| `umount`    | Unmount a disk cartridge                             |
| `eject`     | Eject the cartridge (with realistic delay)           |

Run `retrocart <command> --help` for full options.

## Supported cartridge types

**Game carts:** `nes-nrom`, `nes-mmc1`, `nes-mmc3`, `snes-lorom`, `snes-hirom`, `gba`, `sms`, `gg`, `genesis`, `32x`, `pico`.

**Disk carts:** `syquest-44`, `syquest-200`, `zip100`, `zip250`, `jaz1g`, `jaz2g`, `ls120`, `orb2g`, `rdx1tb`.

## File format

Each cartridge is a single file beginning with the magic bytes `RETROCART\x01`, followed by a little-endian version (uint16), a header length (uint16), a JSON metadata header, and finally the raw cartridge payload (ROM + SRAM for game carts, raw block-device image for disk carts).

## License

Released under the [MIT License](LICENSE).

## Author

Chris McGimpsey-Jones (2026)

chrisjones.unixmen@gmail.com
