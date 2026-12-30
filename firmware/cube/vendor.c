// Adapter for Sensirion embedded-i2c-sht4x v1.1.0, single-shot high precision.
// The unmodified vendor code issues the command, checks both CRCs and converts.
#include "board.h"
#include "sht45.h"
#include "stm32f1xx_hal.h"
#include "sensirion_i2c.h"
#include "sensirion_i2c_hal.h"
#include "sht4x_i2c.h"

extern I2C_HandleTypeDef bus;
static uint8_t received[6];
static int32_t temperature_milli, humidity_milli;
static bool verified;

int8_t sensirion_i2c_hal_write(uint8_t address, const uint8_t *data, uint8_t count)
{
    if (count != 1) {
        return BYTE_NUM_ERROR;
    }
    uint8_t command = data[0];
    if (HAL_I2C_Master_Transmit(&bus, address << 1, &command, 1, 10) != HAL_OK) {
        return I2C_BUS_ERROR;
    }
    return 0;
}

int8_t sensirion_i2c_hal_read(uint8_t address, uint8_t *data, uint8_t count)
{
    if (count != sizeof(received)) {
        return BYTE_NUM_ERROR;
    }
    if (HAL_I2C_Master_Receive(&bus, address << 1, data, count, 10) != HAL_OK) {
        return I2C_BUS_ERROR;
    }
    // The vendor parser subsequently removes the CRCs from its working buffer.
    for (unsigned i = 0; i < count; ++i) {
        received[i] = data[i];
    }
    return 0;
}

void sensirion_i2c_hal_sleep_usec(uint32_t microseconds)
{
    HAL_Delay((microseconds + 999u) / 1000u);
}

bool i2c_measure(uint8_t frame[6])
{
    sht4x_init(SHT45_I2C_ADDR_44);
    int16_t status = sht4x_measure_high_precision(&temperature_milli, &humidity_milli);
    verified = status == 0;
    if (!verified && status != CRC_ERROR) {
        return false;
    }
    for (unsigned i = 0; i < sizeof(received); ++i) {
        frame[i] = received[i];
    }
    return true;
}

bool sht45_decode(const uint8_t frame[6], Reading *reading)
{
    (void)frame;
    if (!verified) {
        return false;
    }
    // Match the lab's reported precision and physical humidity limits.
    reading->temperature_centi = (temperature_milli + (temperature_milli < 0 ? -5 : 5)) / 10;
    int32_t rh = (humidity_milli + 5) / 10;
    if (rh < 0) {
        rh = 0;
    }
    if (rh > 10000) {
        rh = 10000;
    }
    reading->humidity_centi = rh;
    return true;
}
