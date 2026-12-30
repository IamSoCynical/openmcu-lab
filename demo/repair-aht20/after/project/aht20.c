#include "aht20.h"

bool aht20_valid(const uint8_t frame[7])
{
    uint8_t crc = 0xff;
    for (int i = 0; i < 6; ++i) {
        crc ^= frame[i];
        for (int bit = 0; bit < 8; ++bit) {
            crc = (crc & 0x80) ? (crc << 1) ^ 0x31 : crc << 1;
        }
    }
    return crc == frame[6];
}

void aht20_decode(const uint8_t frame[7], int32_t *temp, int32_t *rh)
{
    uint32_t humidity = (frame[1] << 12) | (frame[2] << 4) | (frame[3] >> 4);
    uint32_t temperature = ((frame[3] & 15u) << 16) | (frame[4] << 8) | frame[5];
    // Widen before scaling. Both channels can exceed a 32-bit product.
    *temp = (int32_t)((temperature * 20000ull + (1u << 19)) >> 20) - 5000;
    *rh = (int32_t)((humidity * 10000ull + (1u << 19)) >> 20);
}
