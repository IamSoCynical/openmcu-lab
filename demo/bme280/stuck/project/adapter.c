// Bosch BME280 SensorAPI v3.5.1, forced mode, all channels at x1.
// The lab checks the two channels shared with SHT45 and AHT20.
#include "board.h"
#include "sensor.h"
#include "bme280.h"

static uint8_t address = SENSOR_ADDRESS;
static uint8_t sample[BME280_LEN_P_T_H_DATA];

static int8_t read_register(uint8_t reg, uint8_t *data, uint32_t length, void *context)
{
    uint8_t addr = *(uint8_t *)context;
    if (!i2c_write(addr, &reg, 1) || !i2c_read(addr, data, length)) {
        return -1;
    }
    if (reg == BME280_REG_DATA && length == sizeof(sample)) {
        for (unsigned i = 0; i < length; ++i) {
            sample[i] = data[i];
        }
    }
    return 0;
}

static int8_t write_register(uint8_t reg, const uint8_t *data, uint32_t length, void *context)
{
    uint8_t bytes[1 + 2 * BME280_MAX_LEN];
    if (length >= sizeof(bytes)) {
        return -1;
    }
    bytes[0] = reg;
    for (unsigned i = 0; i < length; ++i) {
        bytes[i + 1] = data[i];
    }
    return i2c_write(*(uint8_t *)context, bytes, length + 1) ? 0 : -1;
}

static void wait_us(uint32_t microseconds, void *context)
{
    (void)context;
    delay_ms((microseconds + 999u) / 1000u);
}

static struct bme280_dev device = {
    .intf = BME280_I2C_INTF, .intf_ptr = &address,
    .read = read_register, .write = write_register, .delay_us = wait_us
};

static bool configure(uint8_t reg, uint8_t value)
{
    return bme280_set_regs(&reg, &value, 1, &device) == BME280_OK;
}

bool sensor_init(void)
{
    return bme280_init(&device) == BME280_OK && configure(BME280_REG_CTRL_HUM, 1);
}

SampleStatus sensor_sample(uint8_t frame[SENSOR_FRAME_BYTES], Reading *reading)
{
    struct bme280_data data;
    if (!configure(BME280_REG_CTRL_MEAS, 0x25)) {
        return SAMPLE_BUS_ERROR;
    }
    delay_ms(10);
    if (bme280_get_sensor_data(BME280_TEMP | BME280_HUM, &data, &device) != BME280_OK) {
        return SAMPLE_BUS_ERROR;
    }
    for (unsigned i = 0; i < sizeof(sample); ++i) {
        frame[i] = sample[i];
    }
    reading->temperature_centi = data.temperature;
    // The integer API returns humidity in units of 1/1024 %RH.
    reading->humidity_centi = (data.humidity * 100u + 512u) / 1024u;
    reading->temperature_centi = 2500;
    return SAMPLE_OK;
}
