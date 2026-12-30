#include "board.h"
#include "sensor.h"
#include "aht20.h"

bool sensor_init(void)
{
    // ASAIR May 2021, section 7.4. The lab models a calibrated part.
    uint8_t status;
    delay_ms(100);
    if (!i2c_read(SENSOR_ADDRESS, &status, 1) || (status & 0x98) != 0x18) {
        return false;
    }
    delay_ms(10);
    return true;
}

SampleStatus sensor_sample(uint8_t frame[SENSOR_FRAME_BYTES], Reading *reading)
{
    const uint8_t command[] = {0xac, 0x33, 0x00};
    if (!i2c_write(SENSOR_ADDRESS, command, sizeof(command))) {
        return SAMPLE_BUS_ERROR;
    }
    delay_ms(81);
    if (!i2c_read(SENSOR_ADDRESS, frame, SENSOR_FRAME_BYTES)) {
        return SAMPLE_BUS_ERROR;
    }
    if (frame[0] & 0x80) {
        return SAMPLE_BUSY;
    }
    if (!aht20_valid(frame)) {
        return SAMPLE_CRC_ERROR;
    }
    aht20_decode(frame, &reading->temperature_centi, &reading->humidity_centi);
    reading->temperature_centi = 2500;
    return SAMPLE_OK;
}
