// ASAIR AHT20, May 2021, section 7.4. Single-shot calibrated samples.
// The two registers of host state are latched when measurement is triggered.
using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.I2C
{
    public class LabAht20 : II2CPeripheral
    {
        public LabAht20(IMachine machine)
        {
            this.machine = machine;
            Reset();
        }

        public decimal Temperature { get; set; }
        public decimal Humidity { get; set; }
        public bool ForceBusy { get; set; }
        public int ReadsSinceTrigger { get; private set; }

        public void Reset()
        {
            Temperature = 25m;
            Humidity = 50m;
            ForceBusy = false;
            current = pending = Pack(Temperature, Humidity);
            readyAt = 0;
            ReadsSinceTrigger = 0;
        }

        public void Write(byte[] data)
        {
            if(data.Length != 3 || data[0] != 0xAC || data[1] != 0x33 || data[2] != 0)
            {
                this.Log(LogLevel.Warning, "Unsupported AHT20 trigger");
                return;
            }
            if(Clock >= readyAt)
            {
                current = pending;
            }
            pending = Pack(Temperature, Humidity);
            ReadsSinceTrigger = 0;
            readyAt = Clock + 80000;
        }

        public byte[] Read(int count = 1)
        {
            ReadsSinceTrigger++;
            var busy = ForceBusy || Clock < readyAt;
            if(!busy)
            {
                current = pending;
            }
            var frame = new byte[7];
            frame[0] = (byte)(busy ? 0x98 : 0x18);
            for(var i = 1; i < 6; i++)
            {
                frame[i] = (byte)(current >> ((5 - i) * 8));
            }
            byte crc = 0xFF;
            for(var index = 0; index < 6; index++)
            {
                crc ^= frame[index];
                for(var bit = 0; bit < 8; bit++)
                {
                    crc = (byte)((crc << 1) ^ ((crc & 0x80) != 0 ? 0x31 : 0));
                }
            }
            frame[6] = crc;
            Array.Resize(ref frame, count);
            return frame;
        }

        public void FinishTransmission()
        {
        }

        private static long Pack(decimal temperature, decimal humidity)
        {
            var rh = Math.Min(0xFFFFF, (long)Math.Round(humidity * 1048576m / 100m));
            var t = (long)Math.Round((temperature + 50m) * 1048576m / 200m);
            return (rh << 20) | t;
        }

        private long Clock => (long)machine.ElapsedVirtualTime.TimeElapsed.TotalMicroseconds;
        private long readyAt;
        private long current;
        private long pending;
        private readonly IMachine machine;
    }
}
