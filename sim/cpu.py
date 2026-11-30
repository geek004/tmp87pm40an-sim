"""
Toshiba TMP87PM40AN (TLCS-870) 8-bit CPU Core & Disassembler.
"""

from typing import Dict, List, Optional, Tuple
from sim.isa import (
    COND_NAMES,
    OP_ADD_A_IMM, OP_ADD_A_R, OP_ADDC_A_R, OP_AND_A_IMM, OP_AND_A_R,
    OP_CALL, OP_CCF, OP_CLR_MEM, OP_CLR_R, OP_CMP_A_IMM, OP_CMP_A_R, OP_CMP_MEM_IMM,
    OP_CPL_MEM, OP_DEC_R, OP_DEC_RR, OP_DI, OP_DIV_WA_C, OP_DJNZ_B, OP_DJNZ_C, OP_EI,
    OP_HALT, OP_INC_R, OP_INC_RR, OP_JP, OP_JP_CC, OP_JR, OP_JR_CC,
    OP_LD_HL_R, OP_LD_IXD_R, OP_LD_MEM_IMM, OP_LD_MEM_R, OP_LD_R_HL,
    OP_LD_R_IMM, OP_LD_R_IXD, OP_LD_R_MEM, OP_LD_R_R, OP_LDW_RR_IMM, OP_LDW_RR_RR,
    OP_MUL_WA, OP_NOP, OP_OR_A_IMM, OP_OR_A_R, OP_POP_PSW, OP_POP_RR,
    OP_PUSH_PSW, OP_PUSH_RR, OP_RCF, OP_RET, OP_RETI, OP_ROLC_R, OP_RORC_R,
    OP_SCF, OP_SET_MEM, OP_SET_R, OP_SHLC_R, OP_SHRC_R, OP_SUB_A_IMM, OP_SUB_A_R,
    OP_SUBB_A_R, OP_SWAP_A, OP_SWI, OP_TEST_MEM, OP_TEST_R, OP_XOR_A_IMM, OP_XOR_A_R,
    REG16_NAMES, REG8_NAMES,
)
from sim.memory import MemoryMap, RAM_START, RESET_VECTOR_ADDR, SFR, SFR_NAMES
from sim.peripherals import PeripheralSubsystem

# PSW bit masks
PSW_JF  = 0x80
PSW_ZF  = 0x40
PSW_CF  = 0x20
PSW_HF  = 0x10
PSW_SF  = 0x08
PSW_VF  = 0x04
PSW_RBS = 0x03


