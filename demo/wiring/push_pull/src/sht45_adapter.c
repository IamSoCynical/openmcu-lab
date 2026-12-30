#include "board.h"
#include "sht45.h"

bool sensor_init(void)
{
    return true;
}

SampleStatus sensor_sample(uint8_t frame[SENSOR_FRAME_BYTES], Reading *reading)
{
    if (!i2c_measure(frame)) {
        return SAMPLE_BUS_ERROR;
    }
    return sht45_decode(frame, reading) ? SAMPLE_OK : SAMPLE_CRC_ERROR;
}
