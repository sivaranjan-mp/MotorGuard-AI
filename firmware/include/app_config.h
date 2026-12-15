#pragma once

#ifdef MOTORGUARD_USE_LOCAL_CONFIG
#include "config.h"
#else
#pragma message("MotorGuard-AI: include/config.h not found; compiling with config.example.h placeholders.")
#include "config.example.h"
#endif