class TLCS870CPU:
    """8-bit TLCS-870 CPU core for TMP87PM40AN."""

    CLOCK_HZ = 8_000_000  # 8 MHz max

    def __init__(self, mem: MemoryMap, periph: PeripheralSubsystem) -> None:
        self.mem = mem
        self.periph = periph

        # 16-bit architectural registers
        self.pc = 0x8000
        self.sp = 0x043F
        self.ix = 0x0000
        self.iy = 0x0000
        self.psw = 0x00
        self.imf = False  # Interrupt Master Flag

        self.halted = False
        self.cycles = 0
        self.instructions = 0
        self.last_op_str = "RESET"
        self.fault: Optional[str] = None

        # Hook PSW SFR (0x003F)
        self.mem.register_sfr_hooks(
            SFR["PSW"],
            on_read=lambda _: self.psw,
            on_write=lambda _, val: setattr(self, "psw", val & 0xFF),
        )

    def reset(self) -> None:
        self.mem.reset()
        self.periph.reset()
        self.ix = 0x0000
        self.iy = 0x0000
        self.sp = 0x043F  # Top of 1 KB RAM
        self.psw = 0x00
        self.imf = False
        self.halted = False
        self.cycles = 0
        self.instructions = 0
        self.fault = None
        # Fetch 16-bit Reset Vector from 0xFFFE-0xFFFF
        vec = self.mem.read16(RESET_VECTOR_ADDR)
        self.pc = vec if vec != 0xFFFF else 0x8000
        self.last_op_str = f"RESET -> PC=0x{self.pc:04X}"

    # --- Register Bank Access (0x0040 + RBS*8 + r) ---
    def _reg_addr(self, r: int) -> int:
        rbs = self.psw & PSW_RBS
        return RAM_START + (rbs * 8) + (r & 0x07)

    def get_r8(self, r: int) -> int:
        return self.mem.read8(self._reg_addr(r))

    def set_r8(self, r: int, val: int) -> None:
        self.mem.write8(self._reg_addr(r), val & 0xFF)

    def get_r16(self, rr: int) -> int:
        rr &= 0x07
        if rr == 0:  # WA
            return (self.get_r8(1) << 8) | self.get_r8(0)
        if rr == 1:  # BC
            return (self.get_r8(3) << 8) | self.get_r8(2)
        if rr == 2:  # DE
            return (self.get_r8(5) << 8) | self.get_r8(4)
        if rr == 3:  # HL
            return (self.get_r8(7) << 8) | self.get_r8(6)
        if rr == 4:
            return self.ix
        if rr == 5:
            return self.iy
        if rr == 6:
            return self.sp
        return 0

    def set_r16(self, rr: int, val: int) -> None:
        rr &= 0x07
        val &= 0xFFFF
        if rr == 0:
            self.set_r8(0, val & 0xFF)
            self.set_r8(1, (val >> 8) & 0xFF)
        elif rr == 1:
            self.set_r8(2, val & 0xFF)
            self.set_r8(3, (val >> 8) & 0xFF)
        elif rr == 2:
            self.set_r8(4, val & 0xFF)
            self.set_r8(5, (val >> 8) & 0xFF)
        elif rr == 3:
            self.set_r8(6, val & 0xFF)
            self.set_r8(7, (val >> 8) & 0xFF)
        elif rr == 4:
            self.ix = val
        elif rr == 5:
            self.iy = val
        elif rr == 6:
            self.sp = val

    # --- Flag Helpers ---
    def set_flag(self, mask: int, cond: bool) -> None:
        if cond:
            self.psw |= mask
        else:
            self.psw &= ~mask & 0xFF

    def get_flag(self, mask: int) -> bool:
        return bool(self.psw & mask)

    def _check_cond(self, cc: int) -> bool:
        if cc == 0: return self.get_flag(PSW_ZF)
        if cc == 1: return not self.get_flag(PSW_ZF)
        if cc == 2: return self.get_flag(PSW_CF)
        if cc == 3: return not self.get_flag(PSW_CF)
        if cc == 4: return self.get_flag(PSW_SF)
        if cc == 5: return not self.get_flag(PSW_SF)
        if cc == 6: return self.get_flag(PSW_VF)
        if cc == 7: return not self.get_flag(PSW_VF)
        if cc == 8: return self.get_flag(PSW_JF)
        if cc == 9: return not self.get_flag(PSW_JF)
        return False

    # --- Stack ---
    def push8(self, val: int) -> None:
        self.mem.write8(self.sp, val & 0xFF)
        self.sp = (self.sp - 1) & 0xFFFF

    def pop8(self) -> int:
        self.sp = (self.sp + 1) & 0xFFFF
        return self.mem.read8(self.sp)

    def push16(self, val: int) -> None:
        self.push8((val >> 8) & 0xFF)
        self.push8(val & 0xFF)

    def pop16(self) -> int:
        lo = self.pop8()
        hi = self.pop8()
        return (hi << 8) | lo

    # --- Fetch ---
    def _fetch8(self) -> int:
        b = self.mem.read8(self.pc)
        self.pc = (self.pc + 1) & 0xFFFF
        return b

    def _fetch16(self) -> int:
        lo = self._fetch8()
        hi = self._fetch8()
        return (hi << 8) | lo

    @staticmethod
    def _s8(val: int) -> int:
        return val - 256 if val & 0x80 else val

    # --- ALU ---
    def _alu_add(self, a: int, b: int, carry: int = 0) -> int:
        res_full = a + b + carry
        res = res_full & 0xFF
        self.set_flag(PSW_CF, res_full > 0xFF)
        self.set_flag(PSW_HF, ((a & 0x0F) + (b & 0x0F) + carry) > 0x0F)
        self.set_flag(PSW_ZF, res == 0)
        self.set_flag(PSW_SF, bool(res & 0x80))
        self.set_flag(PSW_VF, bool(((a ^ res) & (b ^ res)) & 0x80))
        return res

    def _alu_sub(self, a: int, b: int, borrow: int = 0) -> int:
        res_full = a - b - borrow
        res = res_full & 0xFF
        self.set_flag(PSW_CF, res_full < 0)
        self.set_flag(PSW_HF, ((a & 0x0F) - (b & 0x0F) - borrow) < 0)
        self.set_flag(PSW_ZF, res == 0)
        self.set_flag(PSW_SF, bool(res & 0x80))
        self.set_flag(PSW_VF, bool(((a ^ b) & (a ^ res)) & 0x80))
        return res

    def _alu_logic(self, res: int) -> int:
        res &= 0xFF
        self.set_flag(PSW_ZF, res == 0)
        self.set_flag(PSW_SF, bool(res & 0x80))
        self.set_flag(PSW_CF, False)
        self.set_flag(PSW_HF, False)
        return res

    # --- Step 1 Instruction ---
    def step(self) -> int:
        """Execute one instruction (or handle pending interrupt) and return clock cycles."""
        # Check Watchdog reset
        if self.periph.wdt_reset_triggered:
            self.reset()
            return 4

        # Check pending maskable interrupt
        if self.imf:
            irq = self.periph.get_pending_irq()
            if irq is not None:
                bit, name, vec_addr = irq
                self.periph.ack_irq(bit)
                self.imf = False
                self.halted = False
                self.push16(self.pc)
                self.push8(self.psw)
                target = self.mem.read16(vec_addr)
                self.pc = target if target != 0xFFFF else self.pc
                self.last_op_str = f"IRQ {name} -> 0x{self.pc:04X}"
                cyc = 16
                self.cycles += cyc
                self.periph.tick(cyc, self.cycles)
                return cyc

        if self.halted:
            cyc = 4
            self.cycles += cyc
            self.periph.tick(cyc, self.cycles)
            return cyc

        op_pc = self.pc
        self.last_op_str = self.disassemble(op_pc)[0]
        op = self._fetch8()
        cyc = 4

        if op == OP_NOP:
            cyc = 4
        elif op == OP_HALT:
            self.halted = True
            cyc = 4
        elif op == OP_EI:
            self.imf = True
            cyc = 4
        elif op == OP_DI:
            self.imf = False
            cyc = 4
        elif op == OP_SCF:
            self.set_flag(PSW_CF, True)
            cyc = 4
        elif op == OP_RCF:
            self.set_flag(PSW_CF, False)
            cyc = 4
        elif op == OP_CCF:
            self.set_flag(PSW_CF, not self.get_flag(PSW_CF))
            cyc = 4
        elif op == OP_SWAP_A:
            a = self.get_r8(0)
            self.set_r8(0, ((a & 0x0F) << 4) | ((a >> 4) & 0x0F))
            cyc = 8
        elif op == OP_MUL_WA:
            res = self.get_r8(1) * self.get_r8(0)
            self.set_r16(0, res)
            cyc = 16
        elif op == OP_DIV_WA_C:
            wa = self.get_r16(0)
            c = self.get_r8(2)
            if c == 0:
                self.set_flag(PSW_VF, True)
            else:
                self.set_r8(0, (wa // c) & 0xFF)
                self.set_r8(1, (wa % c) & 0xFF)
                self.set_flag(PSW_VF, False)
            cyc = 20
        elif op == OP_RET:
            self.pc = self.pop16()
            cyc = 12
        elif op == OP_RETI:
            self.psw = self.pop8()
            self.pc = self.pop16()
            self.imf = True
            cyc = 16
        elif op == OP_PUSH_PSW:
            self.push8(self.psw)
            cyc = 8
        elif op == OP_POP_PSW:
            self.psw = self.pop8()
            cyc = 8
        elif op == OP_SWI:
            self.imf = False
            self.push16(self.pc)
            self.push8(self.psw)
            target = self.mem.read16(0xFFFC)
            if target != 0xFFFF:
                self.pc = target
            cyc = 16
        elif OP_LD_R_IMM <= op <= OP_LD_R_IMM + 7:
            r = op - OP_LD_R_IMM
            imm = self._fetch8()
            self.set_r8(r, imm)
            cyc = 8
        elif OP_INC_R <= op <= OP_INC_R + 7:
            r = op - OP_INC_R
            v = (self.get_r8(r) + 1) & 0xFF
            self.set_r8(r, v)
            self.set_flag(PSW_ZF, v == 0)
            self.set_flag(PSW_SF, bool(v & 0x80))
            cyc = 4
        elif OP_DEC_R <= op <= OP_DEC_R + 7:
            r = op - OP_DEC_R
            v = (self.get_r8(r) - 1) & 0xFF
            self.set_r8(r, v)
            self.set_flag(PSW_ZF, v == 0)
            self.set_flag(PSW_SF, bool(v & 0x80))
            cyc = 4
        elif OP_INC_RR <= op <= OP_INC_RR + 6:
            rr = op - OP_INC_RR
            self.set_r16(rr, (self.get_r16(rr) + 1) & 0xFFFF)
            cyc = 8
        elif OP_DEC_RR <= op <= OP_DEC_RR + 6:
            rr = op - OP_DEC_RR
            self.set_r16(rr, (self.get_r16(rr) - 1) & 0xFFFF)
            cyc = 8
        elif OP_PUSH_RR <= op <= OP_PUSH_RR + 6:
            rr = op - OP_PUSH_RR
            self.push16(self.get_r16(rr))
            cyc = 12
        elif OP_POP_RR <= op <= OP_POP_RR + 6:
            rr = op - OP_POP_RR
            self.set_r16(rr, self.pop16())
            cyc = 12
        elif OP_LDW_RR_IMM <= op <= OP_LDW_RR_IMM + 6:
            rr = op - OP_LDW_RR_IMM
            imm16 = self._fetch16()
            self.set_r16(rr, imm16)
            cyc = 12
        elif op == OP_LD_R_R:
            arg = self._fetch8()
            dst, src = (arg >> 3) & 0x07, arg & 0x07
            self.set_r8(dst, self.get_r8(src))
            cyc = 8
        elif op == OP_LD_R_MEM:
            r = self._fetch8() & 0x07
            addr = self._fetch16()
            v = self.mem.read8(addr)
            self.set_r8(r, v)
            self.set_flag(PSW_ZF, v == 0)
            self.set_flag(PSW_SF, bool(v & 0x80))
            cyc = 12
        elif op == OP_LD_MEM_R:
            r = self._fetch8() & 0x07
            addr = self._fetch16()
            self.mem.write8(addr, self.get_r8(r))
            cyc = 12
        elif op == OP_LD_MEM_IMM:
            addr = self._fetch16()
            imm = self._fetch8()
            self.mem.write8(addr, imm)
            cyc = 12
        elif op == OP_LD_R_HL:
            r = self._fetch8() & 0x07
            v = self.mem.read8(self.get_r16(3))
            self.set_r8(r, v)
            cyc = 8
        elif op == OP_LD_HL_R:
            r = self._fetch8() & 0x07
            self.mem.write8(self.get_r16(3), self.get_r8(r))
            cyc = 8
        elif op == OP_LD_R_IXD:
            r = self._fetch8() & 0x07
            d = self._s8(self._fetch8())
            self.set_r8(r, self.mem.read8((self.ix + d) & 0xFFFF))
            cyc = 12
        elif op == OP_LD_IXD_R:
            r = self._fetch8() & 0x07
            d = self._s8(self._fetch8())
            self.mem.write8((self.ix + d) & 0xFFFF, self.get_r8(r))
            cyc = 12
        elif op == OP_LDW_RR_RR:
            arg = self._fetch8()
            dst, src = (arg >> 4) & 0x07, arg & 0x07
            self.set_r16(dst, self.get_r16(src))
            cyc = 8
        elif op == OP_ADD_A_IMM:
            self.set_r8(0, self._alu_add(self.get_r8(0), self._fetch8()))
            cyc = 8
        elif op == OP_ADD_A_R:
            r = self._fetch8() & 0x07
            self.set_r8(0, self._alu_add(self.get_r8(0), self.get_r8(r)))
            cyc = 8
        elif op == OP_ADDC_A_R:
            r = self._fetch8() & 0x07
            c = 1 if self.get_flag(PSW_CF) else 0
            self.set_r8(0, self._alu_add(self.get_r8(0), self.get_r8(r), c))
            cyc = 8
        elif op == OP_SUB_A_IMM:
            self.set_r8(0, self._alu_sub(self.get_r8(0), self._fetch8()))
            cyc = 8
        elif op == OP_SUB_A_R:
            r = self._fetch8() & 0x07
            self.set_r8(0, self._alu_sub(self.get_r8(0), self.get_r8(r)))
            cyc = 8
        elif op == OP_SUBB_A_R:
            r = self._fetch8() & 0x07
            c = 1 if self.get_flag(PSW_CF) else 0
            self.set_r8(0, self._alu_sub(self.get_r8(0), self.get_r8(r), c))
            cyc = 8
        elif op == OP_AND_A_IMM:
            self.set_r8(0, self._alu_logic(self.get_r8(0) & self._fetch8()))
            cyc = 8
        elif op == OP_AND_A_R:
            r = self._fetch8() & 0x07
            self.set_r8(0, self._alu_logic(self.get_r8(0) & self.get_r8(r)))
            cyc = 8
        elif op == OP_OR_A_IMM:
            self.set_r8(0, self._alu_logic(self.get_r8(0) | self._fetch8()))
            cyc = 8
        elif op == OP_OR_A_R:
            r = self._fetch8() & 0x07
            self.set_r8(0, self._alu_logic(self.get_r8(0) | self.get_r8(r)))
            cyc = 8
        elif op == OP_XOR_A_IMM:
            self.set_r8(0, self._alu_logic(self.get_r8(0) ^ self._fetch8()))
            cyc = 8
        elif op == OP_XOR_A_R:
            r = self._fetch8() & 0x07
            self.set_r8(0, self._alu_logic(self.get_r8(0) ^ self.get_r8(r)))
            cyc = 8
        elif op == OP_CMP_A_IMM:
            self._alu_sub(self.get_r8(0), self._fetch8())
            cyc = 8
        elif op == OP_CMP_A_R:
            r = self._fetch8() & 0x07
            self._alu_sub(self.get_r8(0), self.get_r8(r))
            cyc = 8
        elif op == OP_CMP_MEM_IMM:
            addr = self._fetch16()
            imm = self._fetch8()
            self._alu_sub(self.mem.read8(addr), imm)
            cyc = 12
        elif op == OP_SHLC_R:
            r = self._fetch8() & 0x07
            v = self.get_r8(r)
            self.set_flag(PSW_CF, bool(v & 0x80))
            res = (v << 1) & 0xFF
            self.set_r8(r, res)
            self.set_flag(PSW_ZF, res == 0)
            cyc = 8
        elif op == OP_SHRC_R:
            r = self._fetch8() & 0x07
            v = self.get_r8(r)
            self.set_flag(PSW_CF, bool(v & 0x01))
            res = (v >> 1) & 0xFF
            self.set_r8(r, res)
            self.set_flag(PSW_ZF, res == 0)
            cyc = 8
        elif op == OP_ROLC_R:
            r = self._fetch8() & 0x07
            v = self.get_r8(r)
            c = 1 if self.get_flag(PSW_CF) else 0
            self.set_flag(PSW_CF, bool(v & 0x80))
            res = ((v << 1) | c) & 0xFF
            self.set_r8(r, res)
            self.set_flag(PSW_ZF, res == 0)
            cyc = 8
        elif op == OP_RORC_R:
            r = self._fetch8() & 0x07
            v = self.get_r8(r)
            c = 0x80 if self.get_flag(PSW_CF) else 0
            self.set_flag(PSW_CF, bool(v & 0x01))
            res = ((v >> 1) | c) & 0xFF
            self.set_r8(r, res)
            self.set_flag(PSW_ZF, res == 0)
            cyc = 8
        elif op == OP_SET_MEM:
            bit = self._fetch8() & 0x07
            addr = self._fetch16()
            self.mem.write8(addr, self.mem.read8(addr) | (1 << bit))
            cyc = 12
        elif op == OP_CLR_MEM:
            bit = self._fetch8() & 0x07
            addr = self._fetch16()
            self.mem.write8(addr, self.mem.read8(addr) & ~(1 << bit))
            cyc = 12
        elif op == OP_CPL_MEM:
            bit = self._fetch8() & 0x07
            addr = self._fetch16()
            self.mem.write8(addr, self.mem.read8(addr) ^ (1 << bit))
            cyc = 12
        elif op == OP_TEST_MEM:
            bit = self._fetch8() & 0x07
            addr = self._fetch16()
            is_zero = (self.mem.read8(addr) & (1 << bit)) == 0
            self.set_flag(PSW_ZF, is_zero)
            cyc = 12
        elif op == OP_SET_R:
            bit = self._fetch8() & 0x07
            r = self._fetch8() & 0x07
            self.set_r8(r, self.get_r8(r) | (1 << bit))
            cyc = 8
        elif op == OP_CLR_R:
            bit = self._fetch8() & 0x07
            r = self._fetch8() & 0x07
            self.set_r8(r, self.get_r8(r) & ~(1 << bit))
            cyc = 8
        elif op == OP_TEST_R:
            bit = self._fetch8() & 0x07
            r = self._fetch8() & 0x07
            self.set_flag(PSW_ZF, (self.get_r8(r) & (1 << bit)) == 0)
            cyc = 8
        elif op == OP_JP:
            self.pc = self._fetch16()
            cyc = 12
        elif op == OP_JP_CC:
            cc = self._fetch8()
            target = self._fetch16()
            if self._check_cond(cc):
                self.pc = target
            cyc = 12
        elif op == OP_JR:
            rel = self._s8(self._fetch8())
            self.pc = (self.pc + rel) & 0xFFFF
            cyc = 8
        elif op == OP_JR_CC:
            cc = self._fetch8()
            rel = self._s8(self._fetch8())
            if self._check_cond(cc):
                self.pc = (self.pc + rel) & 0xFFFF
            cyc = 8
        elif op == OP_CALL:
            target = self._fetch16()
            self.push16(self.pc)
            self.pc = target
            cyc = 16
        elif op == OP_DJNZ_B:
            rel = self._s8(self._fetch8())
            b = (self.get_r8(3) - 1) & 0xFF
            self.set_r8(3, b)
            if b != 0:
                self.pc = (self.pc + rel) & 0xFFFF
            cyc = 12
        elif op == OP_DJNZ_C:
            rel = self._s8(self._fetch8())
            c = (self.get_r8(2) - 1) & 0xFF
            self.set_r8(2, c)
            if c != 0:
                self.pc = (self.pc + rel) & 0xFFFF
            cyc = 12
        else:
            self.fault = f"Illegal opcode 0x{op:02X} at 0x{op_pc:04X}"
            self.halted = True
            cyc = 4

        self.cycles += cyc
        self.instructions += 1
        self.periph.tick(cyc, self.cycles)
        return cyc

    # --- Disassembler ---
    @staticmethod
    def _fmt_addr(addr: int) -> str:
        name = SFR_NAMES.get(addr)
        return f"({name})" if name else f"(0x{addr:04X})"

    def disassemble(self, addr: int) -> Tuple[str, int]:
        """Return (mnemonic_string, byte_length) at addr."""
        b0 = self.mem.read8(addr)
        b1 = self.mem.read8((addr + 1) & 0xFFFF)
        b2 = self.mem.read8((addr + 2) & 0xFFFF)
        b3 = self.mem.read8((addr + 3) & 0xFFFF)
        w12 = (b2 << 8) | b1
        w23 = (b3 << 8) | b2

        simple = {
            OP_NOP: "NOP", OP_HALT: "HALT", OP_EI: "EI", OP_DI: "DI",
            OP_SCF: "SCF", OP_RCF: "RCF", OP_CCF: "CCF", OP_SWAP_A: "SWAP A",
            OP_MUL_WA: "MUL W, A", OP_DIV_WA_C: "DIV WA, C",
            OP_RET: "RET", OP_RETI: "RETI", OP_PUSH_PSW: "PUSH PSW",
            OP_POP_PSW: "POP PSW", OP_SWI: "SWI",
        }
        if b0 in simple:
            return simple[b0], 1
        if OP_LD_R_IMM <= b0 <= OP_LD_R_IMM + 7:
            return f"LD {REG8_NAMES[b0 - OP_LD_R_IMM]}, #0x{b1:02X}", 2
        if OP_INC_R <= b0 <= OP_INC_R + 7:
            return f"INC {REG8_NAMES[b0 - OP_INC_R]}", 1
        if OP_DEC_R <= b0 <= OP_DEC_R + 7:
            return f"DEC {REG8_NAMES[b0 - OP_DEC_R]}", 1
        if OP_INC_RR <= b0 <= OP_INC_RR + 6:
            return f"INC {REG16_NAMES[b0 - OP_INC_RR]}", 1
        if OP_DEC_RR <= b0 <= OP_DEC_RR + 6:
            return f"DEC {REG16_NAMES[b0 - OP_DEC_RR]}", 1
        if OP_PUSH_RR <= b0 <= OP_PUSH_RR + 6:
            return f"PUSH {REG16_NAMES[b0 - OP_PUSH_RR]}", 1
        if OP_POP_RR <= b0 <= OP_POP_RR + 6:
            return f"POP {REG16_NAMES[b0 - OP_POP_RR]}", 1
        if OP_LDW_RR_IMM <= b0 <= OP_LDW_RR_IMM + 6:
            return f"LDW {REG16_NAMES[b0 - OP_LDW_RR_IMM]}, #0x{w12:04X}", 3
        if b0 == OP_LD_R_R:
            return f"LD {REG8_NAMES[(b1 >> 3) & 7]}, {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_LD_R_MEM:
            return f"LD {REG8_NAMES[b1 & 7]}, {self._fmt_addr(w23)}", 4
        if b0 == OP_LD_MEM_R:
            return f"LD {self._fmt_addr(w23)}, {REG8_NAMES[b1 & 7]}", 4
        if b0 == OP_LD_MEM_IMM:
            return f"LD {self._fmt_addr(w12)}, #0x{b3:02X}", 4
        if b0 == OP_LD_R_HL:
            return f"LD {REG8_NAMES[b1 & 7]}, (HL)", 2
        if b0 == OP_LD_HL_R:
            return f"LD (HL), {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_LD_R_IXD:
            return f"LD {REG8_NAMES[b1 & 7]}, (IX+{self._s8(b2)})", 3
        if b0 == OP_LD_IXD_R:
            return f"LD (IX+{self._s8(b2)}), {REG8_NAMES[b1 & 7]}", 3
        if b0 == OP_LDW_RR_RR:
            return f"LDW {REG16_NAMES[(b1 >> 4) & 7]}, {REG16_NAMES[b1 & 7]}", 2
        if b0 == OP_ADD_A_IMM: return f"ADD A, #0x{b1:02X}", 2
        if b0 == OP_ADD_A_R: return f"ADD A, {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_ADDC_A_R: return f"ADDC A, {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_SUB_A_IMM: return f"SUB A, #0x{b1:02X}", 2
        if b0 == OP_SUB_A_R: return f"SUB A, {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_SUBB_A_R: return f"SUBB A, {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_AND_A_IMM: return f"AND A, #0x{b1:02X}", 2
        if b0 == OP_AND_A_R: return f"AND A, {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_OR_A_IMM: return f"OR A, #0x{b1:02X}", 2
        if b0 == OP_OR_A_R: return f"OR A, {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_XOR_A_IMM: return f"XOR A, #0x{b1:02X}", 2
        if b0 == OP_XOR_A_R: return f"XOR A, {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_CMP_A_IMM: return f"CMP A, #0x{b1:02X}", 2
        if b0 == OP_CMP_A_R: return f"CMP A, {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_CMP_MEM_IMM: return f"CMP {self._fmt_addr(w12)}, #0x{b3:02X}", 4
        if b0 == OP_SHLC_R: return f"SHLC {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_SHRC_R: return f"SHRC {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_ROLC_R: return f"ROLC {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_RORC_R: return f"RORC {REG8_NAMES[b1 & 7]}", 2
        if b0 == OP_SET_MEM: return f"SET {b1 & 7}, {self._fmt_addr(w23)}", 4
        if b0 == OP_CLR_MEM: return f"CLR {b1 & 7}, {self._fmt_addr(w23)}", 4
        if b0 == OP_CPL_MEM: return f"CPL {b1 & 7}, {self._fmt_addr(w23)}", 4
        if b0 == OP_TEST_MEM: return f"TEST {b1 & 7}, {self._fmt_addr(w23)}", 4
        if b0 == OP_SET_R: return f"SET {b1 & 7}, {REG8_NAMES[b2 & 7]}", 3
        if b0 == OP_CLR_R: return f"CLR {b1 & 7}, {REG8_NAMES[b2 & 7]}", 3
        if b0 == OP_TEST_R: return f"TEST {b1 & 7}, {REG8_NAMES[b2 & 7]}", 3
        if b0 == OP_JP: return f"JP 0x{w12:04X}", 3
        if b0 == OP_JP_CC: return f"JP {COND_NAMES.get(b1, '?')}, 0x{w23:04X}", 4
        if b0 == OP_JR:
            t = (addr + 2 + self._s8(b1)) & 0xFFFF
            return f"JR 0x{t:04X}", 2
        if b0 == OP_JR_CC:
            t = (addr + 3 + self._s8(b2)) & 0xFFFF
            return f"JR {COND_NAMES.get(b1, '?')}, 0x{t:04X}", 3
        if b0 == OP_CALL: return f"CALL 0x{w12:04X}", 3
        if b0 == OP_DJNZ_B:
            t = (addr + 2 + self._s8(b1)) & 0xFFFF
            return f"DJNZ B, 0x{t:04X}", 2
        if b0 == OP_DJNZ_C:
            t = (addr + 2 + self._s8(b1)) & 0xFFFF
            return f"DJNZ C, 0x{t:04X}", 2
        return f".DB 0x{b0:02X}", 1

    def disassemble_window(self, start_addr: int, count: int = 16) -> List[Dict]:
        out = []
        addr = start_addr & 0xFFFF
        for _ in range(count):
            mnem, length = self.disassemble(addr)
            raw = [self.mem.read8((addr + i) & 0xFFFF) for i in range(length)]
            out.append({
                "addr": addr,
                "bytes": " ".join(f"{x:02X}" for x in raw),
                "asm": mnem,
                "is_pc": addr == self.pc,
            })
            addr = (addr + length) & 0xFFFF
        return out

    def snapshot(self) -> Dict:
        return {
            "pc": self.pc,
            "sp": self.sp,
            "ix": self.ix,
            "iy": self.iy,
            "psw": self.psw,
            "imf": self.imf,
            "halted": self.halted,
            "fault": self.fault,
            "cycles": self.cycles,
            "instructions": self.instructions,
            "time_us": round(self.cycles / 8.0, 2),
            "last_op": self.last_op_str,
            "regs8": {name: self.get_r8(i) for i, name in enumerate(REG8_NAMES)},
            "regs16": {
                "WA": self.get_r16(0),
                "BC": self.get_r16(1),
                "DE": self.get_r16(2),
                "HL": self.get_r16(3),
            },
            "flags": {
                "JF": self.get_flag(PSW_JF),
                "ZF": self.get_flag(PSW_ZF),
                "CF": self.get_flag(PSW_CF),
                "HF": self.get_flag(PSW_HF),
                "SF": self.get_flag(PSW_SF),
                "VF": self.get_flag(PSW_VF),
                "RBS": self.psw & PSW_RBS,
            },
        }
