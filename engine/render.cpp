#include "render.hpp"

#include "engine.hpp"
#include "sound.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <iostream>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

#include <sndfile.h>
#include <sys/resource.h>

#include <json-c/json.h>

namespace fs = std::filesystem;
using Json = std::unique_ptr<json_object, decltype(&json_object_put)>;
constexpr auto close_json = &json_object_put;

namespace {

using sound::member;
using sound::int_member;

constexpr unsigned Rate = 48000;
constexpr unsigned Block = 1024;
constexpr double TailSeconds = 3.0;
constexpr std::uint64_t MaxRenderFrames = 2ull * 60 * 60 * Rate;

} // namespace

int render_recording(const fs::path& state, const fs::path& recording,
                     const fs::path& output) {
    try {
        setpriority(PRIO_PROCESS, 0, 10);
        const auto snapshot_path = state / "shared/engine.json";
        Json config(json_object_from_file(snapshot_path.c_str()), close_json);
        if (!config) {
            std::cerr << "PianoBox render: the audio settings could not be read.\n";
            return 1;
        }
        const auto samples_root = state / "libraries";
        int rate = static_cast<int>(Rate);
        RecordingBuffer buffer;
        RecordingMeta meta;
        std::string error;
        if (!read_recording(recording, static_cast<unsigned>(rate), buffer, error, &meta)) {
            std::cerr << "PianoBox render: " << error << '\n';
            return 1;
        }
        if (buffer.frames > MaxRenderFrames) {
            std::cerr << "PianoBox render: the recording is too long.\n";
            return 1;
        }
        const int kind = meta.selection_kind == "instrument" ? SelectionInstrument
                        : meta.selection_kind == "preset" ? SelectionPreset : SelectionNone;
        if (kind == SelectionNone || !meta.selection_id) {
            std::cerr << "PianoBox render: the recording has no saved sound.\n";
            return 1;
        }

        sound::LoadSpec spec;
        if (!sound::build_spec(config.get(), kind, meta.selection_id, spec, error)) {
            std::cerr << "PianoBox render: " << error << '\n';
            return 1;
        }
        const auto polyphony = static_cast<unsigned>(std::clamp(
            int_member(member(config.get(), "performance"), "polyphony", 64), 1, 512));
        // Offline exports use a fixed reference mix: the take's instrument or
        // preset pre-gain is included, while master, live-instrument, and the
        // other mixer volumes do not affect the file. The download must not
        // change when the monitoring volumes change.
        auto performance = sound::load_performance(spec, samples_root, Rate, Block, polyphony);
        VelocityResponse response;
        sound::read_velocity_response(member(config.get(), "velocity"), response);
        std::array<PedalFunction, 3> pedal_functions{
            PedalFunction::Sustain, PedalFunction::Sostenuto, PedalFunction::UnaCorda};
        sound::read_pedal_functions(config.get(), pedal_functions);

        const auto total_frames = std::min(std::uint64_t{MaxRecordingSeconds} * rate,
                                           buffer.frames + static_cast<std::uint64_t>(TailSeconds * rate));
        SF_INFO info{};
        info.samplerate = rate;
        info.channels = 2;
        info.format = SF_FORMAT_WAV | SF_FORMAT_PCM_24;
        SNDFILE* file = sf_open(output.c_str(), SFM_WRITE, &info);
        if (!file) {
            std::cerr << "PianoBox render: " << sf_strerror(nullptr) << '\n';
            return 1;
        }
        auto close_file = [&] { sf_close(file); };

        Limiter limiter(Rate);
        SoundNotes notes;
        std::array<float, Block> left{}, right{}, scratch_left{}, scratch_right{};
        std::array<float, Block> limited_left{}, limited_right{};
        std::array<float, Block * 2> interleaved{};
        std::array<std::array<std::uint8_t, 3>, 16> pedal_values{};
        std::array<std::array<std::uint8_t, 3>, 16> sent_values{};
        std::size_t next = 0;
        std::uint64_t frame = 0;
        std::uint64_t last_report = 0;
        bool ok = true;

        auto send_to_slots = [&](auto&& action) {
            for (auto& slot : performance->slots) {
                if (slot.patch)
                    action(slot);
            }
        };

        auto update_pedals = [&](unsigned channel, unsigned time) {
            for (unsigned function = 0; function < 3; ++function) {
                unsigned value = 0;
                for (unsigned input = 0; input < 3; ++input) {
                    if (static_cast<unsigned>(pedal_functions[input]) == function)
                        value = std::max<unsigned>(value, pedal_values[channel][input]);
                }
                if (value == sent_values[channel][function])
                    continue;
                sent_values[channel][function] = static_cast<std::uint8_t>(value);
                const auto cc = pedal_function_cc(static_cast<PedalFunction>(function));
                send_to_slots([&](auto& slot) {
                    sfizz_send_cc(slot.patch->sampler(), time, cc, value);
                });
            }
        };

        while (frame < total_frames) {
            const auto frames = static_cast<unsigned>(
                std::min<std::uint64_t>(Block, total_frames - frame));
            while (next < buffer.events.size() && buffer.events[next].frame < frame + frames) {
                const auto& event = buffer.events[next++];
                const auto time = static_cast<unsigned>(event.frame - frame);
                const auto type = event.status & 0xf0;
                const auto channel = event.status & 0x0f;
                const int first = event.data1;
                const int second = event.data2;
                switch (type) {
                case 0x80:
                case 0x90:
                    if (type == 0x90 && second) {
                        const auto key = event.routing_key();
                        const auto velocity = response.note_on(key, second);
                        notes.note_on(performance.get(), channel, key, first, velocity, time);
                    } else {
                        notes.note_off(performance.get(), channel, event.routing_key(), second, time);
                    }
                    break;
                case 0xb0:
                    if (const int pedal = pedal_input_index(first); pedal >= 0) {
                        pedal_values[channel][pedal] = static_cast<std::uint8_t>(second);
                        update_pedals(channel, time);
                    } else if (first == 120 || first == 123) {
                        if (midi_source_occupied(notes, pedal_values, channel)) {
                            notes.release_channel(performance.get(), channel, time);
                        } else {
                            notes.clear_channel(channel);
                            send_to_slots([&](auto& slot) {
                                sfizz_send_cc(slot.patch->sampler(), time, first, second);
                            });
                        }
                    } else {
                        send_to_slots([&](auto& slot) {
                            sfizz_send_cc(slot.patch->sampler(), time, first, second);
                        });
                    }
                    if (first == 121) {
                        pedal_values[channel].fill(0);
                        sent_values[channel].fill(0);
                        update_pedals(channel, time);
                    }
                    break;
                case 0xa0:
                    notes.poly_aftertouch(performance.get(), channel, event.routing_key(), second, time);
                    break;
                case 0xd0:
                    send_to_slots([&](auto& slot) {
                        sfizz_send_channel_aftertouch(slot.patch->sampler(), time, first);
                    });
                    break;
                case 0xe0:
                    send_to_slots([&](auto& slot) {
                        sfizz_send_pitch_wheel(slot.patch->sampler(), time,
                                               first + 128 * second - 8192);
                    });
                    break;
                }
            }

            std::fill_n(left.begin(), frames, 0);
            std::fill_n(right.begin(), frames, 0);
            for (auto& slot : performance->slots) {
                if (!slot.patch)
                    continue;
                float* channels[]{scratch_left.data(), scratch_right.data()};
                sfizz_render_block(slot.patch->sampler(), channels, 2, frames);
                for (unsigned index = 0; index < frames; ++index) {
                    left[index] += scratch_left[index] * slot.gain;
                    right[index] += scratch_right[index] * slot.gain;
                }
            }
            limiter.process(left.data(), right.data(), limited_left.data(),
                            limited_right.data(), frames, -1.0f, 0.01f, true);
            for (unsigned index = 0; index < frames; ++index) {
                interleaved[index * 2] = limited_left[index];
                interleaved[index * 2 + 1] = limited_right[index];
            }
            if (sf_writef_float(file, interleaved.data(), frames) != frames) {
                ok = false;
                break;
            }
            frame += frames;
            if (frame - last_report >= Rate / 2) {
                last_report = frame;
                const auto progress = static_cast<double>(frame) /
                    static_cast<double>(total_frames);
                std::cout << "{\"progress\":" << progress << "}\n" << std::flush;
            }
        }
        close_file();
        if (!ok) {
            std::cerr << "PianoBox render: the WAV file could not be written.\n";
            return 1;
        }
        std::cout << "{\"ok\":true,\"frames\":" << total_frames
                  << ",\"duration\":" << static_cast<double>(total_frames) / rate
                  << "}\n" << std::flush;
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "PianoBox render: " << error.what() << '\n';
        return 1;
    }
}
