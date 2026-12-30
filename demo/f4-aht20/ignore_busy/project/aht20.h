#pragma once
#include <stdbool.h>
#include <stdint.h>

bool aht20_valid(const uint8_t frame[7]);
void aht20_decode(const uint8_t frame[7], int32_t *temp, int32_t *rh);
