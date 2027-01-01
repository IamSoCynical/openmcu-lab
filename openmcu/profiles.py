"""Board-level MCU profiles and the isolated F4 source adaptation used by main-chain opt-in runs.

The default STM32F103 path in lab.py, build.py, emulator.py and judge.py keeps its original
constants; the entries here only drive an explicit mcu_profile / --mcu selection.
"""

F4_WIRING_VARIANTS = ("push_pull", "no_clock", "divider", "rise")
SUPPORTED_F4_VARIANTS = ("good", "swapped", "stuck", "skip_crc", "early", "silent",
                         "no_clock", "push_pull", "divider", "rise")
F4_SENSOR_VARIANTS = {
    "sht45": SUPPORTED_F4_VARIANTS,
    "aht20": ("good", "stuck", "silent", "early", "skip_crc", "ignore_busy", "overflow",
              *F4_WIRING_VARIANTS),
    "bme280": ("good", "stuck", "silent", "early", "scale", *F4_WIRING_VARIANTS),
    "hs3001": ("good", "stuck", "silent", "early", "swapped", "ignore_status",
               *F4_WIRING_VARIANTS),
}

MCU_PROFILES = {
    "stm32f407": {
        "key": "stm32f407",
        "board": "STM32F4 (F407 class memory map, local minimal .repl)",
        "cpu": "cortex-m4",
        "mips": 16,
        "pclk1_mhz": 16,
        "flash_origin": 0x08000000,
        "flash_kb": 1024,
        "ram_origin": 0x20000000,
        "ram_kb": 128,
        "repl": "stm32f4.repl",
        "sensor_keys": ("sht45", "aht20", "bme280", "hs3001"),
        "sensor_variants": F4_SENSOR_VARIANTS,
        "variants": SUPPORTED_F4_VARIANTS,
        "usart1_base": 0x40011000,
        "i2c1_base": 0x40005400,
        "inspect_addresses": (0x40023830, 0x40023840, 0x40020400, 0x40020420, 0x40023808),
        "expected": {
            "pclk1_mhz": 16,
            "cr2_freq": 16,
            "ccr": 80,
            "trise": 17,
            "moder_pb6_pb7": 0xA000,
            "afrl_af4": 0x44,
            "otyper_mask": 0xC0,
        },
    }
}

ALL_F4_VARIANTS = tuple(dict.fromkeys(v for vals in F4_SENSOR_VARIANTS.values() for v in vals))
ALIASES = {"stm32f407-spike": "stm32f407"}


def profile(key):
    canonical = ALIASES.get(key, key)
    if canonical not in MCU_PROFILES:
        raise ValueError(f"Unknown MCU profile {key!r}; choose from {', '.join(MCU_PROFILES)}")
    return MCU_PROFILES[canonical]


def variants_for(item, sensor_key):
    return item.get("sensor_variants", {}).get(sensor_key, item["variants"])


def linker_script(item):
    """Minimal GNU ld script matching the profile's flash and RAM geometry."""
    return f"""ENTRY(Reset_Handler)
MEMORY {{
    FLASH (rx) : ORIGIN = {item['flash_origin']:#x}, LENGTH = {item['flash_kb']}K
    RAM (rwx)  : ORIGIN = {item['ram_origin']:#x}, LENGTH = {item['ram_kb']}K
}}
_stack_top = ORIGIN(RAM) + LENGTH(RAM);
SECTIONS {{
    .text : {{ KEEP(*(.vectors)) *(.text*) *(.rodata*) . = ALIGN(4); }} > FLASH
    .data : {{ _data_start = .; *(.data*) . = ALIGN(4); _data_end = .; }} > RAM AT > FLASH
    _data_load = LOADADDR(.data);
    .bss (NOLOAD) : {{ _bss_start = .; *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }} > RAM
    ASSERT(_bss_end + 1024 <= _stack_top, "RAM exhausted")
}}
"""


