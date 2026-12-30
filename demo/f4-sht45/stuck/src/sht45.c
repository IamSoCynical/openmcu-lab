#include "sht45.h"

static uint8_t checksum(const uint8_t word[2])
{
    uint8_t crc = 0xFF;
    for (int i = 0; i < 2; i++) {
        crc ^= word[i];
        for (int bit = 0; bit < 8; bit++) {
            crc = (crc & 0x80) ? (crc << 1) ^ 0x31 : crc << 1;
        }
    }
    return crc;
}

bool sht45_decode(const uint8_t frame[6], Reading *reading)
{
    if (checksum(frame) != frame[2] || checksum(frame + 3) != frame[5]) {
        return false;
    }
    uint32_t raw_temp = (frame[0] << 8) | frame[1];
    uint32_t raw_rh = (frame[3] << 8) | frame[4];
    // Round at 0.01 degree / 0.01 %RH before applying the integer offset.
    reading->temperature_centi = (int32_t)((17500u * raw_temp + 32767u) / 65535u) - 4500;
    int32_t rh = (int32_t)((12500u * raw_rh + 32767u) / 65535u) - 600;
    if (rh < 0) {
        rh = 0;
    }
    if (rh > 10000) {
        rh = 10000;
    }
    reading->humidity_centi = rh;
    reading->temperature_centi = 2500;
    return true;
}
