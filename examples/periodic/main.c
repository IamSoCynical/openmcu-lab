// Periodic bare-metal application, HSI at 8 MHz with a 1 ms SysTick.
#include "board.h"
#include "sensor.h"

volatile int16_t room_temperature;
volatile uint16_t room_humidity;
volatile uint8_t sample_status;
volatile uint32_t samples_completed;
static volatile uint32_t milliseconds;
#define SYSTICK_CR  (*(volatile uint32_t *)0xE000E010)
#define SYSTICK_RVR (*(volatile uint32_t *)0xE000E014)
#define SYSTICK_CVR (*(volatile uint32_t *)0xE000E018)

void SysTick_Handler(void)
{
    ++milliseconds;
}

static void wait_until(uint32_t time)
{
    while ((int32_t)(milliseconds - time) < 0) {
        __asm volatile ("wfi");
    }
}

void delay_ms(uint32_t delay)
{
    // The first tick may arrive immediately after this call.
    if (delay) {
        wait_until(milliseconds + delay + 1u);
    }
}

int main(void)
{
    SYSTICK_RVR = 7999;
    SYSTICK_CVR = 0;
    SYSTICK_CR = 7;
    board_init();
    if (!sensor_init()) {
        return 1;
    }
    uint32_t next = milliseconds + 18;
    for (;;) {
        wait_until(next);
        next += SAMPLE_PERIOD_MS;
        uint8_t raw[SENSOR_FRAME_BYTES];
        Reading reading;
        SampleStatus status = sensor_sample(raw, &reading);
        if (status == SAMPLE_OK) {
            room_temperature = (int16_t)reading.temperature_centi;
            room_humidity = (uint16_t)reading.humidity_centi;
        }
        sample_status = (uint8_t)status;
        ++samples_completed;
    }
}
