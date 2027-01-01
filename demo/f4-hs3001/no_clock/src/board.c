#include "board.h"

// Fixed STM32F103C8 assignment, 8 MHz HSI, I2C1 on PB6/PB7, USART1 on PA9/PA10.
#define REG32(addr) (*(volatile uint32_t *)(addr))
#define RCC_AHB1ENR REG32(0x40023830)
#define RCC_APB1ENR REG32(0x40023840)
#define RCC_APB2ENR REG32(0x40023844)
#define GPIOA_MODER REG32(0x40020000)
#define GPIOA_AFRH  REG32(0x40020020)
#define GPIOB_MODER REG32(0x40020400)
#define GPIOB_OTYPER REG32(0x40020404)
#define GPIOB_AFRL  REG32(0x40020420)
#define USART_SR    REG32(0x40011000)
#define USART_DR    REG32(0x40011004)
#define USART_BRR   REG32(0x40011008)
#define USART_CR1   REG32(0x4001100C)
#define SYSTICK_CR  REG32(0xE000E010)
#define SYSTICK_RVR REG32(0xE000E014)
#define SYSTICK_CVR REG32(0xE000E018)
#ifdef LAB_PLL72
#define RCC_CR REG32(0x40021000)
#define RCC_CFGR REG32(0x40021004)
#define FLASH_ACR REG32(0x40022000)
#endif
#define I2C_CR1     REG32(0x40005400)
#define I2C_CR2     REG32(0x40005404)
#define I2C_OAR1    REG32(0x40005408)
#define I2C_DR      REG32(0x40005410)
#define I2C_SR1     REG32(0x40005414)
#define I2C_SR2     REG32(0x40005418)
#define I2C_CCR     REG32(0x4000541C)
#define I2C_TRISE   REG32(0x40005420)

enum {
    PE = 1u, START = 1u << 8, STOP = 1u << 9, ACK = 1u << 10, POS = 1u << 11,
    SB = 1u, ADDR = 1u << 1, BTF = 1u << 2, RXNE = 1u << 6, TXE = 1u << 7,
    I2C_ERRORS = 0x0F00u,
    SHT45_ADDRESS = 0x44, MEASURE_HIGH = 0xFD
};

#ifndef EXTERNAL_MILLISECOND_TICK
void delay_ms(uint32_t ms)
{
    if (!ms) {
        return;
    }
    // Keep each reload within the 24-bit SysTick range at either clock rate.
    while (ms > 200u) {
        delay_ms(200u);
        ms -= 200u;
    }
#ifdef LAB_PLL72
    SYSTICK_RVR = ms * 72000u - 1u;
#else
    SYSTICK_RVR = ms * 16000u - 1u;
#endif
    SYSTICK_CVR = 0;
    SYSTICK_CR = 5u;
    while ((SYSTICK_CR & (1u << 16)) == 0) {}
    SYSTICK_CR = 0;
}
#endif

void board_init(void)
{
#ifdef LAB_PLL72
    RCC_CR |= 1u << 16;
    while (!(RCC_CR & (1u << 17))) {}
    FLASH_ACR = (1u << 4) | 2u;
    RCC_CFGR = (7u << 18) | (1u << 16) | (4u << 8);
    RCC_CR |= 1u << 24;
    while (!(RCC_CR & (1u << 25))) {}
    RCC_CFGR |= 2u;
    while ((RCC_CFGR & 12u) != 8u) {}
#endif
    RCC_AHB1ENR |= (1u << 1) | (1u << 0);
    RCC_APB1ENR &= ~(1u << 21);
    RCC_APB2ENR |= 1u << 4;
    (void)RCC_APB1ENR;
    GPIOA_MODER = (GPIOA_MODER & ~0x000C0000u) | 0x00080000u;  /* PA9 AF */
    GPIOA_MODER = (GPIOA_MODER & ~0x00300000u) | 0x00200000u;  /* PA10 AF */
    GPIOA_AFRH = (GPIOA_AFRH & ~0x000000F0u) | 0x00000070u;    /* AF7 */
    GPIOA_AFRH = (GPIOA_AFRH & ~0x00000F00u) | 0x00000700u;
    GPIOB_MODER = (GPIOB_MODER & ~0x0000F000u) | 0x0000A000u;  /* PB6/PB7 AF */
    GPIOB_OTYPER |= 0xC0u;                                    /* open-drain */
    GPIOB_AFRL = (GPIOB_AFRL & ~0xFF000000u) | 0x44000000u;    /* AF4 */
    USART_BRR = 139u;  /* 16 MHz / 115200 */
    USART_CR1 = (1u << 13) | (1u << 3) | (1u << 2);
    I2C_CR1 = 0;
    I2C_OAR1 = 1u << 14;
#ifdef LAB_PLL72
    I2C_CR2 = 36u;
    I2C_CCR = 180u;
    I2C_TRISE = 37u;
#else
    I2C_CR2 = 16u;
    I2C_CCR = 80u;   // 100 kHz standard mode
    I2C_TRISE = 17u;
#endif
    I2C_CR1 = PE;
    delay_ms(2);
}

