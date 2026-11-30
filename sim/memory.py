"""
Memory model for Toshiba TMP87PM40AN (TLCS-870, 8-bit).

Verified Datasheet Regions:
  0x0000 - 0x003F : Special Function Registers (SFR, 64 bytes)
                    P0DR=0x0000, P1DR=0x0001, P2DR=0x0002, P3DR=0x0003, PSW=0x003F
  0x0040 - 0x043F : Internal Data RAM (1024 bytes = 1 KB)
                    0x0040 - 0x00BF : 16 Working Register Banks (8 bytes each)
  0x8000 - 0xFFFF : Internal OTP Program Memory (32768 bytes = 32 KB)
                    0xFFE0 - 0xFFFF : Interrupt Vector Table (IVT)
                    0xFFFE - 0xFFFF : Reset Vector (16-bit little-endian)

Note on SFR offsets 0x0004 - 0x003E:
  Where exact silicon byte offsets were not present in the project PDF,
  symbolic model addresses are used and explicitly flagged in SFR_METADATA.
"""

from typing import Callable, Dict, Optional

SFR_START = 0x0000
SFR_END = 0x003F
RAM_START = 0x0040
RAM_END = 0x043F
RAM_SIZE = 1024
ROM_START = 0x8000
ROM_END = 0xFFFF
ROM_SIZE = 32768
IVT_START = 0xFFE0
RESET_VECTOR_ADDR = 0xFFFE

# SFR Address Map
SFR = {
    # Verified Port Data Registers
    "P0DR": 0x0000,
    "P1DR": 0x0001,
    "P2DR": 0x0002,
    "P3DR": 0x0003,
    # Model-mapped Port Data Registers (P4-P7)
    "P4DR": 0x0004,
    "P5DR": 0x0005,
    "P6DR": 0x0006,
    "P7DR": 0x0007,
    # Model-mapped Port Direction Control Registers (1 = Output, 0 = Input)
    "P0CR": 0x0008,
    "P1CR": 0x0009,
    "P2CR": 0x000A,
    "P3CR": 0x000B,
    "P4CR": 0x000C,
    "P5CR": 0x000D,
    "P6CR": 0x000E,
    "P7CR": 0x000F,
    # Model-mapped 16-bit Timer/Counter 1 (TC1)
    "TC1CR": 0x0010,   # bit0: enable, bit1: irq_en, bits[3:2]: prescaler (0=1,1=16,2=256)
    "TREG1L": 0x0011,  # 16-bit compare/reload low
    "TREG1H": 0x0012,  # 16-bit compare/reload high
    "TC1CNTL": 0x0013, # 16-bit counter low (read)
    "TC1CNTH": 0x0014, # 16-bit counter high (read)
    # Model-mapped 8-bit Timer/Counter 2 (TC2)
    "TC2CR": 0x0015,   # bit0: enable, bit1: irq_en, bits[3:2]: prescaler
    "TREG2": 0x0016,   # 8-bit compare/reload
    "TC2CNT": 0x0017,  # 8-bit counter (read)
    # Model-mapped 8-bit 8-ch ADC (AIN0-AIN7 on P60-P67)
    "ADCCR": 0x0018,   # bits[2:0]: channel (0-7), bit3: start, bit4: eoc (read), bit5: irq_en
    "ADCDR": 0x0019,   # 8-bit conversion result
    # Model-mapped Watchdog Timer (WDT)
    "WDTCR1": 0x001A,  # bit0: enable, bits[2:1]: timeout select
    "WDTCR2": 0x001B,  # write 0x4E to clear/kick WDT
    # Model-mapped Synchronous SIO1 & SIO2 (Stubbed)
    "SIO1CR": 0x001C,
    "SIO1BUF": 0x001D,
    "SIO2CR": 0x001E,
    "SIO2BUF": 0x001F,
    # Model-mapped Interrupt Controller
    "EIR": 0x003C,     # Interrupt Enable Register (bits 0..7 -> IRQ0..IRQ7)
    "IL": 0x003D,      # Interrupt Latch / Pending Register (bits 0..7)
    "SYSCR": 0x003E,   # System Clock / Control
    # Verified PSW
    "PSW": 0x003F,     # Program Status Word (JF, ZF, CF, HF, SF, VF, RBS[1:0])
}

