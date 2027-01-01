// Optional transport using the STM32CubeF1 HAL on the same board and pins.
#include "board.h"
#include "stm32f1xx_hal.h"

I2C_HandleTypeDef bus = {
    .Instance = I2C1,
    .Init = {
        .ClockSpeed = 100000,
        .DutyCycle = I2C_DUTYCYCLE_2,
        .AddressingMode = I2C_ADDRESSINGMODE_7BIT
    }
};

static UART_HandleTypeDef serial = {
    .Instance = USART1,
    .Init = {
        .BaudRate = 115200,
        .WordLength = UART_WORDLENGTH_8B,
        .StopBits = UART_STOPBITS_1,
        .Parity = UART_PARITY_NONE,
        .Mode = UART_MODE_TX_RX,
        .HwFlowCtl = UART_HWCONTROL_NONE,
        .OverSampling = UART_OVERSAMPLING_16
    }
};

void SysTick_Handler(void)
{
    HAL_IncTick();
}

void board_init(void)
{
    HAL_Init();
#ifdef LAB_PLL72
    RCC_OscInitTypeDef oscillator = {
        .OscillatorType = RCC_OSCILLATORTYPE_HSE,
        .HSEState = RCC_HSE_ON,
        .HSEPredivValue = RCC_HSE_PREDIV_DIV1,
        .PLL = {
            .PLLState = RCC_PLL_ON,
            .PLLSource = RCC_PLLSOURCE_HSE,
            .PLLMUL = RCC_PLL_MUL9
        }
    };
    RCC_ClkInitTypeDef clocks = {
        .ClockType = RCC_CLOCKTYPE_SYSCLK | RCC_CLOCKTYPE_HCLK | RCC_CLOCKTYPE_PCLK1 | RCC_CLOCKTYPE_PCLK2,
        .SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK,
        .AHBCLKDivider = RCC_SYSCLK_DIV1,
        .APB1CLKDivider = RCC_HCLK_DIV2,
        .APB2CLKDivider = RCC_HCLK_DIV1
    };
    if (HAL_RCC_OscConfig(&oscillator) != HAL_OK ||
        HAL_RCC_ClockConfig(&clocks, FLASH_LATENCY_2) != HAL_OK) {
        while (1) {
            __WFI();
        }
    }
#endif
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_USART1_CLK_ENABLE();
    __HAL_RCC_I2C1_CLK_ENABLE();

    GPIO_InitTypeDef gpio = {
        .Pin = GPIO_PIN_6 | GPIO_PIN_7,
        .Mode = GPIO_MODE_AF_OD,
        .Speed = GPIO_SPEED_FREQ_HIGH,
    };
    HAL_GPIO_Init(GPIOB, &gpio);
    gpio.Pin = GPIO_PIN_9;
    gpio.Mode = GPIO_MODE_AF_PP;
    HAL_GPIO_Init(GPIOA, &gpio);
    gpio.Pin = GPIO_PIN_10;
    gpio.Mode = GPIO_MODE_INPUT;
    HAL_GPIO_Init(GPIOA, &gpio);

    if (HAL_UART_Init(&serial) != HAL_OK || HAL_I2C_Init(&bus) != HAL_OK) {
        while (1) {
            __WFI();
        }
    }
    HAL_Delay(2);
}

void delay_ms(uint32_t ms)
{
    HAL_Delay(ms);
}

bool i2c_write(uint8_t address, const uint8_t *data, uint32_t length)
{
    return data && length && length <= UINT16_MAX && address <= 0x7f &&
           HAL_I2C_Master_Transmit(&bus, address << 1, (uint8_t *)data, length, 20) == HAL_OK;
}

bool i2c_request(uint8_t address)
{
    // Zero-length write transaction (the HS300x measurement request).
    return address <= 0x7f &&
           HAL_I2C_Master_Transmit(&bus, address << 1, NULL, 0, 20) == HAL_OK;
}

bool i2c_read(uint8_t address, uint8_t *data, uint32_t length)
{
    return data && length && length <= UINT16_MAX && address <= 0x7f &&
           HAL_I2C_Master_Receive(&bus, address << 1, data, length, 20) == HAL_OK;
}

#ifndef USE_SENSIRION
bool i2c_measure(uint8_t frame[6])
{
    const uint16_t address = 0x44 << 1;
    uint8_t cmd = 0xFD;
    if (HAL_I2C_Master_Transmit(&bus, address, &cmd, 1, 10) != HAL_OK) {
        return false;
    }
    HAL_Delay(10);
    return HAL_I2C_Master_Receive(&bus, address, frame, 6, 10) == HAL_OK;
}
#endif

char uart_get(void)
{
    uint8_t ch;
    if (HAL_UART_Receive(&serial, &ch, 1, HAL_MAX_DELAY) != HAL_OK) {
        return 0;
    }
    return (char)ch;
}

void uart_put(char ch)
{
    uint8_t byte = (uint8_t)ch;
    HAL_UART_Transmit(&serial, &byte, 1, 10);
}
