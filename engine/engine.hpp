#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <bitset>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <memory>
#include <stdexcept>
#include <utility>
#include <vector>

#include <jack/jack.h>
#include <jack/midiport.h>
#include <sfizz.h>

extern "C" {
#include "cues.h"
#include "metronome.h"
}
#include "limiter.hpp"
#include "ble_midi.hpp"
#include "recordings.hpp"
#include "track.hpp"
#include "velocity.hpp"

enum SelectionKind : int {
    SelectionNone = 0,
    SelectionInstrument = 1,
    SelectionPreset = 2,
};

class Patch {
public:
    Patch(const std::filesystem::path& file, unsigned rate, unsigned block, unsigned voices) {
        sampler_.reset(sfizz_create_synth());
        if (!sampler_)
            throw std::runtime_error("Cannot initialize sfizz.");
        sfizz_set_sample_rate(sampler_.get(), rate);
        sfizz_set_samples_per_block(sampler_.get(), block);
        sfizz_set_preload_size(sampler_.get(), 65536);
        sfizz_set_num_voices(sampler_.get(), std::clamp(voices, 1u, 512u));
        if (!sfizz_load_file(sampler_.get(), file.c_str()) || !sfizz_get_num_regions(sampler_.get()))
            throw std::runtime_error("sfizz could not load the selected instrument.");
    }

    sfizz_synth_t* sampler() const { return sampler_.get(); }

private:
    std::unique_ptr<sfizz_synth_t, decltype(&sfizz_free)> sampler_{nullptr, sfizz_free};
};

struct PerformanceSlot {
    std::unique_ptr<Patch> patch;
    float gain{1.0f};
    int octave_shift{};
};

struct SoundSelection {
    int kind{SelectionNone};
    int id{};
};

class Performance {
public:
    static constexpr unsigned Upper1 = 0;
    static constexpr unsigned Upper2 = 1;
    static constexpr unsigned Lower = 2;
    static constexpr unsigned SlotCount = 3;

    Performance(int selection_kind, int selection_id) : kind(selection_kind), id(selection_id) {}

    bool accepts(unsigned slot, int key) const {
        if (!slots[slot].patch)
            return false;
        const bool has_lower = slots[Lower].patch != nullptr;
        if (has_lower && key < split)
            return slot == Lower;
        return slot != Lower;
    }

    std::array<PerformanceSlot, SlotCount> slots;
    int split{0};
    bool cue_on_switch{true};
    const int kind;
    const int id;
    Performance* next_retired{};
};

inline int transposed_key(int key, int semitones) {
    const int played = key + semitones;
    return played >= 0 && played < 128 ? played : -1;
}

// sfizz receives no MIDI channel or input source. Remember each source's
// actual note per slot and release it only when that slot has no other owner.
class SoundNotes {
public:
    bool any(unsigned channel) const { return active_[channel].any(); }
    bool held(unsigned channel, unsigned key) const { return active_[channel].test(key); }

    void note_on(Performance* sound, unsigned channel, unsigned key, unsigned pitch,
                 unsigned velocity, unsigned time, const SoundNotes* other = nullptr) {
        if (!sound)
            return;
        bool routed = false;
        for (unsigned index = 0; index < sound->slots.size(); ++index) {
            auto& slot = sound->slots[index];
            const int played = sound->accepts(index, key)
                ? transposed_key(pitch, 12 * slot.octave_shift) : -1;
            auto& current = notes_[channel][key][index];
            if (current && current != played + 1)
                release(*sound, index, current, 0, time, other);
            if (played < 0)
                continue;
            if (!current) {
                current = static_cast<std::uint8_t>(played + 1);
                ++owners_[index][played];
            }
            sfizz_send_note_on(slot.patch->sampler(), time, played, velocity);
            routed = true;
        }
        active_[channel].set(key, routed);
    }

    void note_off(Performance* sound, unsigned channel, unsigned key, unsigned velocity,
                  unsigned time, const SoundNotes* other = nullptr) {
        if (!held(channel, key))
            return;
        active_[channel].reset(key);
        auto& pitches = notes_[channel][key];
        for (unsigned index = 0; index < pitches.size(); ++index)
            if (pitches[index])
                release(*sound, index, pitches[index], velocity, time, other);
    }

    void release_channel(Performance* sound, unsigned channel, unsigned time,
                         const SoundNotes* other = nullptr) {
        if (any(channel))
            for (unsigned key = 0; key < 128; ++key)
                note_off(sound, channel, key, 0, time, other);
    }

    void clear_channel(unsigned channel) {
        if (!any(channel))
            return;
        active_[channel].reset();
        for (auto& pitches : notes_[channel])
            for (unsigned index = 0; index < pitches.size(); ++index)
                if (pitches[index])
                    --owners_[index][std::exchange(pitches[index], 0) - 1];
    }

    void poly_aftertouch(Performance* sound, unsigned channel, unsigned key,
                         unsigned value, unsigned time) const {
        if (!held(channel, key))
            return;
        const auto& pitches = notes_[channel][key];
        for (unsigned index = 0; index < pitches.size(); ++index)
            if (pitches[index])
                sfizz_send_poly_aftertouch(sound->slots[index].patch->sampler(),
                                          time, pitches[index] - 1, value);
    }

private:
    void release(Performance& sound, unsigned slot, std::uint8_t& pitch, unsigned velocity,
                 unsigned time, const SoundNotes* other) {
        const unsigned played = std::exchange(pitch, 0) - 1;
        if (--owners_[slot][played] == 0 && (!other || !other->owners_[slot][played]))
            sfizz_send_note_off(sound.slots[slot].patch->sampler(), time, played, velocity);
    }

    // Zero marks an unrouted note. Other values store the MIDI note plus one.
    std::array<std::array<std::array<std::uint8_t, Performance::SlotCount>, 128>, 16> notes_{};
    std::array<std::array<std::uint16_t, 128>, Performance::SlotCount> owners_{};
    std::array<std::bitset<128>, 16> active_{};
};

