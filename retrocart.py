#!/usr/bin/env python3
"""
retrocart v1.1.8 - Authentic game ROM + disk cartridge emulator
Emulates bank switching, mappers, SRAM, spin-up, seek times, and click of death.

Modes:
  GAME: NES/SNES/GBA/Genesis/Master System ROM carts with mappers, banks, SRAM
  DISK: Zip/Jaz/LS-120/SyQuest/RDX/Orb block devices with FAT16/32

Disk cartridges support two access methods:
  Filesystem mode - mount the cartridge and use normal file commands (cp, ls, etc.)
    Best for: Zip, Jaz, LS-120, SyQuest, RDX (removable disks with FAT filesystems)
  Stream mode    - pipe data in/out via stdin/stdout (like a tape drive)
    Best for: raw backup images, tape-style sequential access

Filesystem mode (typical for Zip/Jaz/LS-120/SyQuest/RDX disks):
  retrocart create backup.z100 --type zip100 --fs fat16
  sudo retrocart mount backup.z100 /mnt/zip
  cp ~/docs/*.txt /mnt/zip/
  sudo retrocart umount backup.z100 /mnt/zip

Stream/archive mode (tape-style sequential access):
  retrocart create archive.rdx --type rdx1tb
  tar cf - ./docs | retrocart write archive.rdx
  retrocart read archive.rdx | tar xf -

Game cart usage:
  retrocart create zelda.nes --type nes-mmc1
  retrocart sram zelda.nes --write 0 < save.sav
  retrocart sram zelda.nes --read 0 --size 8192 > save.sav
"""
import os
import sys
import time
import json
import struct
import argparse
import random
import shutil
import subprocess
import tempfile
from datetime import datetime
from typing import List, Dict, Optional

try:
    import signal
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
except (AttributeError, ValueError):
    pass

MB = 1024 * 1024
GB = 1024 * MB
TB = 1024 * GB

