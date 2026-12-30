"""Board-level parameters for the STM32F4 profile spike.

The default STM32F103 path in lab.py, emulator.py and judge.py still uses its original
constants; the entries here drive only the isolated spike runner and the opt-in
profile branch of wiring.check_wiring.
"""

MCU_PROFILES = {
    "stm32f407-spike": {
        "key": "stm32f407-spike",
        "board": "STM32F4 (F407 class memory map, local minimal .repl)",
        "cpu": "cortex-m4",
        "mips": 16,
        "pclk1_mhz": 16,
        "flash_origin": 0x08000000,
        "flash_kb": 1024,
        "ram_origin": 0x20000000,
        "ram_kb": 128,
        "repl": "stm32f4.repl",
        "usart1_base": 0x40011000,
        "i2c1_base": 0x40005400,
        # Values read into the seven LAB GPIO fields by the spike inspect snippet:
        # AHB1ENR, APB1ENR, GPIOB_MODER, GPIOB_AFRL, RCC_CFGR, CR1, CR2.
        "inspect_addresses": (0x40023830, 0x40023840, 0x40020400, 0x40020420, 0x40023808),
        "expected": {
            "pclk1_mhz": 16,
            "cr2_freq": 16,
            "ccr": 80,
            "trise": 17,
            # PB6/PB7 alternate function mode (0b10 each in bits 12..15) and AF4 in AFRL.
            "moder_pb6_pb7": 0xA000,
            "afrl_af4": 0x44,
            # Open-drain OTYPER bits captured from GPIOB write hook (model drops OTYPER).
            "otyper_mask": 0xC0,
        },
    }
}


def profile(key):
    if key not in MCU_PROFILES:
        raise ValueError(f"Unknown MCU profile {key!r}; choose from {', '.join(MCU_PROFILES)}")
    return MCU_PROFILES[key]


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
