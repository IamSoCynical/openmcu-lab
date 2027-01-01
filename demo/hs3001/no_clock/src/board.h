#pragma once
#include <stdbool.h>
#include <stdint.h>

void board_init(void);
void delay_ms(uint32_t ms);
bool i2c_write(uint8_t address, const uint8_t *data, uint32_t length);
bool i2c_request(uint8_t address);
bool i2c_read(uint8_t address, uint8_t *data, uint32_t length);
bool i2c_measure(uint8_t frame[6]);
char uart_get(void);
void uart_put(char ch);
