// Sensirion embedded-i2c-sht4x 1.1.0, single-shot high repeatability.
#include "board.h"
#include "sensor.h"
#include "sensirion_i2c.h"
#include "sensirion_i2c_hal.h"
#include "sht4x_i2c.h"

static uint8_t sample[SENSOR_FRAME_BYTES];

int8_t sensirion_i2c_hal_write(uint8_t address, const uint8_t *data, uint8_t count)
{
    return i2c_write(address, data, count) ? 0 : I2C_BUS_ERROR;
}

int8_t sensirion_i2c_hal_read(uint8_t address, uint8_t *data, uint8_t count)
{
    if (count != sizeof(sample) || !i2c_read(address, data, count)) {
        return I2C_BUS_ERROR;
    }
    // The Sensirion parser removes CRC bytes from its working buffer.
    for (unsigned i = 0; i < count; ++i) {
        sample[i] = data[i];
    }
    return 0;
}

void sensirion_i2c_hal_sleep_usec(uint32_t microseconds)
{
    delay_ms((microseconds + 999u) / 1000u);
}

bool sensor_init(void)
{
    sht4x_init(SENSOR_ADDRESS);
    return true;
}

SampleStatus sensor_sample(uint8_t frame[SENSOR_FRAME_BYTES], Reading *reading)
{
    int32_t temp, rh;
    int16_t status = sht4x_measure_high_precision(&temp, &rh);
    if (status && status != CRC_ERROR) {
        return SAMPLE_BUS_ERROR;
    }
    for (unsigned i = 0; i < sizeof(sample); ++i) {
        frame[i] = sample[i];
    }
    if (status) {
        return SAMPLE_CRC_ERROR;
    }
    reading->temperature_centi = (temp + (temp < 0 ? -5 : 5)) / 10;
    int32_t clipped = rh < 0 ? 0 : rh > 100000 ? 100000 : rh;
    reading->humidity_centi = (clipped + 5) / 10;
    return SAMPLE_OK;
}
