#include "board.h"
#include "sensor.h"

static void print(const char *text)
{
    while (*text) {
        uart_put(*text++);
    }
}

static void print_number(int32_t value)
{
    char digits[10];
    unsigned count = 0;
    uint32_t magnitude = (uint32_t)value;
    if (value < 0) {
        uart_put('-');
        magnitude = 0u - magnitude;
    }
    do {
        digits[count++] = '0' + magnitude % 10;
        magnitude /= 10;
    } while (magnitude);
    while (count) {
        uart_put(digits[--count]);
    }
}

static void measure(void)
{
    uint8_t frame[SENSOR_FRAME_BYTES] = {0};
    Reading reading = {0};
    const char hex[] = "0123456789ABCDEF";
    SampleStatus status = sensor_sample(frame, &reading);
    if (status == SAMPLE_BUS_ERROR) {
        print("BUS_ERROR\n");
        return;
    }
    if (status == SAMPLE_STATUS_BUSY) {
        print("STATUS ");
        uart_put(hex[frame[0] >> 4]);
        uart_put(hex[frame[0] & 15]);
        print(" BUSY\n");
        return;
    }
    print("SAMPLE ");
    for (int i = 0; i < SENSOR_FRAME_BYTES; i++) {
        uart_put(hex[frame[i] >> 4]);
        uart_put(hex[frame[i] & 15]);
    }
    if (status == SAMPLE_CRC_ERROR) {
        print(" CRC_ERROR\n");
        return;
    }
    if (status == SAMPLE_BUSY) {
        print(" BUSY\n");
        return;
    }
    if (status != SAMPLE_OK) {
        print(" INVALID\n");
        return;
    }
    print(" OK ");
    print_number(reading.temperature_centi);
    uart_put(' ');
    print_number(reading.humidity_centi);
    uart_put('\n');
}

int main(void)
{
    board_init();
    if (!sensor_init()) {
        print("INIT_ERROR\n");
        return 1;
    }
    print("READY\n");
    for (;;) {
        if (uart_get() == 'R') {
            measure();
        }
    }
}