// sfizz exposes no region key ranges, so probe-render the preview pitches
// through the loaded sound and pick an octave where they actually sound.
inline int preview_octave_shift(Performance* performance, unsigned rate, unsigned block) {
    if (!performance || !block || !rate)
        return 0;
    static constexpr std::array<int, 4> pitches{60, 64, 67, 72};
    static constexpr std::array<int, 4> candidates{0, -12, -24, 12};
    constexpr float threshold = 1e-4f;
    const unsigned probe_frames = std::max(block, rate / 4);
    std::vector<float> left(block), right(block);
    SoundNotes notes;
    auto render_peak = [&](unsigned frames, float& peak) {
        for (auto& slot : performance->slots) {
            if (!slot.patch)
                continue;
            float* channels[]{left.data(), right.data()};
            sfizz_render_block(slot.patch->sampler(), channels, 2, frames);
            for (unsigned frame = 0; frame < frames; ++frame) {
                peak = std::max(peak, std::abs(left[frame] * slot.gain));
                peak = std::max(peak, std::abs(right[frame] * slot.gain));
            }
        }
    };
    auto sounds = [&](int pitch) {
        if (pitch < 0 || pitch > 127)
            return false;
        notes.note_on(performance, 0, static_cast<unsigned>(pitch),
                      static_cast<unsigned>(pitch), 100, 0);
        float peak = 0;
        for (unsigned done = 0; done < probe_frames && peak <= threshold;) {
            const unsigned frames = std::min(block, probe_frames - done);
            render_peak(frames, peak);
            done += frames;
        }
        notes.note_off(performance, 0, static_cast<unsigned>(pitch), 0, 0);
        for (auto& slot : performance->slots) {
            if (!slot.patch)
                continue;
            sfizz_send_cc(slot.patch->sampler(), 0, 120, 0);
            sfizz_all_sound_off(slot.patch->sampler());
        }
        // Flush the queued note-off/all-sound-off events so they cannot
        // land on the first preview block after this synth is published.
        float discarded = 0;
        render_peak(block, discarded);
        return peak > threshold;
    };
    auto score = [&](int shift) {
        int sounding = 0;
        for (const int pitch : pitches)
            if (sounds(pitch + shift))
                ++sounding;
        return sounding;
    };
    int best_shift = 0;
    int best_score = score(0);
    if (best_score == static_cast<int>(pitches.size()))
        return 0;
    for (const int candidate : candidates) {
        if (!candidate)
            continue;
        const int sounding = score(candidate);
        if (sounding == static_cast<int>(pitches.size()))
            return candidate;
        if (sounding > best_score) {
            best_score = sounding;
            best_shift = candidate;
        }
    }
    return best_shift;
}

using MidiPedals = std::array<std::array<std::uint8_t, 3>, 16>;

inline bool midi_source_occupied(const SoundNotes& notes, const MidiPedals& pedals, int skip = -1) {
    for (unsigned channel = 0; channel < pedals.size(); ++channel) {
        if (static_cast<int>(channel) == skip)
            continue;
        if (notes.any(channel) ||
            std::any_of(pedals[channel].begin(), pedals[channel].end(),
                        [](auto value) { return value != 0; }))
            return true;
    }
    return false;
}

enum class ControlInputKind : int {
    None = 0,
    Key = 1,
    Pedal = 2,
};

struct ControlInput {
    ControlInputKind kind{ControlInputKind::None};
    int value{};
};

enum class PedalFunction : int {
    UnaCorda = 0,
    Sostenuto = 1,
    Sustain = 2,
    None = 3,
};

constexpr unsigned MaxControlInputs = 128;
constexpr unsigned MaxControlActions = 128;

struct ControlAction {
    std::uint32_t code{};
    std::uint32_t preset{};
    cue_sound cue{CUE_SOUND_COUNT};
    unsigned input_count{};
    std::array<ControlInput, MaxControlInputs> inputs{};
};

struct AudioSettings {
    VelocityResponse velocity;
    float master_gain{0.25f};
    float live_instrument_gain{1.0f};
    float recording_playback_gain{1.0f};
    float bluetooth_audio_gain{1.0f};
    int transpose{};
    int octave_shift{};
    float ceiling{-1.0f};
    float release{0.01f};
    bool truepeak{true};
    unsigned hotkey_count{};
    std::array<ControlInput, MaxControlInputs> hotkeys{};
    unsigned action_count{};
    std::array<ControlAction, MaxControlActions> actions{};
    std::array<PedalFunction, 3> pedal_functions{
        PedalFunction::Sustain, PedalFunction::Sostenuto, PedalFunction::UnaCorda};
    unsigned metronome_bpm{120};
    unsigned metronome_beats{4};
    unsigned metronome_sound{1};
    float metronome_gain{1.0f};
    float track_gain{1.0f};
    int track_loop{};  // 0 off, 1 current track, 2 whole list
    bool track_shuffle{false};
    bool recording_loop{};  // repeat the current recording when it ends
    bool cues_enabled{true};
    bool velocity_enabled{false};
};

inline int pedal_input_index(unsigned cc) {
    if (cc == 64)
        return 0;
    if (cc == 66)
        return 1;
    if (cc == 67)
        return 2;
    return -1;
}

inline unsigned pedal_function_cc(PedalFunction function) {
    switch (function) {
    case PedalFunction::UnaCorda:
        return 67;
    case PedalFunction::Sostenuto:
        return 66;
    case PedalFunction::Sustain:
    case PedalFunction::None:
        return 64;
    }
    return 64;
}

