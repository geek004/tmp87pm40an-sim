"""
TLCS-870 Simulator ISA Definition (shared by CPU core, Disassembler, and Assembler).

Note: Because Toshiba's complete 412-instruction binary encoding matrix is not in the
project PDF, this simulator uses a clean, deterministic TLCS-870-compatible opcode
table while preserving the authentic TLCS-870 register model, flags, addressing
modes, memory map, and cycle timing (4 clocks per machine cycle = 0.5 us @ 8 MHz).
"""

REG8_NAMES = ["A", "W", "C", "B", "E", "D", "L", "H"]
REG16_NAMES = ["WA", "BC", "DE", "HL", "IX", "IY", "SP"]

COND_CODES = {
    "Z": 0, "EQ": 0,
    "NZ": 1, "NE": 1,
    "CS": 2, "C": 2, "LT": 2,
    "CC": 3, "NC": 3, "GE": 3,
    "MI": 4,
    "PL": 5,
    "VS": 6,
    "VC": 7,
    "T": 8,
    "F": 9,
}

COND_NAMES = {
    0: "Z",
    1: "NZ",
    2: "CS",
    3: "CC",
    4: "MI",
    5: "PL",
    6: "VS",
    7: "VC",
    8: "T",
    9: "F",
}

# Primary Opcodes
OP_NOP          = 0x00
OP_HALT         = 0x01
OP_EI           = 0x02
OP_DI           = 0x03
OP_SCF          = 0x04
OP_RCF          = 0x05
OP_CCF          = 0x06
OP_SWAP_A       = 0x07
OP_MUL_WA       = 0x08
OP_DIV_WA_C     = 0x09
OP_RET          = 0x0A
OP_RETI         = 0x0B
OP_PUSH_PSW     = 0x0C
OP_POP_PSW      = 0x0D
OP_SWI          = 0x0E

OP_LD_R_IMM     = 0x10  # 0x10..0x17: LD r, #imm8 (2B)
OP_INC_R        = 0x18  # 0x18..0x1F: INC r (1B)
OP_DEC_R        = 0x20  # 0x20..0x27: DEC r (1B)
OP_INC_RR       = 0x28  # 0x28..0x2E: INC rr (1B)
OP_DEC_RR       = 0x30  # 0x30..0x36: DEC rr (1B)
OP_PUSH_RR      = 0x38  # 0x38..0x3E: PUSH rr (1B)
OP_POP_RR       = 0x40  # 0x40..0x46: POP rr (1B)
OP_LDW_RR_IMM   = 0x48  # 0x48..0x4E: LDW rr, #imm16 (3B)

OP_LD_R_R       = 0x50  # [op, (dst<<3)|src] (2B)
OP_LD_R_MEM     = 0x51  # [op, r, lo, hi] (4B)
OP_LD_MEM_R     = 0x52  # [op, r, lo, hi] (4B)
OP_LD_MEM_IMM   = 0x53  # [op, lo, hi, imm8] (4B)
OP_LD_R_HL      = 0x54  # [op, r] (2B)
OP_LD_HL_R      = 0x55  # [op, r] (2B)
OP_LD_R_IXD     = 0x56  # [op, r, disp8] (3B)
OP_LD_IXD_R     = 0x57  # [op, r, disp8] (3B)
OP_LDW_RR_RR    = 0x58  # [op, (dst<<4)|src] (2B)

OP_ADD_A_IMM    = 0x60  # [op, imm8]
OP_ADD_A_R      = 0x61  # [op, r]
OP_ADDC_A_R     = 0x62  # [op, r]
OP_SUB_A_IMM    = 0x63  # [op, imm8]
OP_SUB_A_R      = 0x64  # [op, r]
OP_SUBB_A_R     = 0x65  # [op, r]
OP_AND_A_IMM    = 0x66  # [op, imm8]
OP_AND_A_R      = 0x67  # [op, r]
OP_OR_A_IMM     = 0x68  # [op, imm8]
OP_OR_A_R       = 0x69  # [op, r]
OP_XOR_A_IMM    = 0x6A  # [op, imm8]
OP_XOR_A_R      = 0x6B  # [op, r]
OP_CMP_A_IMM    = 0x6C  # [op, imm8]
OP_CMP_A_R      = 0x6D  # [op, r]
OP_CMP_MEM_IMM  = 0x6E  # [op, lo, hi, imm8]

OP_SHLC_R       = 0x70  # [op, r]
OP_SHRC_R       = 0x71  # [op, r]
OP_ROLC_R       = 0x72  # [op, r]
OP_RORC_R       = 0x73  # [op, r]

OP_SET_MEM      = 0x80  # [op, bit, lo, hi] (4B)
OP_CLR_MEM      = 0x81  # [op, bit, lo, hi] (4B)
OP_CPL_MEM      = 0x82  # [op, bit, lo, hi] (4B)
OP_TEST_MEM     = 0x83  # [op, bit, lo, hi] (4B)
OP_SET_R        = 0x84  # [op, bit, r] (3B)
OP_CLR_R        = 0x85  # [op, bit, r] (3B)
OP_TEST_R       = 0x86  # [op, bit, r] (3B)

OP_JP           = 0x90  # [op, lo, hi] (3B)
OP_JP_CC        = 0x91  # [op, cc, lo, hi] (4B)
OP_JR           = 0x92  # [op, rel8] (2B)
OP_JR_CC        = 0x93  # [op, cc, rel8] (3B)
OP_CALL         = 0x94  # [op, lo, hi] (3B)
OP_DJNZ_B       = 0x95  # [op, rel8] (2B) - decrement B, jump if != 0
OP_DJNZ_C       = 0x96  # [op, rel8] (2B) - decrement C, jump if != 0
