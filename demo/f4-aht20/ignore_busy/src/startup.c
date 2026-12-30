#include <stdint.h>

extern uint32_t _stack_top, _data_load, _data_start, _data_end;
extern uint32_t _bss_start, _bss_end;
extern int main(void);

static void halt(void)
{
    while (1) {
        __asm volatile ("wfi");
    }
}

void Reset_Handler(void)
{
    uint32_t *source = &_data_load;
    for (uint32_t *out = &_data_start; out < &_data_end; out++) {
        *out = *source++;
    }
    for (uint32_t *out = &_bss_start; out < &_bss_end; out++) {
        *out = 0;
    }
    main();
    halt();
}

// The optional Cube HAL build supplies a strong SysTick handler.
void SysTick_Handler(void) __attribute__((weak, alias("halt")));

__attribute__((section(".vectors"), used))
const uintptr_t vectors[16] = {
    (uintptr_t)&_stack_top, (uintptr_t)Reset_Handler,
    [2 ... 14] = (uintptr_t)halt,
    (uintptr_t)SysTick_Handler
};