CART_SPECS = {
    # ===== NINTENDO GAME MODE =====
    "nes-nrom": {
        "mode": "game", "system": "nes",
        "size": 40 * 1024, "banks_prg": 2, "bank_size_prg": 16 * 1024,
        "banks_chr": 1, "bank_size_chr": 8 * 1024, "sram": 0,
        "mapper": 0, "load_time": 0,
        "label": "NES NROM 40KB", "era": "1985-1989"
    },
    "nes-mmc1": {
        "mode": "game", "system": "nes",
        "size": 512 * 1024, "banks_prg": 32, "bank_size_prg": 16 * 1024,
        "banks_chr": 16, "bank_size_chr": 8 * 1024, "sram": 8 * 1024,
        "mapper": 1, "load_time": 0,
        "label": "NES MMC1 512KB + 8KB SRAM", "era": "1987-1994"
    },
    "nes-mmc3": {
        "mode": "game", "system": "nes",
        "size": 512 * 1024, "banks_prg": 64, "bank_size_prg": 8 * 1024,
        "banks_chr": 256, "bank_size_chr": 1 * 1024, "sram": 8 * 1024,
        "mapper": 4, "load_time": 0,
        "label": "NES MMC3 512KB + 8KB SRAM", "era": "1988-1994"
    },
    "snes-lorom": {
        "mode": "game", "system": "snes",
        "size": 4 * MB, "banks_prg": 128, "bank_size_prg": 32 * 1024,
        "sram": 32 * 1024, "mapper": "lorom", "load_time": 0,
        "label": "SNES LoROM 4MB + 32KB SRAM", "era": "1991-1996"
    },
    "snes-hirom": {
        "mode": "game", "system": "snes",
        "size": 4 * MB, "banks_prg": 64, "bank_size_prg": 64 * 1024,
        "sram": 32 * 1024, "mapper": "hirom", "load_time": 0,
        "label": "SNES HiROM 4MB + 32KB SRAM", "era": "1991-1996"
    },
    "gba": {
        "mode": "game", "system": "gba",
        "size": 32 * MB, "banks_prg": 1, "bank_size_prg": 32 * MB,
        "sram": 128 * 1024, "mapper": "gba", "load_time": 0,
        "label": "GBA 32MB + 128KB Save", "era": "2001-2008"
    },
    # ===== SEGA GAME MODE =====
    "sms": {
        "mode": "game", "system": "sms",
        "size": 1 * MB, "banks_prg": 64, "bank_size_prg": 16 * 1024,
        "sram": 32 * 1024, "mapper": "sega",
        "load_time": 0,
        "label": "Master System 1MB + 32KB SRAM", "era": "1986-1996"
    },
    "gg": {
        "mode": "game", "system": "gg",
        "size": 1 * MB, "banks_prg": 64, "bank_size_prg": 16 * 1024,
        "sram": 32 * 1024, "mapper": "sega",
        "load_time": 0,
        "label": "Game Gear 1MB + 32KB SRAM", "era": "1990-1997"
    },
    "genesis": {
        "mode": "game", "system": "genesis",
        "size": 4 * MB, "banks_prg": 1, "bank_size_prg": 4 * MB,
        "sram": 64 * 1024, "mapper": "sega_md",
        "load_time": 0,
        "label": "Genesis 4MB + 64KB Save", "era": "1988-1997"
    },
    "32x": {
        "mode": "game", "system": "32x",
        "size": 4 * MB, "banks_prg": 1, "bank_size_prg": 4 * MB,
        "sram": 256 * 1024, "mapper": "32x",
        "load_time": 0,
        "label": "32X 4MB + 256KB Save", "era": "1994-1996"
    },
    "pico": {
        "mode": "game", "system": "pico",
        "size": 4 * MB, "banks_prg": 1, "bank_size_prg": 4 * MB,
        "sram": 0, "mapper": "pico",
        "load_time": 0,
        "label": "Sega Pico 4MB", "era": "1993-1998"
    },
    # ===== DISK MODE =====
    "syquest-44": {
        "mode": "disk", "capacity": 44 * MB, "block_size": 512,
        "spin_up": 4, "seek": 0.028, "read_bps": 600_000, "write_bps": 600_000,
        "load_time": 6, "eject_time": 4,
        "label": "SyQuest SQ400 44MB", "era": "1988-1992"
    },
    "syquest-200": {
        "mode": "disk", "capacity": 200 * MB, "block_size": 512,
        "spin_up": 5, "seek": 0.020, "read_bps": 1_500_000, "write_bps": 1_500_000,
        "load_time": 8, "eject_time": 5,
        "label": "SyQuest SQ5200 200MB", "era": "1994-1997"
    },
    "zip100": {
        "mode": "disk", "capacity": 100 * MB, "block_size": 512,
        "spin_up": 3, "seek": 0.029, "read_bps": 1_400_000, "write_bps": 1_400_000,
        "load_time": 5, "eject_time": 3,
        "label": "Iomega Zip 100MB", "era": "1994-1998"
    },
    "zip250": {
        "mode": "disk", "capacity": 250 * MB, "block_size": 512,
        "spin_up": 3, "seek": 0.029, "read_bps": 2_400_000, "write_bps": 2_400_000,
        "load_time": 5, "eject_time": 3,
        "label": "Iomega Zip 250MB", "era": "1998-2002"
    },
    "jaz1g": {
        "mode": "disk", "capacity": 1 * GB, "block_size": 512,
        "spin_up": 4, "seek": 0.012, "read_bps": 5_400_000, "write_bps": 5_400_000,
        "load_time": 6, "eject_time": 4,
        "label": "Iomega Jaz 1GB", "era": "1995-2002"
    },
    "jaz2g": {
        "mode": "disk", "capacity": 2 * GB, "block_size": 512,
        "spin_up": 4, "seek": 0.012, "read_bps": 7_350_000, "write_bps": 7_350_000,
        "load_time": 6, "eject_time": 4,
        "label": "Iomega Jaz 2GB", "era": "1998-2002"
    },
    "ls120": {
        "mode": "disk", "capacity": 120 * MB, "block_size": 512,
        "spin_up": 2, "seek": 0.075, "read_bps": 565_000, "write_bps": 565_000,
        "load_time": 4, "eject_time": 2,
        "label": "LS-120 SuperDisk 120MB", "era": "1996-2000"
    },
    "orb2g": {
        "mode": "disk", "capacity": int(2.2 * GB), "block_size": 512,
        "spin_up": 5, "seek": 0.012, "read_bps": 12_200_000, "write_bps": 12_200_000,
        "load_time": 7, "eject_time": 5,
        "label": "Castlewood Orb 2.2GB", "era": "1999-2001"
    },
    "rdx1tb": {
        "mode": "disk", "capacity": 1 * TB, "block_size": 4096,
        "spin_up": 8, "seek": 0.008, "read_bps": 45_000_000, "write_bps": 45_000_000,
        "load_time": 10, "eject_time": 6,
        "label": "RDX 1TB", "era": "2004-present"
    }
}

