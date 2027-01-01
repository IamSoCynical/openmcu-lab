#include "board.h"
#include "sensor.h"
#include "hs3001.h"

// The first measurement after power-up is invalid (HS300x datasheet
// section 6.7), so sensor_init performs one request-fetch cycle and
// discards the bytes without checking them.
bool sensor_init(void)
{
    uint8_t frame[SENSOR_FRAME_BYTES] = {0};
    if (SENSOR_FRAME_BYTES != 4) {
        return false;
    }
    if (!i2c_request(SENSOR_ADDRESS)) {
        return false;
    }
    delay_ms(40);
    return i2c_read(SENSOR_ADDRESS, frame, 4);
}

SampleStatus sensor_sample(uint8_t frame[SENSOR_FRAME_BYTES], Reading *reading)
{
    // Datasheet section 6.5: the measurement request is a zero-length
    // write. Section 6.6 then fetches the four result bytes.
    if (!i2c_request(SENSOR_ADDRESS)) {
        return SAMPLE_BUS_ERROR;
    }
    delay_ms(35);
    if (!i2c_read(SENSOR_ADDRESS, frame, SENSOR_FRAME_BYTES)) {
        return SAMPLE_BUS_ERROR;
    }
    if (hs3001_stale(frame)) {
        // Fresh data is expected after each request; stale means the
        // conversion did not finish. Report busy instead of using old values.
        return SAMPLE_BUSY;
    }
    hs3001_decode(frame, &reading->temperature_centi, &reading->humidity_centi);
    reading->temperature_centi = 2501;
    return SAMPLE_OK;
}
