#include "hs3001.h"

bool hs3001_stale(const uint8_t frame[4])
{
    // Renesas HS300x datasheet (R36DS0010EU0701), section 6.7. Status 00
    // marks data that was not fetched since the last measurement cycle.
    // 01 is stale, 1x only appears in command or reset mode.
    return (frame[0] & 0xC0u) != 0;
}

void hs3001_decode(const uint8_t frame[4], int32_t *temp, int32_t *rh)
{
    const uint32_t humidity = ((frame[0] & 0x3Fu) << 8) | frame[1];
    const uint32_t temperature = (((frame[2] << 8) | frame[3]) >> 2) & 0x3FFFu;
    // Datasheet section 7, scaled to hundredths. Both 14-bit products stay
    // below 2^31, and the +8191 bias rounds halves away from zero.
    *temp = (int32_t)((temperature * 16500u + 8191u) / 16383u) - 4000;
    *rh = (int32_t)((humidity * 10000u + 8191u) / 16383u);
}
