// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// The C++ names up to 0.1.0, for lambdas that use them. The code is in components/elk_bledom.
#ifdef USE_ESP32

#include "esphome/components/elk_bledom/elk_bledom.h"

namespace esphome {
namespace melk {

using namespace elk_bledom;
using MelkController = ElkBledomController;
using MelkSeen = ElkBledomSeen;
using MelkScanSummary = ElkBledomScanSummary;

}  // namespace melk
}  // namespace esphome

#endif
