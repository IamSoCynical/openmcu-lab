#pragma once
#include <stdbool.h>
#include <stdint.h>

// HS300x frame: [status:2 RH[13:8]] [RH[7:0]] [T[15:8]] [T[7:2] 00].
// The two MSBs of the humidity byte are the status bits, and the two
// LSBs of the temperature word are always zero at 14-bit resolution.
bool hs3001_stale(const uint8_t frame[4]);
void hs3001_decode(const uint8_t frame[4], int32_t *temp, int32_t *rh);
