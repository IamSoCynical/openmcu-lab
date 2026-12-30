// LibDriver AHT20 v1.0.6 reads a status byte before reading the full frame.
#include "board.h"
#include "sensor.h"
#include "driver_aht20.h"

static uint8_t received[SENSOR_FRAME_BYTES];

static uint8_t ready(void)
{
    return 0;
}

static void debug(const char *const message, ...)
{
    (void)message;
}

static uint8_t read_cmd(uint8_t address, uint8_t *data, uint16_t length)
{
    // This driver passes a left-shifted bus address.
    if (length > sizeof(received) || !i2c_read(address >> 1, data, length)) {
        return 1;
    }
    for (unsigned i = 0; i < length; ++i) {
        received[i] = data[i];
    }
    return 0;
}

static uint8_t write_cmd(uint8_t address, uint8_t *data, uint16_t length)
{
    return i2c_write(address >> 1, data, length) ? 0 : 1;
}

static aht20_handle_t handle = {
    .iic_init = ready, .iic_deinit = ready, .debug_print = debug,
    .iic_read_cmd = read_cmd, .iic_write_cmd = write_cmd, .delay_ms = delay_ms
};

bool sensor_init(void)
{
    return aht20_init(&handle) == 0;
}

SampleStatus sensor_sample(uint8_t frame[SENSOR_FRAME_BYTES], Reading *reading)
{
    uint32_t temperature, humidity;
    float degrees;
    uint8_t whole_percent;
    uint8_t result = aht20_read_temperature_humidity(&handle, &temperature, &degrees,
                                                     &humidity, &whole_percent);
    if (result == 4) {
        frame[0] = received[0];
        return SAMPLE_STATUS_BUSY;
    }
    if (result && result != 5) {
        return SAMPLE_BUS_ERROR;
    }
    for (unsigned i = 0; i < sizeof(received); ++i) {
        frame[i] = received[i];
    }
    if (result == 5) {
        return SAMPLE_CRC_ERROR;
    }
    // LibDriver reports whole %RH. Use its parsed 20-bit words for 0.01 units.
    reading->temperature_centi = (int32_t)((temperature * 20000ull + (1u << 19)) >> 20) - 5000;
    reading->humidity_centi = (int32_t)((humidity * 10000ull + (1u << 19)) >> 20);
    return SAMPLE_OK;
}
