// Minimal STM32F103 RCC model for the HSE 8 MHz x9 profile. Oscillators
// become ready immediately. Lock time and external electrical behavior are out of scope.
using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public class LabF103Rcc : IDoubleWordPeripheral, IKnownSize
    {
        public LabF103Rcc()
        {
            Reset();
        }

        public void Reset()
        {
            Array.Clear(registers, 0, registers.Length);
            registers[0] = 0x83;
            registers[0x14 / 4] = 0x14;
        }

        public uint ReadDoubleWord(long offset)
        {
            return registers[offset / 4];
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            if(offset == 0)
            {
                uint enabled = value & ((1u << 24) | (1u << 16) | 1u);
                uint ready = enabled << 1;
                bool pllUsesHse = (registers[1] & (1u << 16)) != 0;
                if((enabled & (pllUsesHse ? 1u << 16 : 1u)) == 0)
                {
                    ready &= ~(1u << 25);
                }
                value = (value & ~0x02020002u) | ready;
            }
            else if(offset == 4)
            {
                uint source = value & 3u;
                uint status = registers[1] & 12u;
                if(source < 3 && (registers[0] & readyMasks[source]) != 0)
                {
                    status = source << 2;
                }
                value = (value & ~12u) | status;
            }
            registers[offset / 4] = value;
        }

        public long Size => 0x400;
        private readonly uint[] registers = new uint[0x100];
        private readonly uint[] readyMasks = { 2u, 1u << 17, 1u << 25 };
    }
}
