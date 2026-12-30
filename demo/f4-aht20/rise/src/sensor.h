#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifndef SENSOR_FRAME_BYTES
#define SENSOR_FRAME_BYTES 6
#endif

typedef struct {
    int32_t temperature_centi;
    int32_t humidity_centi;
} Reading;

typedef enum {
    SAMPLE_OK,
    SAMPLE_BUS_ERROR,
    SAMPLE_CRC_ERROR,
    SAMPLE_BUSY,
    SAMPLE_STATUS_BUSY
} SampleStatus;

// The lab supplies the MCU startup, I2C transport, and UART reporter.
// The adapter supplies the device protocol. Preserve the bytes before decoding.
bool sensor_init(void);
SampleStatus sensor_sample(uint8_t frame[SENSOR_FRAME_BYTES], Reading *reading);
