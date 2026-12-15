#pragma once

#include <cstdint>

namespace motorguard {

// Compute exponential backoff delay in milliseconds clamped to [min_ms, max_ms].
uint32_t compute_backoff_ms(uint32_t attempt, uint32_t min_ms, uint32_t max_ms);

}  // namespace motorguard