SFR_NAMES: Dict[int, str] = {addr: name for name, addr in SFR.items()}

VERIFIED_SFRS = {0x0000, 0x0001, 0x0002, 0x0003, 0x003F}


class MemoryMap:
    """TMP87PM40AN 64 KB unified address space."""

    def __init__(self) -> None:
        self.sfr = bytearray(64)
        self.ram = bytearray(RAM_SIZE)
        self.rom = bytearray([0xFF] * ROM_SIZE)  # Blank OTP = 0xFF
        self._sfr_read_hooks: Dict[int, Callable[[int], int]] = {}
        self._sfr_write_hooks: Dict[int, Callable[[int, int], None]] = {}
        self.last_write_addr: Optional[int] = None
        self.last_read_addr: Optional[int] = None

    def register_sfr_hooks(
        self,
        addr: int,
        on_read: Optional[Callable[[int], int]] = None,
        on_write: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        if on_read is not None:
            self._sfr_read_hooks[addr] = on_read
        if on_write is not None:
            self._sfr_write_hooks[addr] = on_write

    def reset(self) -> None:
        """Reset SFRs and RAM (OTP ROM is non-volatile and preserved)."""
        for i in range(len(self.sfr)):
            self.sfr[i] = 0x00
        for i in range(len(self.ram)):
            self.ram[i] = 0x00
        self.last_write_addr = None
        self.last_read_addr = None

    def load_rom(self, data: bytes, base_addr: int = ROM_START) -> None:
        """Load compiled/assembled firmware bytes into OTP ROM space (0x8000-0xFFFF)."""
        if base_addr < ROM_START or base_addr + len(data) - 1 > ROM_END:
            raise ValueError(
                f"ROM load out of range: 0x{base_addr:04X}..0x{base_addr + len(data) - 1:04X} "
                f"(valid: 0x{ROM_START:04X}..0x{ROM_END:04X})"
            )
        offset = base_addr - ROM_START
        self.rom[offset : offset + len(data)] = data

    def clear_rom(self) -> None:
        for i in range(ROM_SIZE):
            self.rom[i] = 0xFF

    def read8(self, addr: int) -> int:
        addr &= 0xFFFF
        self.last_read_addr = addr
        if addr <= SFR_END:
            if addr in self._sfr_read_hooks:
                return self._sfr_read_hooks[addr](addr) & 0xFF
            return self.sfr[addr]
        if RAM_START <= addr <= RAM_END:
            return self.ram[addr - RAM_START]
        if addr >= ROM_START:
            return self.rom[addr - ROM_START]
        # Unmapped hole (0x0440 - 0x7FFF) returns 0xFF
        return 0xFF

    def write8(self, addr: int, val: int) -> None:
        addr &= 0xFFFF
        val &= 0xFF
        self.last_write_addr = addr
        if addr <= SFR_END:
            self.sfr[addr] = val
            if addr in self._sfr_write_hooks:
                self._sfr_write_hooks[addr](addr, val)
            return
        if RAM_START <= addr <= RAM_END:
            self.ram[addr - RAM_START] = val
            return
        # Writes to OTP ROM (0x8000-0xFFFF) or unmapped space are ignored in MCU mode

    def read16(self, addr: int) -> int:
        lo = self.read8(addr)
        hi = self.read8((addr + 1) & 0xFFFF)
        return (hi << 8) | lo

    def write16(self, addr: int, val: int) -> None:
        self.write8(addr, val & 0xFF)
        self.write8((addr + 1) & 0xFFFF, (val >> 8) & 0xFF)

    def dump_region(self, start: int, length: int) -> list[int]:
        return [self.read8((start + i) & 0xFFFF) for i in range(length)]
