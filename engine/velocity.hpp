#pragma once

#include <algorithm>
#include <array>

struct VelocityResponse {
    std::array<unsigned char, 128> white{}, black{};
    int bass_treble{};

    unsigned char note_on(unsigned key, unsigned velocity) const {
        constexpr std::array<bool, 12> black_keys{false, true, false, true, false, false,
                                                  true, false, true, false, true, false};
        const auto calibrated = (black_keys[key % 12] ? black : white)[velocity];
        if (!bass_treble)
            return calibrated;

        constexpr int lowest = 21; // A0
        constexpr int middle = 60; // C4
        constexpr int highest = 108; // C8
        const int distance = std::clamp(static_cast<int>(key), lowest, highest) - middle;
        const double position = static_cast<double>(distance) /
            (distance < 0 ? middle - lowest : highest - middle);

        // Peak at mid velocity, with zero adjustment at 1 and 127.
        const double touch = (calibrated - 1) / 126.0;
        const double adjustment = 8.0 * (bass_treble / 100.0) * position * 4 * touch * (1 - touch);
        return static_cast<unsigned char>(calibrated + adjustment + 0.5);
    }
};