class Engine {
public:
    Engine(jack_client_t* client, const std::filesystem::path& assets, std::atomic<bool>& down)
        : rate(jack_get_sample_rate(client)), block(jack_get_buffer_size(client)),
          jack_down(down), limiter_(rate), client_(client), tracks(rate),
          recorder(rate), recording_player(rate) {
        if (block == 0 || block > MaxFrames)
            throw std::runtime_error("PianoBox requires a JACK buffer of at most 2048 frames.");
        midi_ = jack_port_register(client, "midi_in", JACK_DEFAULT_MIDI_TYPE, JackPortIsInput, 0);
        app_midi_ = jack_port_register(client, "ble_midi_in", JACK_DEFAULT_MIDI_TYPE, JackPortIsInput, 0);
        midi_out_ = jack_port_register(client, "ble_midi_out", JACK_DEFAULT_MIDI_TYPE, JackPortIsOutput, 0);
        outputs_[0] = jack_port_register(client, "out_L", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
        outputs_[1] = jack_port_register(client, "out_R", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
        aux_[0] = jack_port_register(client, "aux_L", JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0);
        aux_[1] = jack_port_register(client, "aux_R", JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0);
        if (!midi_ || !app_midi_ || !midi_out_ || !outputs_[0] || !outputs_[1] || !aux_[0] || !aux_[1])
            throw std::runtime_error("Cannot register PianoBox JACK ports.");
        static constexpr std::array<const char*, CUE_SOUND_COUNT> cue_files{
            "cue_info.wav", "cue_success.wav", "cue_error.wav"};
        for (unsigned i = 0; i < CUE_SOUND_COUNT; ++i) {
            const auto path = assets / cue_files[i];
            cue_load(&cues_.samples[i], path.c_str(), rate);
        }
        metronome_load(&metronome_, assets.c_str(), rate);
        for (unsigned key = 0; key < 128; ++key)
            settings_->velocity.white[key] = settings_->velocity.black[key] = key;
        for (auto& channel : recorded_pitch_)
            channel.fill(-1);
        jack_set_process_callback(client, [](jack_nframes_t frames, void* engine) {
            return static_cast<Engine*>(engine)->process(frames);
        }, this);
        jack_set_xrun_callback(client, [](void* engine) {
            static_cast<Engine*>(engine)->xruns.fetch_add(1, std::memory_order_relaxed);
            return 0;
        }, this);
        if (jack_activate(client))
            throw std::runtime_error("Cannot activate the PianoBox JACK client.");
    }

    ~Engine() {
        if (!jack_down.load())
            jack_deactivate(client_);
        delete performance_;
        delete fading_;
        delete ready.exchange(nullptr);
        delete retired.exchange(nullptr);
        delete playback_;
        delete playback_fading_;
        delete recording_ready.exchange(nullptr);
        for (auto* retired = take_recording_retired(); retired;) {
            auto* next = retired->next_retired;
            delete retired;
            retired = next;
        }
        delete recording_player.retired.exchange(nullptr);
        for (auto& sample : cues_.samples)
            std::free(sample.frames);
        metronome_free(&metronome_);
    }

    Engine(const Engine&) = delete;
    Engine& operator=(const Engine&) = delete;

    // Control thread only: write the inactive slot, then publish it.
    bool set_settings(const AudioSettings& settings) {
        if (settings_pending_.load(std::memory_order_acquire))
            return false;
        settings_slots_[settings_next_index_] = settings;
        settings_pending_.store(true, std::memory_order_release);
        settings_next_index_ ^= 1;
        return true;
    }

    // Note-ons are kept for the Hub's interactive velocity and split listeners.
    struct NoteEvent {
        unsigned key;
        unsigned velocity;
    };

    std::uint64_t note_count() const {
        return notes_written_.load(std::memory_order_acquire);
    }

    std::vector<NoteEvent> notes_since(std::uint64_t& cursor) const {
        const auto head = notes_written_.load(std::memory_order_acquire);
        if (cursor > head)
            cursor = head;
        if (head - cursor > NoteCapacity)
            cursor = head - NoteCapacity;
        std::vector<NoteEvent> events;
        events.reserve(static_cast<size_t>(head - cursor));
        for (; cursor < head; ++cursor) {
            const auto packed = notes_[cursor % NoteCapacity].load(std::memory_order_relaxed);
            events.push_back({(packed >> 8) & 0x7f, packed & 0x7f});
        }
        return events;
    }

    // The Hub's live keyboard shows physical keys while they are held.
    std::vector<NoteEvent> active_notes() const {
        std::vector<NoteEvent> notes;
        for (unsigned key = 0; key < key_velocity_.size(); ++key) {
            const auto velocity = key_velocity_[key].load(std::memory_order_acquire);
            if (velocity)
                notes.push_back({key, velocity});
        }
        return notes;
    }

    unsigned held_count() const {
        unsigned count = 0;
        for (const auto& velocity : key_velocity_)
            if (velocity.load(std::memory_order_acquire))
                ++count;
        return count;
    }

    // Pedal CCs are kept so the Hub can learn a pedal shortcut by pressing it.
    struct PedalEvent {
        unsigned cc;
        unsigned value;
    };

    std::uint64_t pedal_count() const {
        return pedals_written_.load(std::memory_order_acquire);
    }

    std::vector<PedalEvent> pedals_since(std::uint64_t& cursor) const {
        const auto head = pedals_written_.load(std::memory_order_acquire);
        if (cursor > head)
            cursor = head;
        if (head - cursor > PedalCapacity)
            cursor = head - PedalCapacity;
        std::vector<PedalEvent> events;
        events.reserve(static_cast<size_t>(head - cursor));
        for (; cursor < head; ++cursor) {
            const auto packed = pedals_[cursor % PedalCapacity].load(std::memory_order_relaxed);
            events.push_back({(packed >> 8) & 0x7f, packed & 0x7f});
        }
        return events;
    }

    struct ControlEvent {
        unsigned code;
        unsigned preset;
        double time;
    };

    static constexpr unsigned ControlCapacity = 128;

    std::uint64_t control_count() const {
        return controls_written_.load(std::memory_order_acquire);
    }

    std::vector<ControlEvent> controls_since(std::uint64_t& cursor) const {
        const auto head = controls_written_.load(std::memory_order_acquire);
        if (cursor > head)
            cursor = head;
        if (head - cursor > ControlCapacity)
            cursor = head - ControlCapacity;
        std::vector<ControlEvent> events;
        events.reserve(static_cast<size_t>(head - cursor));
        for (; cursor < head; ++cursor) {
            const auto packed = control_events_[cursor % ControlCapacity].load(std::memory_order_relaxed);
            const auto frame = control_frames_[cursor % ControlCapacity].load(std::memory_order_relaxed);
            events.push_back({static_cast<unsigned>(packed >> 32),
                              static_cast<unsigned>(packed & 0xffffffffu),
                              static_cast<double>(frame) / rate});
        }
        return events;
    }

    const char* midi_port() const { return jack_port_name(midi_); }
    const char* output_port(unsigned channel) const { return jack_port_name(outputs_[channel]); }
    const char* aux_port(unsigned channel) const { return jack_port_name(aux_[channel]); }
    bool bluetooth_connected() const { return aux_[0] && jack_port_connected(aux_[0]); }
    // Both outputs routed to the playback device. The engine supervisor
    // opens the hardware mute on this signal instead of a fixed delay, so
    // a fast first load cannot spend its switch cue in the muted window.
    bool outputs_connected() const {
        return outputs_[0] && outputs_[1] && jack_port_connected(outputs_[0]) &&
               jack_port_connected(outputs_[1]);
    }
    // Control thread only; the audio callback reads the cached results.
    void refresh_port_connections() {
        cached_sending_.store(midi_out_ && jack_port_connected(midi_out_) != 0,
                              std::memory_order_relaxed);
        cached_receiving_.store(app_midi_ && jack_port_connected(app_midi_) != 0,
                                std::memory_order_relaxed);
    }
    std::uint64_t frames_processed() const {
        return published_frames_.load(std::memory_order_acquire);
    }
    // One-based count of metronome clicks emitted since the click was started.
    unsigned metronome_beat() const {
        return published_metronome_beat_.load(std::memory_order_acquire);
    }
    // Fraction of the current beat already elapsed, in [0, 1).
    double metronome_phase() const {
        return published_metronome_phase_.load(std::memory_order_acquire);
    }
    // Tempo and bar length the metronome is actually running at. Clients use
    // these instead of the saved settings so the beat clock follows the audio.
    unsigned metronome_bpm() const {
        return published_metronome_bpm_.load(std::memory_order_acquire);
    }
    unsigned metronome_beats() const {
        return published_metronome_beats_.load(std::memory_order_acquire);
    }

    const unsigned rate, block;
    std::atomic<Performance*> ready{nullptr}, retired{nullptr};
    std::atomic<Performance*> recording_ready{nullptr}, recording_retired{nullptr};
    std::atomic<SoundSelection> active_selection{SoundSelection{}};
    std::atomic<unsigned> xruns{0};
    std::atomic<bool> busy{false}, reset_midi{false}, metronome_enabled{false};
    // A one-shot cue requested by the control socket. -1 means none.
    std::atomic<int> pending_cue{-1};
    std::atomic<bool> reset_keyboard{false};
    std::atomic<bool> recording_release{false};
    const std::atomic<bool>& jack_down;

    Performance* take_recording_retired() {
        return recording_retired.exchange(nullptr, std::memory_order_acq_rel);
    }

private:
    static constexpr unsigned MaxFrames = 2048;
    static constexpr unsigned FadeFrames = 240;
    static constexpr unsigned CueSettleMs = 150;
    static constexpr unsigned NoteCapacity = 512;
    static constexpr unsigned PedalCapacity = 128;
    using MidiNotes = std::array<std::bitset<128>, 16>;
    static bool velocity_settings_changed(const AudioSettings& before,
                                          const AudioSettings& after) {
        return before.velocity_enabled != after.velocity_enabled ||
               before.velocity.bass_treble != after.velocity.bass_treble ||
               before.velocity.white != after.velocity.white ||
               before.velocity.black != after.velocity.black;
    }

    // Only master and live play volumes cue on change; the other source
    // volumes stay silent so level adjustments do not interrupt playback.
    static bool performance_settings_changed(const AudioSettings& before,
                                             const AudioSettings& after) {
        return before.master_gain != after.master_gain ||
               before.live_instrument_gain != after.live_instrument_gain ||
               before.transpose != after.transpose ||
               before.octave_shift != after.octave_shift ||
               before.metronome_bpm != after.metronome_bpm ||
               before.metronome_beats != after.metronome_beats ||
               before.metronome_sound != after.metronome_sound ||
               before.track_loop != after.track_loop ||
               before.track_shuffle != after.track_shuffle ||
               before.recording_loop != after.recording_loop;
    }

    void schedule_settings_cue(int sound) {
        // A cue would interrupt the click, so settings stay silent while the
        // metronome runs.
        if (metronome_.running)
            return;
        if (settings_cue_frames_ == 0 || sound == CUE_SUCCESS)
            settings_cue_sound_ = sound;
        // Slider changes arrive as a burst of snapshots. Wait for the values
        // to settle so one change produces one cue.
        settings_cue_frames_ = rate * CueSettleMs / 1000;
    }

    void play_cue(enum cue_kind kind, enum cue_sound sound, size_t delay = 0) {
        if (metronome_.running)
            return;
        if (settings_->cues_enabled && settings_->master_gain > 0)
            cue_play(&cues_, kind, sound, delay);
    }

    void record_note(unsigned key, unsigned velocity) {
        const auto index = notes_written_.load(std::memory_order_relaxed);
        notes_[index % NoteCapacity].store(((key & 0x7f) << 8) | (velocity & 0x7f),
                                           std::memory_order_relaxed);
        notes_written_.store(index + 1, std::memory_order_release);
    }

    void record_pedal(unsigned cc, unsigned value) {
        const auto index = pedals_written_.load(std::memory_order_relaxed);
        pedals_[index % PedalCapacity].store(((cc & 0x7f) << 8) | (value & 0x7f),
                                             std::memory_order_relaxed);
        pedals_written_.store(index + 1, std::memory_order_release);
    }

    void clear_released_key(unsigned key) {
        for (const auto& channel : keys_)
            if (channel.test(key))
                return;
        key_velocity_[key].store(0, std::memory_order_release);
    }

    void clear_released_keys() {
        for (unsigned key = 0; key < key_velocity_.size(); ++key)
            clear_released_key(key);
    }

    void clear_key_velocities() {
        for (auto& velocity : key_velocity_)
            velocity.store(0, std::memory_order_release);
    }

    void record_control(std::uint32_t code, std::uint32_t preset, unsigned time) {
        const auto index = controls_written_.load(std::memory_order_relaxed);
        control_events_[index % ControlCapacity].store(
            (static_cast<std::uint64_t>(code) << 32) | preset, std::memory_order_relaxed);
        control_frames_[index % ControlCapacity].store(frames_processed_ + time,
                                                       std::memory_order_relaxed);
        controls_written_.store(index + 1, std::memory_order_release);
    }

    bool input_down(const ControlInput& input) const {
        if (input.kind == ControlInputKind::Key) {
            if (input.value < 0 || input.value >= 128)
                return false;
            for (const auto& keys : keys_)
                if (keys.test(static_cast<size_t>(input.value)))
                    return true;
            return false;
        }
        if (input.kind == ControlInputKind::Pedal) {
            const auto index = pedal_input_index(static_cast<unsigned>(input.value));
            if (index < 0)
                return false;
            for (const auto& values : pedal_values_)
                if (values[index] >= 64)
                    return true;
        }
        return false;
    }

    bool hotkey_held() const {
        for (unsigned index = 0; index < settings_->hotkey_count; ++index) {
            if (input_down(settings_->hotkeys[index]))
                return true;
        }
        return false;
    }

    bool reserved_key(unsigned key) const {
        if (!hotkey_held())
            return false;
        const auto note = static_cast<int>(key);
        for (unsigned index = 0; index < settings_->action_count; ++index) {
            const auto& action = settings_->actions[index];
            for (unsigned input = 0; input < action.input_count; ++input) {
                if (action.inputs[input].kind == ControlInputKind::Key &&
                    action.inputs[input].value == note)
                    return true;
            }
        }
        return false;
    }

    unsigned live_pedal_function_value(PedalFunction function) const {
        unsigned value = 0;
        for (int input = 0; input < 3; ++input) {
            if (settings_->pedal_functions[input] == function) {
                if (!keyboard_muted_)
                    for (unsigned channel = 0; channel < 16; ++channel)
                        value = std::max<unsigned>(value, pedal_values_[channel][input]);
            }
            if (pedal_input_index(pedal_function_cc(function)) == input) {
                for (unsigned channel = 0; channel < 16; ++channel)
                    value = std::max<unsigned>(value, app_pedals_[channel][input]);
            }
        }
        return value;
    }

    unsigned playback_pedal_function_value(PedalFunction function) const {
        unsigned value = 0;
        for (int input = 0; input < 3; ++input) {
            if (settings_->pedal_functions[input] != function)
                continue;
            for (unsigned channel = 0; channel < 16; ++channel)
                value = std::max<unsigned>(value, playback_pedals_[channel][input]);
        }
        return value;
    }

    void send_control(Performance* performance, unsigned control, unsigned value, unsigned time) {
        if (performance)
            for (auto& slot : performance->slots)
                if (slot.patch)
                    sfizz_send_cc(slot.patch->sampler(), time, control, value);
    }

    void update_pedal_functions(Performance* performance, std::array<std::uint8_t, 3>& sent,
                                unsigned time, bool playback) {
        if (!performance)
            return;
        for (int index = 0; index < 3; ++index) {
            const auto function = static_cast<PedalFunction>(index);
            const unsigned value = playback ? playback_pedal_function_value(function)
                                            : live_pedal_function_value(function);
            if (value == sent[index])
                continue;
            sent[index] = static_cast<std::uint8_t>(value);
            send_control(performance, pedal_function_cc(function), value, time);
        }
    }

    void trigger_action(const ControlAction& action, unsigned time) {
        record_control(action.code, action.preset, time);
        // Parameter cues come from the saved setting or the engine command so
        // they fire once, after the change has actually taken effect.
        if (action.cue != CUE_SOUND_COUNT)
            play_cue(ACTION_CUE, action.cue, time);
    }

    void trigger_key_actions(unsigned key, unsigned time) {
        if (!hotkey_held())
            return;
        const auto note = static_cast<int>(key);
        for (unsigned index = 0; index < settings_->action_count; ++index) {
            const auto& action = settings_->actions[index];
            for (unsigned input = 0; input < action.input_count; ++input) {
                const auto& item = action.inputs[input];
                if (item.kind == ControlInputKind::Key && item.value == note) {
                    trigger_action(action, time);
                    break;
                }
            }
        }
    }

    void trigger_pedal_actions(unsigned cc, unsigned time) {
        const auto pedal = static_cast<int>(cc);
        for (unsigned index = 0; index < settings_->action_count; ++index) {
            const auto& action = settings_->actions[index];
            for (unsigned input = 0; input < action.input_count; ++input) {
                const auto& item = action.inputs[input];
                if (item.kind == ControlInputKind::Pedal && item.value == pedal) {
                    trigger_action(action, time);
                    break;
                }
            }
        }
    }

    bool held() const {
        for (const auto& values : app_pedals_)
            for (const auto value : values)
                if (value >= 64)
                    return true;
        for (unsigned channel = 0; channel < 16; ++channel)
            if (app_sounding_.any(channel))
                return true;
        if (keyboard_muted_)
            return false;
        for (unsigned channel = 0; channel < 16; ++channel)
            if (sounding_.any(channel))
                return true;
        for (const auto& values : pedal_values_) {
            for (const auto value : values) {
                if (value >= 64)
                    return true;
            }
        }
        for (size_t channel = 0; channel < keys_.size(); ++channel) {
            for (unsigned key = 0; key < 128; ++key) {
                if (keys_[channel].test(key) &&
                    (sounding_.held(channel, key) || !reserved_key(key)))
                    return true;
            }
        }
        return false;
    }

    static float step_toward(float value, float target, float increment) {
        return value + std::clamp(target - value, -increment, increment);
    }

    const SoundNotes* other_live_notes(const SoundNotes& notes) const {
        if (&notes == &sounding_)
            return &app_sounding_;
        if (&notes == &app_sounding_)
            return &sounding_;
        return nullptr;
    }

    void release_source(Performance* performance, SoundNotes& notes,
                        MidiPedals& pedals, std::array<std::uint8_t, 3>& sent, bool playback) {
        pedals = {};
        if (performance)
            update_pedal_functions(performance, sent, 0, playback);
        else
            sent.fill(0);
        const auto* other = other_live_notes(notes);
        for (unsigned channel = 0; channel < 16; ++channel)
            notes.release_channel(performance, channel, 0, other);
    }

    void channel_notes_off(Performance* performance, SoundNotes& notes, const MidiPedals& pedals,
                           unsigned channel, unsigned control, unsigned value, unsigned time) {
        // A channel-wide control on a shared sampler would stop the other
        // channels and sources too. Release only this channel when shared.
        const auto* other = other_live_notes(notes);
        const auto& other_pedals = &notes == &sounding_ ? app_pedals_ : pedal_values_;
        if (midi_source_occupied(notes, pedals, channel) ||
            (other && midi_source_occupied(*other, other_pedals))) {
            notes.release_channel(performance, channel, time, other);
        } else {
            notes.clear_channel(channel);
            send_control(performance, control, value, time);
        }
    }

    void reset_controllers(Performance* performance, MidiPedals& pedals,
                           std::array<std::uint8_t, 3>& sent, bool playback,
                           unsigned channel, unsigned value, unsigned time) {
        pedals[channel].fill(0);
        send_control(performance, 121, value, time);
        sent.fill(0);
        if (performance)
            update_pedal_functions(performance, sent, time, playback);
    }

    void play_midi(jack_midi_event_t event) {
        if (!event.size || event.buffer[0] < 0x80 || event.buffer[0] >= 0xf0)
            return;
        auto* performance = performance_;
        const auto type = event.buffer[0] & 0xf0;
        const auto channel = event.buffer[0] & 15;
        const int time = event.time;
        const auto frame = frames_processed_ + static_cast<std::uint64_t>(std::max(0, time));
        const int first = event.size > 1 ? event.buffer[1] & 127 : 0;
        const int second = event.size > 2 ? event.buffer[2] & 127 : 0;
        switch (type) {
        case 0x80:
        case 0x90:
            if (event.size < 3)
                return;
            if (type == 0x90 && second) {
                const bool suppressed = reserved_key(first);
                record_note(first, second);
                keys_[channel].set(first);
                key_velocity_[first].store(static_cast<unsigned>(second),
                                           std::memory_order_release);
                trigger_key_actions(first, static_cast<unsigned>(time));
                const int played = suppressed ? -1 :
                    transposed_key(first, settings_->transpose + 12 * settings_->octave_shift);
                auto& recorded = recorded_pitch_[channel][first];
                if (recorded >= 0 && recorded != played)
                    recorder.note_off(channel, recorded, 0, frame, first);
                recorded = static_cast<std::int16_t>(played);
                if (played >= 0) {
                    recorder.note_on(channel, played, second, frame, first);
                    if (!keyboard_muted_) {
                        sounding_.note_on(performance, channel, first, played,
                                          settings_->velocity.note_on(first, second),
                                          time, &app_sounding_);
                    }
                } else if (!keyboard_muted_) {
                    sounding_.note_off(performance, channel, first, 0, time, &app_sounding_);
                }
            } else {
                keys_[channel].reset(first);
                clear_released_key(first);
                const int played = std::exchange(recorded_pitch_[channel][first], -1);
                if (played >= 0)
                    recorder.note_off(channel, played, second, frame, first);
                sounding_.note_off(performance, channel, first, second, time, &app_sounding_);
            }
            break;
        case 0xb0:
            if (event.size < 3)
                return;
            recorder.control(channel, first, second, frame);
            if (const int pedal = pedal_input_index(first); pedal >= 0) {
                record_pedal(first, second);
                const bool was_down = pedal_values_[channel][pedal] >= 64;
                const bool is_down = second >= 64;
                pedal_values_[channel][pedal] = static_cast<std::uint8_t>(second);
                if (is_down && !was_down)
                    trigger_pedal_actions(first, static_cast<unsigned>(time));
                update_pedal_functions(performance, live_pedal_sent_, time, false);
            } else if (first == 120 || first == 123) {
                keys_[channel].reset();
                recorded_pitch_[channel].fill(-1);
                clear_released_keys();
                if (!keyboard_muted_)
                    channel_notes_off(performance, sounding_, pedal_values_,
                                      channel, first, second, time);
            } else if (first == 121) {
                if (keyboard_muted_)
                    pedal_values_[channel].fill(0);
                else
                    reset_controllers(performance, pedal_values_, live_pedal_sent_, false,
                                      channel, second, time);
            } else if (!keyboard_muted_) {
                send_control(performance, first, second, time);
            }
            break;
        case 0xa0:
            if (event.size >= 3) {
                const int played = recorded_pitch_[channel][first];
                if (played >= 0)
                    recorder.poly_aftertouch(channel, played, second, frame, first);
                if (!keyboard_muted_)
                    sounding_.poly_aftertouch(performance, channel, first, second, time);
            }
            break;
        case 0xd0:
            if (event.size >= 2)
                recorder.channel_aftertouch(channel, first, frame);
            if (performance && !keyboard_muted_ && event.size >= 2) {
                for (auto& slot : performance->slots) {
                    if (slot.patch)
                        sfizz_send_channel_aftertouch(slot.patch->sampler(), time, first);
                }
            }
            break;
        case 0xe0:
            if (event.size >= 3)
                recorder.pitch_bend(channel, first + 128 * second, frame);
            if (performance && !keyboard_muted_ && event.size >= 3) {
                for (auto& slot : performance->slots) {
                    if (slot.patch)
                        sfizz_send_pitch_wheel(slot.patch->sampler(), time, first + 128 * second - 8192);
                }
            }
            break;
        }
    }

    void perform_playback(const MidiEvent& event, unsigned time, bool from_app = false) {
        auto* performance = from_app ? performance_ : playback_;
        auto& notes = from_app ? app_sounding_ : playback_sounding_;
        auto& pedals = from_app ? app_pedals_ : playback_pedals_;
        const bool playback_target = !from_app;
        auto& sent = playback_target ? playback_pedal_sent_ : live_pedal_sent_;
        const auto type = event.status & 0xf0;
        const auto channel = event.status & 15;
        const int first = event.data1;
        const int second = event.data2;
        const auto key = event.routing_key();
        const auto* other = other_live_notes(notes);
        switch (type) {
        case 0x80:
        case 0x90:
            if (type == 0x90 && second) {
                notes.note_on(performance, channel, key, first,
                              from_app ? second : settings_->velocity.note_on(key, second),
                              time, other);
            } else {
                notes.note_off(performance, channel, key, second, time, other);
            }
            break;
        case 0xb0:
            if (const int pedal = pedal_input_index(first); pedal >= 0) {
                pedals[channel][pedal] = static_cast<std::uint8_t>(second);
                update_pedal_functions(performance, sent, time, playback_target);
            } else if (first == 120 || first == 123) {
                channel_notes_off(performance, notes, pedals, channel, first, second, time);
            } else if (first == 121) {
                reset_controllers(performance, pedals, sent, playback_target, channel, second, time);
                if (playback_target)
                    playback_controls_changed_ = false;
            } else {
                send_control(performance, first, second, time);
                if (playback_target)
                    playback_controls_changed_ = true;
            }
            break;
        case 0xa0:
            notes.poly_aftertouch(performance, channel, key, second, time);
            break;
        case 0xd0:
            if (performance) {
                for (auto& slot : performance->slots) {
                    if (slot.patch)
                        sfizz_send_channel_aftertouch(slot.patch->sampler(), time, first);
                }
            }
            break;
        case 0xe0:
            if (performance) {
                for (auto& slot : performance->slots) {
                    if (slot.patch)
                        sfizz_send_pitch_wheel(slot.patch->sampler(), time,
                                               first + 128 * second - 8192);
                }
            }
            break;
        }
    }

    void render_performance(Performance* performance, float* left, float* right, unsigned frames) {
        std::fill_n(left, frames, 0);
        std::fill_n(right, frames, 0);
        if (!performance)
            return;
        for (auto& slot : performance->slots) {
            // A zero-gain slot contributes only silence (gain is fixed at
            // load), and the buffers above are already cleared.
            if (!slot.patch || slot.gain == 0)
                continue;
            float* channels[]{scratch_left_.data(), scratch_right_.data()};
            sfizz_render_block(slot.patch->sampler(), channels, 2, frames);
            for (unsigned frame = 0; frame < frames; ++frame) {
                left[frame] += scratch_left_[frame] * slot.gain;
                right[frame] += scratch_right_[frame] * slot.gain;
            }
        }
    }

    void retire_recording(Performance* performance) {
        if (!performance)
            return;
        auto* head = recording_retired.load(std::memory_order_relaxed);
        do {
            performance->next_retired = head;
        } while (!recording_retired.compare_exchange_weak(
            head, performance, std::memory_order_release, std::memory_order_relaxed));
    }

    void adopt_recording(Performance* next) {
        if (!next)
            return;
        if (playback_fading_)
            retire_recording(std::exchange(playback_fading_, nullptr));
        if (playback_) {
            release_source(playback_, playback_sounding_, playback_pedals_, playback_pedal_sent_, true);
            playback_fading_ = playback_;
        }
        playback_ = next;
        recording_fade_remaining_ = FadeFrames;
        playback_pedal_sent_.fill(0);
        playback_controls_changed_ = false;
        resend_pedals_ = true;
    }

    void silence_recording() {
        playback_sounding_ = {};
        if (!playback_)
            return;
        playback_pedals_ = {};
        update_pedal_functions(playback_, playback_pedal_sent_, 0, true);
        for (auto& slot : playback_->slots) {
            if (!slot.patch)
                continue;
            auto* sampler = slot.patch->sampler();
            sfizz_send_cc(sampler, 0, 120, 0);
            sfizz_all_sound_off(sampler);
        }
    }

    void restore_recording() {
        silence_recording();
        if (!playback_)
            return;
        // A full sfizz controller reset walks every region. Only do it when
        // playback has used an ordinary CC beyond the pedals we track here.
        if (std::exchange(playback_controls_changed_, false)) {
            send_control(playback_, 121, 0, 0);
            playback_pedal_sent_.fill(0);
        }
        perform_playback({0, 0xe0, 0, 64}, 0);
        perform_playback({0, 0xd0, 0, 0}, 0);
        recording_player.restore([this](const MidiEvent& event) { perform_playback(event, 0); });
        recording_fade_remaining_ = FadeFrames;
    }

    void release_recording() {
        if (!playback_)
            return;
        release_source(playback_, playback_sounding_, playback_pedals_, playback_pedal_sent_, true);
        if (playback_fading_)
            retire_recording(std::exchange(playback_fading_, nullptr));
        playback_fading_ = playback_;
        playback_ = nullptr;
        recording_fade_remaining_ = FadeFrames;
    }

    void switch_if_ready() {
        if (fading_ || !ready.load(std::memory_order_relaxed))
            return;
        if (held())
            return;
        if (auto* next = ready.exchange(nullptr, std::memory_order_acq_rel)) {
            fading_ = performance_;
            performance_ = next;
            fade_remaining_ = FadeFrames;
            switch_committed_ = true;
            live_pedal_sent_.fill(0);
            resend_pedals_ = true;
            active_selection.store({next->kind, next->id}, std::memory_order_release);
            if (next->kind != SelectionNone && next->cue_on_switch)
                play_cue(SWITCH_READY_CUE, CUE_SUCCESS, FadeFrames);
        }
    }

    int process(unsigned frames) {
        auto* out_left = static_cast<float*>(jack_port_get_buffer(outputs_[0], frames));
        auto* out_right = static_cast<float*>(jack_port_get_buffer(outputs_[1], frames));
        auto* midi_output = jack_port_get_buffer(midi_out_, frames);
        jack_midi_clear_buffer(midi_output);
        if (frames > MaxFrames) {
            std::fill_n(out_left, frames, 0);
            std::fill_n(out_right, frames, 0);
            frames_processed_ += frames;
            published_frames_.store(frames_processed_, std::memory_order_release);
            return 0;
        }
        if (settings_pending_.load(std::memory_order_acquire)) {
            // The pending slot is the one settings_ does not point at: the
            // control thread only writes the inactive slot, and only after
            // settings_pending_ was cleared below, which is after settings_
            // has been swapped away from that slot.
            const unsigned next_index = settings_ == &settings_slots_[0] ? 1 : 0;
            const AudioSettings& previous = *settings_;
            AudioSettings& next = settings_slots_[next_index];
            const bool velocity_changed = velocity_settings_changed(previous, next);
            const bool performance_changed = performance_settings_changed(previous, next);
            settings_ = &next;
            settings_pending_.store(false, std::memory_order_release);
            resend_pedals_ = true;
            if (settings_initialized_) {
                if (velocity_changed)
                    schedule_settings_cue(CUE_SUCCESS);
                else if (performance_changed)
                    schedule_settings_cue(CUE_INFO);
            }
            settings_initialized_ = true;
        }
        metronome_configure(&metronome_, settings_->metronome_bpm,
                            settings_->metronome_beats, settings_->metronome_sound,
                            settings_->metronome_gain);
        metronome_set_running(&metronome_, metronome_enabled.load(std::memory_order_relaxed));
        const bool sending = cached_sending_.load(std::memory_order_relaxed);
        const bool receiving = cached_receiving_.load(std::memory_order_relaxed);
        if (!sending)
            outgoing_channels_.reset();
        if (app_connected_ && !receiving)
            release_source(performance_, app_sounding_, app_pedals_,
                           live_pedal_sent_, false);
        app_connected_ = receiving;
        // The bridge connects ble_midi_out only while an app is subscribed, so
        // always mute the USB piano locally then to avoid doubling its sound.
        const bool muted = sending;
        if (muted != keyboard_muted_) {
            keyboard_muted_ = muted;
            if (muted) {
                for (unsigned channel = 0; channel < 16; ++channel)
                    sounding_.release_channel(performance_, channel, 0, &app_sounding_);
            }
            resend_pedals_ = true;
        }
        const bool panic = reset_midi.exchange(false, std::memory_order_acquire);
        if (reset_keyboard.exchange(false, std::memory_order_acquire) || panic) {
            keys_ = {};
            clear_key_velocities();
            release_source(performance_, sounding_, pedal_values_,
                           live_pedal_sent_, false);
            for (unsigned channel = 0; channel < 16; ++channel) {
                for (unsigned key = 0; key < 128; ++key) {
                    const int played = std::exchange(recorded_pitch_[channel][key], -1);
                    if (played >= 0)
                        recorder.note_off(channel, played, 0, frames_processed_, key);
                }
                if (outgoing_channels_.test(channel)) {
                    for (unsigned control : {64, 66, 67, 120, 123}) {
                        const unsigned char message[]{static_cast<unsigned char>(0xb0 | channel),
                                                       static_cast<unsigned char>(control), 0};
                        jack_midi_event_write(midi_output, 0, message, sizeof(message));
                    }
                }
            }
            outgoing_channels_.reset();
        }
        if (panic) {
            playback_sounding_ = {};
            playback_pedals_ = {};
            app_sounding_ = {};
            app_pedals_ = {};
            live_pedal_sent_.fill(0);
            playback_pedal_sent_.fill(0);
            if (auto* next = recording_ready.exchange(nullptr, std::memory_order_acq_rel))
                retire_recording(next);
            release_recording();
            recording_player.request_stop();
            for (auto* performance : {performance_, fading_, playback_, playback_fading_}) {
                if (!performance)
                    continue;
                for (auto& slot : performance->slots) {
                    if (!slot.patch)
                        continue;
                    sfizz_all_sound_off(slot.patch->sampler());
                    for (int function = 0; function < 3; ++function) {
                        sfizz_send_cc(slot.patch->sampler(), 0,
                                      pedal_function_cc(static_cast<PedalFunction>(function)), 0);
                    }
                }
            }
        }
        // The metronome click must not be interrupted, so keep cues silent and
        // stop any cue already sounding while it runs.
        if (!settings_->cues_enabled || settings_->master_gain == 0 ||
            metronome_.running)
            cue_stop(&cues_);
        if (metronome_.running)
            settings_cue_frames_ = 0;
        if (const int sound = pending_cue.exchange(-1, std::memory_order_acquire);
            sound >= 0 && sound < CUE_SOUND_COUNT)
            play_cue(UI_CUE, static_cast<cue_sound>(sound), FadeFrames);
        if (settings_cue_frames_ > 0) {
            if (settings_cue_frames_ > frames) {
                settings_cue_frames_ -= frames;
            } else {
                settings_cue_frames_ = 0;
                play_cue(SETTINGS_CUE, static_cast<cue_sound>(settings_cue_sound_), FadeFrames);
            }
        }
        switch_if_ready();
        // Loop keeps the finished take's performance so the controller can
        // restart it in place; every other finish releases it.
        if (recording_release.exchange(false, std::memory_order_acq_rel) ||
            (recording_player.finished() && !settings_->recording_loop))
            release_recording();
        const auto playback_change = recording_player.begin_block();
        // The controller publishes the performance before starting its MIDI buffer.
        if (playback_change == RecordingPlayer::Change::Started)
            adopt_recording(recording_ready.exchange(nullptr, std::memory_order_acq_rel));
        else if (playback_change == RecordingPlayer::Change::Stopped)
            release_recording();
        else if (playback_change == RecordingPlayer::Change::Paused ||
                 playback_change == RecordingPlayer::Change::Finished)
            silence_recording();
        else if (playback_change == RecordingPlayer::Change::Repositioned)
            restore_recording();
        if (resend_pedals_) {
            update_pedal_functions(performance_, live_pedal_sent_, 0, false);
            update_pedal_functions(playback_, playback_pedal_sent_, 0, true);
            resend_pedals_ = false;
        }

        recorder.process_begin(frames_processed_);

        struct Input {
            void* buffer;
            unsigned index{};
            jack_midi_event_t event{};
            bool next() { return jack_midi_event_get(&event, buffer, index++) == 0; }
        };
        Input live{jack_port_get_buffer(midi_, frames)};
        Input app{jack_port_get_buffer(app_midi_, frames)};
        bool have_live = live.next();
        bool have_app = receiving && app.next();
        MidiEvent playback_event{};
        unsigned playback_offset = 0;
        bool have_playback = recording_player.peek(frames, playback_event, playback_offset);
        while (have_live || have_app || have_playback) {
            if (have_live && (!have_app || live.event.time <= app.event.time) &&
                (!have_playback || live.event.time <= playback_offset)) {
                const auto& event = live.event;
                if (sending && event.size && event.buffer[0] >= 0x80 && event.buffer[0] < 0xf0) {
                    outgoing_channels_.set(event.buffer[0] & 15);
                    jack_midi_event_write(midi_output, event.time, event.buffer, event.size);
                }
                play_midi(event);
                have_live = live.next();
            } else if (have_app && (!have_playback || app.event.time <= playback_offset)) {
                const auto& event = app.event;
                if (event.size == 1 && event.buffer[0] == 0xff) {
                    release_source(performance_, app_sounding_, app_pedals_,
                                   live_pedal_sent_, false);
                } else if (event.size && event.size == ble_midi::channel_size(event.buffer[0])) {
                    MidiEvent message{};
                    message.status = event.buffer[0];
                    message.data1 = event.buffer[1] & 127;
                    message.data2 = event.size >= 3 ? event.buffer[2] & 127 : 0;
                    perform_playback(message, event.time, true);
                }
                have_app = app.next();
            } else {
                perform_playback(playback_event, playback_offset);
                recording_player.advance();
                have_playback = recording_player.peek(frames, playback_event, playback_offset);
            }
        }
        recorder.process_end(frames_processed_ + frames);
        recording_player.end_block(frames);
        render_performance(performance_, left_.data(), right_.data(), frames);
        if (fading_)
            render_performance(fading_, tail_left_.data(), tail_right_.data(), frames);
        // A paused recording was sound-off'd by silence_recording(), so
        // rendering it would only produce silence; keep its buffers cleared
        // for the mix below instead.
        const bool playback_silent = playback_ && recording_player.paused() &&
            recording_fade_remaining_ == 0;
        if (playback_ && !playback_silent)
            render_performance(playback_, record_left_.data(), record_right_.data(), frames);
        else if (playback_silent) {
            std::fill_n(record_left_.data(), frames, 0);
            std::fill_n(record_right_.data(), frames, 0);
        }
        if (playback_fading_)
            render_performance(playback_fading_, record_tail_left_.data(),
                               record_tail_right_.data(), frames);
        for (unsigned frame = 0; frame < frames; ++frame) {
            const float old = static_cast<float>(fade_remaining_) / FadeFrames;
            const float incoming = 1 - old;
            left_[frame] *= incoming;
            right_[frame] *= incoming;
            if (old && fading_) {
                left_[frame] += old * tail_left_[frame];
                right_[frame] += old * tail_right_[frame];
            }
            if (fade_remaining_)
                --fade_remaining_;
            instrument_gain_ = step_toward(instrument_gain_,
                                           settings_->live_instrument_gain,
                                           1.0f / FadeFrames);
            left_[frame] *= instrument_gain_;
            right_[frame] *= instrument_gain_;
            const float recording_old = static_cast<float>(recording_fade_remaining_) / FadeFrames;
            const float recording_incoming = 1 - recording_old;
            recording_gain_ = step_toward(recording_gain_,
                                          settings_->recording_playback_gain,
                                          1.0f / FadeFrames);
            if (playback_) {
                left_[frame] += record_left_[frame] * recording_incoming * recording_gain_;
                right_[frame] += record_right_[frame] * recording_incoming * recording_gain_;
            }
            if (recording_old > 0 && playback_fading_) {
                left_[frame] += record_tail_left_[frame] * recording_old * recording_gain_;
                right_[frame] += record_tail_right_[frame] * recording_old * recording_gain_;
            }
            if (recording_fade_remaining_)
                --recording_fade_remaining_;
        }
        if (!fade_remaining_ && switch_committed_) {
            if (fading_)
                retired.store(std::exchange(fading_, nullptr), std::memory_order_release);
            switch_committed_ = false;
            busy.store(false, std::memory_order_release);
        }
        if (!recording_fade_remaining_ && playback_fading_)
            retire_recording(std::exchange(playback_fading_, nullptr));
        tracks.mix(left_.data(), right_.data(), frames, track_gain_,
                   settings_->track_gain);
        cue_mix(&cues_, left_.data(), right_.data(), frames);
        metronome_process(&metronome_, left_.data(), right_.data(), frames);
        published_metronome_beat_.store(metronome_.beat, std::memory_order_release);
        published_metronome_phase_.store(metronome_.phase, std::memory_order_release);
        published_metronome_bpm_.store(metronome_.bpm, std::memory_order_release);
        published_metronome_beats_.store(metronome_.beats, std::memory_order_release);
        auto* aux_left = static_cast<float*>(jack_port_get_buffer(aux_[0], frames));
        auto* aux_right = static_cast<float*>(jack_port_get_buffer(aux_[1], frames));
        for (unsigned frame = 0; frame < frames; ++frame) {
            bluetooth_gain_ = step_toward(bluetooth_gain_,
                                          settings_->bluetooth_audio_gain,
                                          1.0f / FadeFrames);
            left_[frame] += aux_left[frame] * bluetooth_gain_;
            right_[frame] += aux_right[frame] * bluetooth_gain_;
        }
        limiter_.process(left_.data(), right_.data(), out_left, out_right, frames,
                         settings_->ceiling, settings_->release, settings_->truepeak);
        for (unsigned frame = 0; frame < frames; ++frame) {
            master_gain_ = step_toward(master_gain_, settings_->master_gain,
                                       1.0f / FadeFrames);
            out_left[frame] *= master_gain_;
            out_right[frame] *= master_gain_;
        }
        frames_processed_ += frames;
        published_frames_.store(frames_processed_, std::memory_order_release);
        return 0;
    }

    Limiter limiter_;
    jack_client_t* client_;
public:
    TrackPlayer tracks;
    Recorder recorder;
    RecordingPlayer recording_player;
private:
    jack_port_t* midi_{};
    jack_port_t* app_midi_{};
    jack_port_t* midi_out_{};
    std::array<jack_port_t*, 2> outputs_{};
    std::array<jack_port_t*, 2> aux_{};
    MidiNotes keys_{};
    SoundNotes sounding_{}, playback_sounding_{}, app_sounding_{};
    std::array<std::array<std::int16_t, 128>, 16> recorded_pitch_{};
    MidiPedals pedal_values_{}, playback_pedals_{}, app_pedals_{};
    std::array<std::uint8_t, 3> live_pedal_sent_{}, playback_pedal_sent_{};
    std::bitset<16> outgoing_channels_{};
    bool keyboard_muted_{}, app_connected_{};
    std::array<std::atomic<std::uint32_t>, NoteCapacity> notes_{};
    std::atomic<std::uint64_t> notes_written_{0};
    std::array<std::atomic<std::uint32_t>, PedalCapacity> pedals_{};
    std::atomic<std::uint64_t> pedals_written_{0};
    std::array<std::atomic<unsigned>, 128> key_velocity_{};
    std::array<std::atomic<std::uint64_t>, ControlCapacity> control_events_{};
    std::array<std::atomic<std::uint64_t>, ControlCapacity> control_frames_{};
    std::atomic<std::uint64_t> controls_written_{0};
    std::uint64_t frames_processed_{};
    std::atomic<std::uint64_t> published_frames_{0};
    std::atomic<unsigned> published_metronome_beat_{0};
    std::atomic<double> published_metronome_phase_{0.0};
    std::atomic<unsigned> published_metronome_bpm_{120};
    std::atomic<unsigned> published_metronome_beats_{4};
    struct cues cues_{};
    struct metronome metronome_{};
    std::array<float, MaxFrames> left_{}, right_{}, tail_left_{}, tail_right_{};
    std::array<float, MaxFrames> record_left_{}, record_right_{};
    std::array<float, MaxFrames> record_tail_left_{}, record_tail_right_{};
    std::array<float, MaxFrames> scratch_left_{}, scratch_right_{};
    Performance* performance_{};
    Performance* fading_{};
    Performance* playback_{};
    Performance* playback_fading_{};
    float master_gain_{0};
    float instrument_gain_{0};
    float recording_gain_{0};
    float bluetooth_gain_{0};
    float track_gain_{0};
    unsigned fade_remaining_{};
    unsigned recording_fade_remaining_{};
    unsigned settings_cue_frames_{};
    int settings_cue_sound_{CUE_INFO};
    bool settings_initialized_{false};
    bool switch_committed_{};
    bool resend_pedals_{};
    bool playback_controls_changed_{};
    // Double-buffered settings. settings_ is audio-thread owned and only
    // changes when a pending slot is adopted, so the audio thread never
    // reads the slot the control thread is writing.
    // settings_next_index_ is touched by the control thread only.
    std::array<AudioSettings, 2> settings_slots_{};
    AudioSettings* settings_ = &settings_slots_[0];
    unsigned settings_next_index_{1};
    std::atomic<bool> settings_pending_{false};
    std::atomic<bool> cached_sending_{false}, cached_receiving_{false};
};