MAGIC = b"RETROCART\x01"
VERSION = 1

class CartError(Exception):
    pass

class VirtualCart:
    def __init__(self, path: str):
        self.path = path
        self.cart_type = "zip100"
        self.spec = CART_SPECS[self.cart_type]
        self.mode = self.spec["mode"]
        self.position = 0
        self.loaded = False
        self.data = bytearray()
        self.sram = bytearray()
        self.created = ""
        self.label = ""
        self.write_protect = False
        self.hours_used = 0.0
        self.fail_mode: Optional[str] = None
        self.loop_dev: Optional[str] = None
        self.header_size = 0

    @classmethod
    def create(cls, path: str, cart_type: str = "zip100", label: str = "", fs: Optional[str] = None) -> "VirtualCart":
        if cart_type not in CART_SPECS:
            raise CartError(f"Unknown cart type: {cart_type}. Run 'retrocart list' for options.")
        c = cls(path)
        c.cart_type = cart_type
        c.spec = CART_SPECS[cart_type]
        c.mode = c.spec["mode"]
        c.label = label or os.path.basename(path)
        c.created = datetime.now().isoformat(timespec="seconds")

        if c.mode == "game":
            c.data = bytearray(c.spec["size"])
            c.sram = bytearray(c.spec.get("sram", 0))
        else: # disk
            c.data = bytearray(c.spec["capacity"])
            if fs == "fat16" and c.spec["capacity"] <= 2*GB:
                c._format_fat16()
            elif fs == "fat32":
                c._format_fat32()

        c.save()
        return c

    def _mkfs_fat(self, fat_type: str):
        mkfs_bin = shutil.which("mkfs.fat") or shutil.which("mkfs.vfat")
        if not mkfs_bin:
            raise CartError("mkfs.fat/mkfs.vfat not found. Install dosfstools.")

        capacity = self.spec["capacity"]
        with tempfile.NamedTemporaryFile(prefix="retrocart-fs-", suffix=".img", delete=False) as tmpf:
            tmp_path = tmpf.name

        try:
            with open(tmp_path, "wb") as f:
                f.truncate(capacity)

            cmd = [mkfs_bin, "-F", fat_type, "-I", tmp_path]
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0:
                stderr = result.stderr.strip() or result.stdout.strip()
                raise CartError(f"{os.path.basename(mkfs_bin)} failed: {stderr}")

            with open(tmp_path, "rb") as f:
                formatted = f.read()
            if len(formatted) != capacity:
                raise CartError(
                    f"Formatted image size mismatch: got {len(formatted)}, expected {capacity}"
                )
            self.data[:] = formatted
            print(f"Formatted as FAT{fat_type}", file=sys.stderr)
        finally:
            try:
                os.unlink(tmp_path)
            except FileNotFoundError:
                pass

    def _format_fat16(self):
        self._mkfs_fat("16")

    def _format_fat32(self):
        self._mkfs_fat("32")

    def _load_header(self):
        if not os.path.exists(self.path):
            raise CartError(f"Cartridge not found: {self.path}")
        with open(self.path, "rb") as f:
            magic_len = len(MAGIC)
            magic = f.read(magic_len)
            if magic != MAGIC:
                raise CartError("Not a retrocart image")
            version, hdr_len = struct.unpack("<HH", f.read(4))
            if version != VERSION:
                raise CartError(f"Unsupported version {version}")
            hdr = json.loads(f.read(hdr_len))
            self.header_size = magic_len + 4 + hdr_len
            self.cart_type = hdr["type"]
            self.spec = CART_SPECS[self.cart_type]
            self.mode = self.spec["mode"]
            self.label = hdr["label"]
            self.created = hdr["created"]
            self.write_protect = hdr.get("write_protect", False)
            self.hours_used = hdr.get("hours_used", 0.0)
            self.fail_mode = hdr.get("fail_mode")

            if self.mode == "game":
                sram_size = hdr.get("sram_size", 0)
                self.data = bytearray(f.read(self.spec["size"]))
                self.sram = bytearray(f.read(sram_size))
            else:
                self.data = bytearray(f.read(self.spec["capacity"]))

    def load(self):
        self._load_header()
        if self.spec['load_time'] > 0:
            print(f"Loading {self.spec['label']}... {self.spec['load_time']}s", file=sys.stderr)
            sys.stderr.flush()
            time.sleep(self.spec['load_time'])
        self.loaded = True
        self.position = 0

        if self.mode == "disk" and self.spec.get('spin_up', 0) > 0:
            print(f"Spin-up... {self.spec['spin_up']}s", file=sys.stderr)
            time.sleep(self.spec['spin_up'])

        if self.fail_mode == "click" and random.random() < 0.1:
            raise CartError("CLICK OF DEATH: Head crash detected. Cartridge unrecoverable. *click* *click* *click*")

    def save(self):
        hdr = {
            "type": self.cart_type,
            "label": self.label,
            "created": self.created,
            "write_protect": self.write_protect,
            "hours_used": self.hours_used,
            "fail_mode": self.fail_mode,
            "sram_size": len(self.sram) if self.mode == "game" else 0
        }
        hdr_bytes = json.dumps(hdr).encode()
        self.header_size = len(MAGIC) + 4 + len(hdr_bytes)
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(MAGIC)
            f.write(struct.pack("<HH", VERSION, len(hdr_bytes)))
            f.write(hdr_bytes)
            f.write(self.data)
            if self.mode == "game":
                f.write(self.sram)
        os.replace(tmp, self.path)

    def _check_loaded(self):
        if not self.loaded:
            raise CartError("No cartridge loaded")

    def _get_fs_usage_bytes(self) -> Optional[int]:
        """Get actual filesystem usage in bytes for DISK mode cartridges.

        Strategy (in order):
        1. Parse the FAT filesystem directly from self.data (works always,
           no root or mount required).
        2. If already mounted, query ``df`` for the mountpoint.
        3. If not mounted and direct parse failed, attempt a temporary
           read-only mount via loop device, query ``df``, and clean up.

        Returns the number of *used* bytes on the filesystem, or ``None``
        if usage could not be determined (caller falls back to self.position).
        """
        if self.mode != "disk":
            return None

        # --- 1. Direct FAT parsing from self.data (preferred) -------------
        fat_used = self._parse_fat_usage()
        if fat_used is not None:
            return fat_used

        # --- 2. Check if already mounted via /proc/mounts -----------------
        cart_real = os.path.realpath(self.path)
        existing_mountpoint = None
        try:
            with open("/proc/mounts", "r") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2:
                        dev = parts[0]
                        mp = parts[1]
                        if dev.startswith("/dev/loop"):
                            try:
                                info = subprocess.run(
                                    ["losetup", dev],
                                    capture_output=True, text=True, timeout=5,
                                )
                                if info.returncode == 0 and cart_real in info.stdout:
                                    existing_mountpoint = mp
                                    break
                            except Exception:
                                continue
        except Exception:
            pass

        if existing_mountpoint:
            return self._df_used_bytes(existing_mountpoint)

        # --- 3. Temporary mount via loop device (needs root) --------------
        if self.header_size <= 0:
            return None
        tmpdir = None
        loop_dev = None
        try:
            tmpdir = tempfile.mkdtemp(prefix="retrocart_status_")
            result = subprocess.run(
                ["losetup", "-f", "--show",
                 "--offset", str(self.header_size),
                 "--sizelimit", str(len(self.data)),
                 self.path],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode != 0:
                return None
            loop_dev = result.stdout.strip()
            result = subprocess.run(
                ["mount", "-o", "ro", loop_dev, tmpdir],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode != 0:
                return None
            return self._df_used_bytes(tmpdir)
        except Exception:
            return None
        finally:
            if tmpdir:
                try:
                    subprocess.run(["umount", tmpdir],
                                   capture_output=True, timeout=10)
                except Exception:
                    pass
                try:
                    os.rmdir(tmpdir)
                except Exception:
                    pass
            if loop_dev:
                try:
                    subprocess.run(["losetup", "-d", loop_dev],
                                   capture_output=True, timeout=10)
                except Exception:
                    pass

    def _parse_fat_usage(self) -> Optional[int]:
        """Parse FAT12/16/32 filesystem from self.data and count used clusters.

        Returns used bytes or None if self.data doesn't contain a valid FAT.
        """
        d = self.data
        if len(d) < 512:
            return None
        try:
            # --- Boot sector fields common to FAT12/16/32 -----------------
            bytes_per_sector = struct.unpack_from("<H", d, 11)[0]
            sectors_per_cluster = d[13]
            reserved_sectors = struct.unpack_from("<H", d, 14)[0]
            num_fats = d[16]
            root_entry_count = struct.unpack_from("<H", d, 17)[0]
            total_sectors_16 = struct.unpack_from("<H", d, 19)[0]
            fat_size_16 = struct.unpack_from("<H", d, 22)[0]
            total_sectors_32 = struct.unpack_from("<I", d, 32)[0]

            if bytes_per_sector == 0 or sectors_per_cluster == 0:
                return None
            # Sanity: bytes_per_sector must be a power of 2, 512..4096
            if bytes_per_sector not in (512, 1024, 2048, 4096):
                return None

            # FAT32 specific
            if fat_size_16 == 0:
                fat_size_32 = struct.unpack_from("<I", d, 36)[0]
                fat_size = fat_size_32
            else:
                fat_size = fat_size_16

            total_sectors = total_sectors_16 if total_sectors_16 != 0 else total_sectors_32
            if total_sectors == 0 or fat_size == 0:
                return None

            root_dir_sectors = ((root_entry_count * 32) + (bytes_per_sector - 1)) // bytes_per_sector
            data_start_sector = reserved_sectors + (num_fats * fat_size) + root_dir_sectors
            data_sectors = total_sectors - data_start_sector
            if data_sectors <= 0:
                return None
            total_clusters = data_sectors // sectors_per_cluster
            cluster_size = sectors_per_cluster * bytes_per_sector

            # Determine FAT type by cluster count (official Microsoft rules)
            if total_clusters < 4085:
                fat_type = 12
            elif total_clusters < 65525:
                fat_type = 16
            else:
                fat_type = 32

            # --- Read the FAT and count used clusters ---------------------
            fat_offset = reserved_sectors * bytes_per_sector
            used_clusters = 0

            if fat_type == 12:
                for cl in range(2, total_clusters + 2):
                    byte_idx = fat_offset + (cl * 3) // 2
                    if byte_idx + 1 >= len(d):
                        break
                    val = struct.unpack_from("<H", d, byte_idx)[0]
                    if cl & 1:
                        val >>= 4
                    else:
                        val &= 0x0FFF
                    if val != 0 and val < 0xFF0:
                        used_clusters += 1
                    elif val >= 0xFF8:
                        used_clusters += 1  # end-of-chain = used
            elif fat_type == 16:
                for cl in range(2, total_clusters + 2):
                    off = fat_offset + cl * 2
                    if off + 1 >= len(d):
                        break
                    val = struct.unpack_from("<H", d, off)[0]
                    if val != 0 and val < 0xFFF0:
                        used_clusters += 1
                    elif val >= 0xFFF8:
                        used_clusters += 1  # end-of-chain = used
            elif fat_type == 32:
                for cl in range(2, total_clusters + 2):
                    off = fat_offset + cl * 4
                    if off + 3 >= len(d):
                        break
                    val = struct.unpack_from("<I", d, off)[0] & 0x0FFFFFFF
                    if val != 0 and val < 0x0FFFFFF0:
                        used_clusters += 1
                    elif val >= 0x0FFFFFF8:
                        used_clusters += 1  # end-of-chain = used

            return used_clusters * cluster_size
        except Exception:
            return None

    @staticmethod
    def _df_used_bytes(mountpoint: str) -> Optional[int]:
        """Run ``df`` on *mountpoint* and return the used bytes, or None."""
        try:
            result = subprocess.run(
                ["df", "-B1", "--output=used", mountpoint],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode != 0:
                return None
            lines = result.stdout.strip().splitlines()
            if len(lines) >= 2:
                return int(lines[-1].strip())
        except Exception:
            pass
        return None

    def status(self):
        self._check_loaded()
        if self.mode == "game":
            size = self.spec['size']
            size_disp = f"{size/1024:.0f}KB" if size < MB else f"{size/MB:.0f}MB"
            print(f"retrocart status: {self.label}")
            print(f" Type: {self.spec['label']}")
            print(f" Mode: GAME")
            print(f" System: {self.spec['system'].upper()}")
            print(f" Era: {self.spec['era']}")
            print(f" ROM Size: {size_disp}")
            print(f" Mapper: {self.spec['mapper']}")
            print(f" SRAM: {self.spec.get('sram', 0)/1024:.0f}KB")
            print(f" Banks: {self.spec.get('banks_prg', 1)} PRG")
        else:
            cap = self.spec['capacity']
            cap_disp = f"{cap/TB:.1f}TB" if cap >= TB else f"{cap/GB:.0f}GB" if cap >= GB else f"{cap/MB:.0f}MB"
            speed = self.spec['read_bps']
            speed_disp = f"{speed/MB:.1f}MB/s" if speed >= MB else f"{speed/1024:.0f}KB/s"
            # Determine used space – prefer real filesystem usage for FAT
            # cartridges; fall back to stream position for raw/stream mode.
            fs_used = self._get_fs_usage_bytes()
            if fs_used is not None:
                used_bytes = fs_used
            else:
                used_bytes = self.position
            if used_bytes >= GB:
                used_disp = f"{used_bytes/GB:.2f}GB"
            elif used_bytes >= MB:
                used_disp = f"{used_bytes/MB:.2f}MB"
            elif used_bytes >= 1024:
                used_disp = f"{used_bytes/1024:.2f}KB"
            else:
                used_disp = f"{used_bytes}B"
            print(f"retrocart status: {self.label}")
            print(f" Type: {self.spec['label']}")
            print(f" Mode: DISK")
            print(f" Era: {self.spec['era']}")
            print(f" Capacity: {cap_disp}")
            print(f" Speed: {speed_disp}")
            print(f" Spin-up: {self.spec.get('spin_up', 0)}s")
            print(f" Seek: {self.spec.get('seek', 0)*1000:.0f}ms")
            print(f" Used: {used_disp} of {cap_disp}")
            print(f" Write Protect: {self.write_protect}")
        print(f" Hours Used: {self.hours_used:.2f}")
        if self.fail_mode == "click":
            print(" *** CLICK OF DEATH ENABLED ***")

    def write_sram(self, offset: int, data: bytes):
        self._check_loaded()
        if self.mode!= "game":
            raise CartError("SRAM only available on game cartridges")
        if self.write_protect:
            raise CartError("Cartridge is write protected")
        if offset + len(data) > len(self.sram):
            raise CartError(f"SRAM overflow: {offset + len(data)} > {len(self.sram)}")
        self.sram[offset:offset+len(data)] = data
        self.save()
        print(f"Wrote {len(data)} bytes to SRAM at ${offset:04X}", file=sys.stderr)

    def read_sram(self, offset: int, size: int) -> bytes:
        self._check_loaded()
        if self.mode!= "game":
            raise CartError("SRAM only available on game cartridges")
        return bytes(self.sram[offset:offset+size])

    def read_stream(self, stream, count=None):
        self._check_loaded()
        if self.mode!= "disk":
            raise CartError("Stream read only available on disk cartridges")
        bytes_read = 0
        start = time.time()
        try:
            while True:
                remaining = len(self.data) - self.position
                if remaining == 0:
                    break
                if count and bytes_read >= count:
                    break
                chunk_size = min(self.spec["block_size"], remaining)
                if count:
                    chunk_size = min(chunk_size, count - bytes_read)
                chunk = self.data[self.position:self.position + chunk_size]
                if not chunk:
                    break
                try:
                    stream.write(chunk)
                    stream.flush()
                except BrokenPipeError:
                    break
                self.position += len(chunk)
                bytes_read += len(chunk)
                if self.spec["read_bps"] > 0:
                    time.sleep(len(chunk) / self.spec["read_bps"])
                if sys.stderr.isatty():
                    elapsed = time.time() - start
                    rate = bytes_read / elapsed if elapsed > 0 else 0
                    print(f"\rRead {bytes_read/MB:.2f} MB @ {rate/MB:.1f} MB/s...",
                          end="", file=sys.stderr, flush=True)
        except KeyboardInterrupt:
            print("\nRead aborted", file=sys.stderr)
        finally:
            if sys.stderr.isatty():
                print(file=sys.stderr)
            self.hours_used += (time.time() - start) / 3600.0

    def write_stream(self, stream):
        self._check_loaded()
        if self.mode!= "disk":
            raise CartError("Stream write only available on disk cartridges")
        if self.write_protect:
            raise CartError("Cartridge is write protected")

        self.position = 0
        bytes_written = 0
        start = time.time()
        try:
            while True:
                chunk = stream.read(self.spec["block_size"])
                if not chunk:
                    break
                if self.position + len(chunk) > self.spec["capacity"]:
                    raise CartError("End of cartridge")
                self.data[self.position:self.position + len(chunk)] = chunk
                self.position += len(chunk)
                bytes_written += len(chunk)
                if self.spec["write_bps"] > 0:
                    time.sleep(len(chunk) / self.spec["write_bps"])
                if sys.stderr.isatty():
                    elapsed = time.time() - start
                    rate = bytes_written / elapsed if elapsed > 0 else 0
                    print(f"\rWrote {bytes_written/MB:.2f} MB @ {rate/MB:.1f} MB/s...",
                          end="", file=sys.stderr, flush=True)
        except KeyboardInterrupt:
            print("\nWrite aborted", file=sys.stderr)
        finally:
            if sys.stderr.isatty():
                print(file=sys.stderr)
            print(f"Done. {bytes_written/MB:.2f} MB written", file=sys.stderr)
            self.hours_used += (time.time() - start) / 3600.0
            self.save()

    def set_fail_mode(self, mode: Optional[str]):
        if mode not in [None, "click"]:
            raise CartError("Invalid fail mode. Use 'click' or None")
        self.fail_mode = mode
        self.save()
        print(f"Fail mode set to: {mode}", file=sys.stderr)

    def eject(self):
        if self.loaded and self.spec['eject_time'] > 0:
            print(f"Ejecting... {self.spec['eject_time']}s", file=sys.stderr)
            time.sleep(self.spec['eject_time'])
        self.loaded = False

    def mount(self, mountpoint: str):
        self._check_loaded()
        if self.mode!= "disk":
            raise CartError("Mount only available on disk cartridges")
        if os.geteuid()!= 0:
            raise CartError("Mount requires root. Use sudo")

        data_size = len(self.data)
        if self.header_size <= 0:
            raise CartError("Invalid cartridge header size; reload the cartridge file.")

        # Set up loop device for the raw disk payload only
        result = subprocess.run([
            "losetup", "-f", "--show",
            "--offset", str(self.header_size),
            "--sizelimit", str(data_size),
            self.path,
        ], capture_output=True, text=True)
        if result.returncode!= 0:
            raise CartError(f"losetup failed: {result.stderr}")
        self.loop_dev = result.stdout.strip()

        # Mount it
        os.makedirs(mountpoint, exist_ok=True)
        # Use uid/gid/umask options so the mounted FAT filesystem is
        # accessible to the invoking user even when mounted with sudo.
        uid = os.environ.get("SUDO_UID", str(os.getuid()))
        gid = os.environ.get("SUDO_GID", str(os.getgid()))
        result = subprocess.run([
            "mount",
            "-o", f"uid={uid},gid={gid},umask=000",
            self.loop_dev, mountpoint
        ], capture_output=True, text=True)
        if result.returncode!= 0:
            subprocess.run(["losetup", "-d", self.loop_dev])
            raise CartError(f"mount failed: {result.stderr}")
        print(f"Mounted {self.label} at {mountpoint} via {self.loop_dev}", file=sys.stderr)

    def umount(self, mountpoint: str):
        mountpoint = os.path.realpath(mountpoint)

        # Check if the mountpoint is actually mounted by reading /proc/mounts
        mounted_dev = None
        try:
            with open("/proc/mounts", "r") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2 and os.path.realpath(parts[1]) == mountpoint:
                        mounted_dev = parts[0]
                        break
        except OSError:
            pass

        if not mounted_dev:
            raise CartError("Not mounted")

        subprocess.run(["umount", mountpoint], check=True)

        # Detach the loop device if one was used
        loop_dev = self.loop_dev or (mounted_dev if mounted_dev.startswith("/dev/loop") else None)
        if loop_dev:
            subprocess.run(["losetup", "-d", loop_dev], check=True)

        print(f"Unmounted {mountpoint}", file=sys.stderr)
        self.loop_dev = None

def list_carts(mode=None):
    if mode:
        carts = {k: v for k, v in CART_SPECS.items() if v["mode"] == mode}
        print(f"Available {mode.upper()} cartridge types:")
    else:
        carts = CART_SPECS
        print("Available cartridge types:")

    print(f"{'Type':<15} {'Capacity':<12} {'Speed':<12} {'Era':<12} {'Description'}")
    print("-" * 90)
    for key in sorted(carts.keys()):
        spec = carts[key]
        if spec["mode"] == "game":
            size = spec['size']
            cap = f"{size/1024:.0f}KB" if size < MB else f"{size/MB:.0f}MB"
            speed = "Instant"
        else:
            cap = spec['capacity']
            cap = f"{cap/TB:.1f}TB" if cap >= TB else f"{cap/GB:.0f}GB" if cap >= GB else f"{cap/MB:.0f}MB"
            speed = f"{spec['read_bps']/MB:.1f}MB/s" if spec['read_bps'] >= MB else f"{spec['read_bps']/1024:.0f}KB/s"
        print(f"{key:<15} {cap:<12} {speed:<12} {spec['era']:<12} {spec['label']}")

def main():
    p = argparse.ArgumentParser(
        description="retrocart - Authentic cartridge emulation (game + disk)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:

  List available cartridge types:
    retrocart list --mode game          # show game carts
    retrocart list --mode disk          # show disk carts

  Filesystem mode (typical for Zip/Jaz/LS-120/SyQuest/RDX disks):
    retrocart create backup.z100 --type zip100 --fs fat16
    sudo retrocart mount backup.z100 /mnt/zip
    cp ~/docs/*.txt /mnt/zip/
    ls /mnt/zip/
    sudo retrocart umount backup.z100 /mnt/zip

  Stream/archive mode (tape-style sequential access):
    retrocart create archive.rdx --type rdx1tb
    tar cf - ./docs | retrocart write archive.rdx
    retrocart read archive.rdx | tar xf -

  Game cart usage:
    retrocart create zelda.nes --type nes-mmc1
    retrocart sram zelda.nes --write 0 < save.sav
    retrocart sram zelda.nes --read 0 --size 8192 > save.sav

  Failure simulation:
    retrocart set-fail backup.z100 --mode click
    retrocart status backup.z100
        """
    )
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    p_list = sub.add_parser("list", help="List available cartridge types")
    p_list.add_argument("--mode", choices=["game", "disk"], help="Filter by mode")

    p_create = sub.add_parser("create", help="Create new virtual cartridge")
    p_create.add_argument("file")
    p_create.add_argument("--type", default="zip100", choices=CART_SPECS.keys())
    p_create.add_argument("--label", default="")
    p_create.add_argument("--fs", choices=["fat16", "fat32"], help="Format disk carts")

    p_status = sub.add_parser("status", help="Show cartridge status")
    p_status.add_argument("file")

    p_sram = sub.add_parser("sram", help="Read/write game cart SRAM")
    p_sram.add_argument("file")
    p_sram.add_argument("--write", type=lambda x: int(x, 0), metavar="OFFSET")
    p_sram.add_argument("--read", type=lambda x: int(x, 0), metavar="OFFSET")
    p_sram.add_argument("--size", type=int, default=8192)

    p_fail = sub.add_parser("set-fail", help="Enable failure simulation")
    p_fail.add_argument("file")
    p_fail.add_argument("--mode", choices=["click", "none"])

    p_write = sub.add_parser("write", help="Write stdin to disk cartridge")
    p_write.add_argument("file")

    p_read = sub.add_parser("read", help="Read disk cartridge to stdout")
    p_read.add_argument("file")
    p_read.add_argument("-n", "--count", type=int)

    p_mount = sub.add_parser("mount", help="Mount disk cartridge (requires root)")
    p_mount.add_argument("file")
    p_mount.add_argument("mountpoint")

    p_umount = sub.add_parser("umount", help="Unmount disk cartridge")
    p_umount.add_argument("file")
    p_umount.add_argument("mountpoint")

    p_eject = sub.add_parser("eject", help="Eject cartridge")
    p_eject.add_argument("file")

    args = p.parse_args()

    try:
        if args.cmd == "list":
            list_carts(args.mode)
            return

        if args.cmd == "create":
            VirtualCart.create(args.file, args.type, args.label, args.fs)
            print(f"Created {args.type} cartridge: {args.file}")
            return

        c = VirtualCart(args.file)
        c._load_header()

        if args.cmd == "status":
            c.load()
            c.status()
        elif args.cmd == "sram":
            c.load()
            if args.write is not None:
                data = sys.stdin.buffer.read()
                c.write_sram(args.write, data)
            elif args.read is not None:
                data = c.read_sram(args.read, args.size)
                sys.stdout.buffer.write(data)
        elif args.cmd == "set-fail":
            mode = None if args.mode == "none" else args.mode
            c.set_fail_mode(mode)
        elif args.cmd == "write":
            c.load()
            c.write_stream(sys.stdin.buffer)
        elif args.cmd == "read":
            c.load()
            c.read_stream(sys.stdout.buffer, args.count)
        elif args.cmd == "mount":
            c.load()
            c.mount(args.mountpoint)
        elif args.cmd == "umount":
            c.load()
            c.umount(args.mountpoint)
        elif args.cmd == "eject":
            c.load()
            c.eject()

    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
