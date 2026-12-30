#pragma once
#include "sensor.h"

bool sht45_decode(const uint8_t frame[6], Reading *reading);