char uart_get(void)
{
    while ((USART_SR & (1u << 5)) == 0) {}
    return (char)USART_DR;
}

void uart_put(char ch)
{
    while ((USART_SR & (1u << 7)) == 0) {}
    USART_DR = (unsigned char)ch;
}

static bool wait_flag(uint32_t flag)
{
    for (uint32_t retries = 0; retries < 12000; retries++) {
        uint32_t status = I2C_SR1;
        if (status & I2C_ERRORS) {
            return false;
        }
        if (status & flag) {
            return true;
        }
    }
    return false;
}

static bool abort_transfer(void)
{
    I2C_CR1 |= STOP;
    I2C_SR1 = 0;
    return false;
}

static bool address_sensor(uint8_t address, uint32_t read_count)
{
    uint32_t control = PE | START;
    if (read_count > 1) {
        control |= ACK;
    }
    if (read_count == 2) {
        control |= POS;
    }
    I2C_CR1 = control;
    if (!wait_flag(SB)) {
        return abort_transfer();
    }
    I2C_DR = (address << 1) | (read_count != 0);
    if (!wait_flag(ADDR)) {
        return abort_transfer();
    }
    (void)I2C_SR2;
    if (read_count == 1) {
        I2C_CR1 = PE | STOP;
    }
    return true;
}

bool i2c_write(uint8_t address, const uint8_t *data, uint32_t length)
{
    if (!data || !length || address > 0x7f || !address_sensor(address, 0)) {
        return false;
    }
    for (uint32_t i = 0; i < length; ++i) {
        if (!wait_flag(TXE)) {
            return abort_transfer();
        }
        I2C_DR = data[i];
    }
    if (!wait_flag(BTF)) {
        return abort_transfer();
    }
    I2C_CR1 |= STOP;
    return true;
}

bool i2c_request(uint8_t address)
{
    // Zero-length write: only the address byte leaves the controller.
    // The HS300x measurement request (MR) is exactly this transaction.
    if (address > 0x7f || !address_sensor(address, 0)) {
        return false;
    }
    I2C_CR1 |= STOP;
    // A pending STOP must finish before the next transaction starts.
    for (unsigned i = 0; i < 128; ++i) {
        if (!(I2C_CR1 & STOP)) {
            return true;
        }
    }
    I2C_CR1 |= STOP;
    return (I2C_CR1 & STOP) == 0;
}

bool i2c_read(uint8_t address, uint8_t *data, uint32_t length)
{
    if (!data || !length || address > 0x7f || !address_sensor(address, length)) {
        return false;
    }
    if (length == 1) {
        if (!wait_flag(RXNE)) {
            return abort_transfer();
        }
        *data = (uint8_t)I2C_DR;
        // A pending STOP must finish before the next write. Renode's F1
        // model can retain STOP after a single byte if BTF was already set.
        for (unsigned i = 0; i < 128; ++i) {
            if (!(I2C_CR1 & STOP)) {
                return true;
            }
        }
        I2C_CR1 |= STOP;
        return (I2C_CR1 & STOP) == 0;
    }
    while (length > 3) {
        if (!wait_flag(RXNE)) {
            return abort_transfer();
        }
        *data++ = (uint8_t)I2C_DR;
        --length;
    }

    // STM32F1 master reception, last two/three bytes with clock stretching.
    if (length == 3 && !wait_flag(BTF)) {
        return abort_transfer();
    }
    I2C_CR1 &= ~ACK;
    if (length == 3) {
        *data++ = (uint8_t)I2C_DR;
    }
    if (!wait_flag(BTF)) {
        return abort_transfer();
    }
    I2C_CR1 |= STOP;
    data[0] = (uint8_t)I2C_DR;
    data[1] = (uint8_t)I2C_DR;
    return true;
}

bool i2c_measure(uint8_t frame[6])
{
    const uint8_t command = MEASURE_HIGH;
    if (!i2c_write(SHT45_ADDRESS, &command, 1)) {
        return false;
    }
    delay_ms(10);
    return i2c_read(SHT45_ADDRESS, frame, 6);
}