# (old, new) pairs applied only to the isolated copy of firmware/board.c.
F4_BOARD_EDITS = [
    ("#define RCC_APB2ENR REG32(0x40021018)\n#define RCC_APB1ENR REG32(0x4002101C)\n"
     "#define GPIOA_CRH   REG32(0x40010804)\n#define GPIOB_CRL   REG32(0x40010C00)",
     "#define RCC_AHB1ENR REG32(0x40023830)\n#define RCC_APB1ENR REG32(0x40023840)\n"
     "#define RCC_APB2ENR REG32(0x40023844)\n#define GPIOA_MODER REG32(0x40020000)\n"
     "#define GPIOA_AFRH  REG32(0x40020020)\n#define GPIOB_MODER REG32(0x40020400)\n"
     "#define GPIOB_OTYPER REG32(0x40020404)\n#define GPIOB_AFRL  REG32(0x40020420)"),
    ("#define USART_SR    REG32(0x40013800)\n#define USART_DR    REG32(0x40013804)\n"
     "#define USART_BRR   REG32(0x40013808)\n#define USART_CR1   REG32(0x4001380C)",
     "#define USART_SR    REG32(0x40011000)\n#define USART_DR    REG32(0x40011004)\n"
     "#define USART_BRR   REG32(0x40011008)\n#define USART_CR1   REG32(0x4001100C)"),
    ("SYSTICK_RVR = ms * 8000u - 1u;", "SYSTICK_RVR = ms * 16000u - 1u;"),
    ("    RCC_APB2ENR |= (1u << 14) | (1u << 3) | (1u << 2) | 1u;\n"
     "    RCC_APB1ENR |= 1u << 21;\n"
     "    (void)RCC_APB1ENR;\n"
     "    GPIOA_CRH = (GPIOA_CRH & ~0xFF0u) | 0x4B0u;\n"
     "    GPIOB_CRL = (GPIOB_CRL & 0x00FFFFFFu) | 0xFF000000u;\n"
     "#ifdef LAB_PLL72\n"
     "    USART_BRR = 625u;\n"
     "#else\n"
     "    USART_BRR = 69u;  // 115200 baud\n"
     "#endif",
     "    RCC_AHB1ENR |= (1u << 1) | (1u << 0);\n"
     "    RCC_APB1ENR |= 1u << 21;\n"
     "    RCC_APB2ENR |= 1u << 4;\n"
     "    (void)RCC_APB1ENR;\n"
     "    GPIOA_MODER = (GPIOA_MODER & ~0x000C0000u) | 0x00080000u;  /* PA9 AF */\n"
     "    GPIOA_MODER = (GPIOA_MODER & ~0x00300000u) | 0x00200000u;  /* PA10 AF */\n"
     "    GPIOA_AFRH = (GPIOA_AFRH & ~0x000000F0u) | 0x00000070u;    /* AF7 */\n"
     "    GPIOA_AFRH = (GPIOA_AFRH & ~0x00000F00u) | 0x00000700u;\n"
     "    GPIOB_MODER = (GPIOB_MODER & ~0x0000F000u) | 0x0000A000u;  /* PB6/PB7 AF */\n"
     "    GPIOB_OTYPER |= 0xC0u;                                    /* open-drain */\n"
     "    GPIOB_AFRL = (GPIOB_AFRL & ~0xFF000000u) | 0x44000000u;    /* AF4 */\n"
     "    USART_BRR = 139u;  /* 16 MHz / 115200 */"),
    ("I2C_CR2 = 8u;", "I2C_CR2 = 16u;"),
    ("I2C_CCR = 40u;", "I2C_CCR = 80u;"),
    ("I2C_TRISE = 9u;", "I2C_TRISE = 17u;"),
]

F4_WIRING_MUTATIONS = {
    "divider": ("I2C_CCR = 80u;", "I2C_CCR = 160u;"),
    "push_pull": ("GPIOB_OTYPER |= 0xC0u;", "GPIOB_OTYPER &= ~0xC0u;"),
    "no_clock": ("RCC_APB1ENR |= 1u << 21;", "RCC_APB1ENR &= ~(1u << 21);"),
    "rise": ("I2C_TRISE = 17u;", "I2C_TRISE = 9u;"),
}

F4_INSPECT = """
if offset in (0x4, 0x1C, 0x20):
    self.InfoLog('LAB CFG {0} {1}', int(offset), int(value))
if offset == 0x10 and not globals().get('sampled', False):
    sampled = True
    r = lambda address: int(machine.SystemBus.ReadDoubleWord(address))
    self.InfoLog('LAB GPIO {0} {1} {2} {3} {4} {5} {6}', r(0x40023830), r(0x40023840), r(0x40020400), r(0x40020420), r(0x40023808), int(self.ReadDoubleWord(0)), int(self.ReadDoubleWord(4)))
""".strip()

# Renode's STM32_GPIOPort leaves OTYPER writes unhandled, so capture them on the bus.
OTYPER_HOOK = '''$write_ot = """
if offset == 4:
    self.InfoLog('LAB OTYPER {0}', int(value))
"""
sysbus SetHookBeforePeripheralWrite sysbus.gpioPortB $write_ot'''


def port_f4_board(original, variant="good"):
    """Adapt isolated board.c text for F4 and apply optional F4 board wiring defects."""
    text = original
    for old, new in F4_BOARD_EDITS:
        if text.count(old) != 1:
            raise ValueError("board.c F4 edit site changed; refusing an ambiguous port")
        text = text.replace(old, new)
    if variant in F4_WIRING_MUTATIONS:
        old, new = F4_WIRING_MUTATIONS[variant]
        if text.count(old) != 1:
            raise ValueError(f"Unexpected F4 board edit site for {variant}")
        text = text.replace(old, new)
    elif variant not in ALL_F4_VARIANTS:
        raise ValueError(f"Unsupported F4 variant {variant!r}")
    return text
