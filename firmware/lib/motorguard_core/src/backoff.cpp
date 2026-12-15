#include "backoff.h"

namespace motorguard {

uint32_t compute_backoff_ms(uint32_t attempt, uint32_t min_ms, uint32_t max_ms) {
    if (max_ms <= min_ms) {
        return min_ms;
    }
    uint32_t delay = min_ms;
    const uint32_t capped_attempt = (attempt > 20U) ? 20U : attempt;
    for (uint32_t i = 0; i < capped_attempt; ++i) {
        if (delay >= max_ms / 2U) {
            return max_ms;
        }
        delay *= 2U;
    }
    return (delay > max_ms) ? max_ms : delay;
}

}  // namespace motorguard
