#pragma once

#include <filesystem>

// Render a saved recording through the currently active instrument or preset.
// Uses <state>/shared/engine.json for the sound and writes a 48 kHz stereo
// 24-bit WAV. Returns a process exit code.
int render_recording(const std::filesystem::path& state,
                     const std::filesystem::path& recording,
                     const std::filesystem::path& output);
