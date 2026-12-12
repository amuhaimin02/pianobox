#include "engine.hpp"
#include "render.hpp"
#include "sound.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <csignal>
#include <cstddef>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <fstream>
#include <future>
#include <iostream>
#include <optional>
#include <random>
#include <string>
#include <string_view>
#include <thread>
#include <unordered_map>
#include <vector>

#include <fcntl.h>
#include <poll.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#include <alsa/asoundlib.h>
#include <json-c/json.h>

namespace fs = std::filesystem;
using Json = std::unique_ptr<json_object, decltype(&json_object_put)>;
constexpr auto close_json = &json_object_put;
using sound::member;
using sound::string_value;
using sound::int_member;
using sound::parse_kind;
constexpr float LimiterCeiling = -1.0f;
constexpr float LimiterRelease = 0.01f;
// Housekeeping can wait; a command still wakes poll() immediately.
constexpr int ControlPollMilliseconds = 100;
constexpr int TrackLoopOff = 0;
constexpr int TrackLoopOne = 1;
constexpr int TrackLoopAll = 2;
constexpr double TrackRestartSeconds = 3.0;
constexpr int RecordingLoopOff = TrackLoopOff;
constexpr int RecordingLoopOne = TrackLoopOne;
constexpr int RecordingLoopAll = TrackLoopAll;
constexpr double RecordingRestartSeconds = TrackRestartSeconds;
static volatile std::sig_atomic_t running = 1;

float percent_gain(int percent) {
    const float value = static_cast<float>(std::clamp(percent, 0, 100)) / 100.0f;
    return value * value;
}

ControlInput control_input(json_object* value) {
    ControlInput input;
    if (!value || !json_object_is_type(value, json_type_object))
        return input;
    auto* number = member(value, "value");
    if (!number || !json_object_is_type(number, json_type_int))
        return input;
    const int parsed = json_object_get_int(number);
    const auto kind = string_value(member(value, "kind"));
    if (kind == "key" && parsed >= 0 && parsed <= 127) {
        input.kind = ControlInputKind::Key;
        input.value = parsed;
    } else if (kind == "pedal" && parsed >= 0 && pedal_input_index(static_cast<unsigned>(parsed)) >= 0) {
        input.kind = ControlInputKind::Pedal;
        input.value = parsed;
    }
    return input;
}

const char* kind_name(int kind) {
    if (kind == SelectionInstrument)
        return "instrument";
    if (kind == SelectionPreset)
        return "preset";
    return "";
}

bool recording_token(const std::string& value) {
    std::string token = value;
    constexpr std::string_view prefix = "preview-";
    if (token.size() >= prefix.size() && token.compare(0, prefix.size(), prefix) == 0)
        token.erase(0, prefix.size());
    return token.size() == 32 && std::all_of(token.begin(), token.end(), [](unsigned char character) {
        return std::isxdigit(character) != 0;
    });
}

RecordingMeta recording_meta(json_object* config, unsigned rate) {
    RecordingMeta meta;
    meta.rate = rate;
    auto* metronome = member(config, "metronome");
    meta.bpm = static_cast<unsigned>(std::clamp(
        int_member(metronome, "bpm", 120),
        static_cast<int>(METRONOME_BPM_MIN), static_cast<int>(METRONOME_BPM_MAX)));
    meta.beats = static_cast<unsigned>(std::clamp(int_member(metronome, "beats", 4), 0, 12));
    auto* selection = member(config, "selection");
    meta.selection_kind = kind_name(parse_kind(selection ? member(selection, "kind") : nullptr));
    meta.selection_id = selection ? int_member(selection, "id") : 0;
    meta.created = static_cast<std::int64_t>(std::time(nullptr));
    return meta;
}

std::string normalized_name(std::string name) {
    std::transform(name.begin(), name.end(), name.begin(), [](unsigned char character) {
        return static_cast<char>(std::tolower(character));
    });
    std::replace(name.begin(), name.end(), '-', ' ');
    std::replace(name.begin(), name.end(), '_', ' ');
    return name;
}

bool midi_through(const std::string& name) {
    return normalized_name(name).find("midi through") != std::string::npos;
}

class ControlSocket {
public:
    explicit ControlSocket(fs::path path) : path_(std::move(path)) {
        sockaddr_un address{};
        address.sun_family = AF_UNIX;
        const auto name = path_.string();
        if (name.size() >= sizeof(address.sun_path))
            throw std::runtime_error("The engine control socket path is too long.");
        std::memcpy(address.sun_path, name.c_str(), name.size() + 1);
        listener_ = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
        if (listener_ < 0)
            throw std::runtime_error("Cannot create the engine control socket.");
        fs::remove(path_);
        if (bind(listener_, reinterpret_cast<const sockaddr*>(&address), sizeof(address)) ||
            chmod(path_.c_str(), 0660) || listen(listener_, 12)) {
            close(listener_);
            fs::remove(path_);
            throw std::runtime_error("Cannot listen on the engine control socket.");
        }
    }

    ~ControlSocket() {
        close(listener_);
        std::error_code error;
        fs::remove(path_, error);
    }

    template<class Handler>
    void serve(Handler handler) {
        pollfd descriptor{listener_, POLLIN, 0};
        if (poll(&descriptor, 1, ControlPollMilliseconds) < 1)
            return;
        int client = accept4(listener_, nullptr, nullptr, SOCK_CLOEXEC);
        if (client < 0)
            return;
        timeval timeout{0, 150000};
        setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
        setsockopt(client, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));

        std::string line;
        char buffer[1024];
        while (line.size() < 4096) {
            const auto count = recv(client, buffer, sizeof(buffer), 0);
            if (count <= 0)
                break;
            line.append(buffer, static_cast<size_t>(count));
            if (line.find('\n') != std::string::npos) {
                Json request(json_tokener_parse(line.c_str()), close_json);
                auto response = handler(request.get());
                std::string message = json_object_to_json_string_ext(response.get(), JSON_C_TO_STRING_PLAIN);
                message += '\n';
                for (size_t sent = 0; sent < message.size();) {
                    const auto length = send(client, message.data() + sent, message.size() - sent, MSG_NOSIGNAL);
                    if (length <= 0)
                        break;
                    sent += static_cast<size_t>(length);
                }
                break;
            }
        }
        close(client);
    }

private:
    fs::path path_;
    int listener_;
};

struct MidiPort {
    std::string port;
    std::string label;
};

constexpr unsigned WaveformRate = 20;
constexpr std::size_t WaveformBins = AutoRecordSeconds * WaveformRate + 1;

std::vector<unsigned char> recording_waveform(const RecordingBuffer& buffer, unsigned rate) {
    // Keep the controller reply bounded even if a held note extends the buffer.
    const auto bins = std::min<std::size_t>(
        WaveformBins, static_cast<std::size_t>(std::ceil(
            static_cast<double>(buffer.frames) * WaveformRate / rate)) + 1);
    std::vector<unsigned char> peaks(bins);
    std::array<std::array<int, 128>, 16> velocities{};
    int energy = 0;
    std::size_t cursor = 0;
    for (std::size_t index = 0; index < bins; ++index) {
        int maximum = energy;
        while (cursor < buffer.events.size()) {
            const auto& event = buffer.events[cursor];
            const auto bin = (event.frame * (bins - 1) + buffer.frames - 1) / buffer.frames;
            if (bin > index)
                break;
            ++cursor;
            auto& channel = velocities[event.status & 15];
            const auto kind = event.status & 0xf0;
            if (kind == 0x80 || kind == 0x90) {
                auto& old = channel[event.routing_key()];
                const int next = kind == 0x90 ? event.data2 : 0;
                energy += next * next - old * old;
                old = next;
                maximum = std::max(maximum, energy);
            } else if (kind == 0xb0 && (event.data1 == 120 || event.data1 == 123)) {
                for (auto& old : channel) {
                    energy -= old * old;
                    old = 0;
                }
            }
        }
        peaks[index] = static_cast<unsigned char>(
            std::min(255L, std::lround(std::sqrt(maximum) * 255 / 127)));
    }
    return peaks;
}

struct RecordingItem {
    int kind{SelectionNone};
    int id{};
};

struct PlaybackLoad {
    std::unique_ptr<RecordingPlayer::Playback> playback;
    std::unique_ptr<Performance> performance;
    std::vector<unsigned char> peaks;
    double duration{};
};

class Controller {
public:
    Controller(jack_client_t* client, const fs::path& runtime, const fs::path& state, const fs::path& assets,
               std::atomic<bool>& jack_down)
        : client_(client), snapshot_(state / "shared/engine.json"), samples_(state / "libraries"),
          tracks_(state / "tracks"), recordings_(state / "recordings"),
          engine_(client, assets, jack_down), socket_(runtime / "control.sock") {}

    void run() {
        read_snapshot();
        notes_cursor_ = engine_.note_count();
        pedals_cursor_ = engine_.pedal_count();
        auto* selection = member(config_.get(), "selection");
        int kind = parse_kind(member(selection, "kind"));
        int id = selection ? int_member(selection, "id") : 0;
        if (id)
            queue(kind, id, true, true);  // Startup load failures stay silent.
        while (running && !engine_.jack_down.load()) {
            delete engine_.retired.exchange(nullptr, std::memory_order_acq_rel);
            engine_.tracks.delete_retired();
            for (auto* retired = engine_.take_recording_retired(); retired;) {
                auto* next = retired->next_retired;
                delete retired;
                retired = next;
            }
            delete engine_.recording_player.retired.exchange(nullptr, std::memory_order_acq_rel);
            read_snapshot();
            if (pending_settings_ && engine_.set_settings(*pending_settings_))
                pending_settings_.reset();
            finish_load();
            finish_track_load();
            finish_recording();
            finish_playback_load();
            auto_advance_track();
            auto_advance_recording();
            const auto now = std::chrono::steady_clock::now();
            if (now >= next_ports_) {
                update_ports();
                next_ports_ = now + std::chrono::milliseconds(500);
            }
            socket_.serve([this](json_object* request) { return command(request); });
        }
        finalize_recording_on_exit();
        if (recording_save_.valid()) {
            try {
                recording_save_.wait();
            } catch (...) {
            }
        }
    }

private:
    void read_snapshot() {
        struct stat info{};
        if (stat(snapshot_.c_str(), &info) != 0)
            return;
        const std::array<std::uint64_t, 3> identity{
            static_cast<std::uint64_t>(info.st_ino), static_cast<std::uint64_t>(info.st_mtim.tv_sec),
            static_cast<std::uint64_t>(info.st_mtim.tv_nsec)};
        if (last_snapshot_ == identity)
            return;
        Json next(json_object_from_file(snapshot_.c_str()), close_json);
        if (!next || !json_object_is_type(member(next.get(), "volumes"), json_type_object) ||
            !json_object_is_type(member(next.get(), "selection"), json_type_object))
            return;
        config_ = std::move(next);
        last_snapshot_ = identity;
        AudioSettings settings;
        auto* volumes = member(config_.get(), "volumes");
        auto volume = [&](const char* name, int fallback) {
            return percent_gain(int_member(volumes, name, fallback));
        };
        settings.master_gain = volume("master", 50);
        settings.live_instrument_gain = volume("live_instrument", 100);
        settings.recording_playback_gain = volume("recording_playback", 100);
        settings.bluetooth_audio_gain = volume("bluetooth_audio", 100);
        settings.track_gain = volume("track", 100);
        settings.metronome_gain = volume("metronome", 100);
        auto* pitch = member(config_.get(), "pitch");
        settings.transpose = std::clamp(int_member(pitch, "transpose", 0), -12, 12);
        settings.octave_shift = sound::octave_shift(pitch);
        settings.ceiling = LimiterCeiling;
        settings.release = LimiterRelease;
        settings.truepeak = true;
        const int polyphony = int_member(member(config_.get(), "performance"),
                                         "polyphony", 64);
        polyphony_ = static_cast<unsigned>(std::clamp(polyphony > 0 ? polyphony : 64, 1, 512));
        auto* metronome = member(config_.get(), "metronome");
        settings.metronome_bpm = static_cast<unsigned>(std::clamp(
            int_member(metronome, "bpm", 120),
            static_cast<int>(METRONOME_BPM_MIN), static_cast<int>(METRONOME_BPM_MAX)));
        settings.metronome_beats = static_cast<unsigned>(
            std::clamp(int_member(metronome, "beats", 4), 0, 12));
        settings.metronome_sound = static_cast<unsigned>(std::clamp(
            int_member(metronome, "sound", 1), 1, static_cast<int>(METRONOME_SOUND_COUNT)));
        auto* track_settings = member(config_.get(), "tracks");
        auto* cues = member(config_.get(), "cues");
        settings.cues_enabled = !cues || json_object_get_boolean(cues);
        auto* velocity = member(config_.get(), "velocity");
        settings.velocity_enabled = string_value(member(velocity, "mode")) == "split";
        sound::read_velocity_response(velocity, settings.velocity);
        auto* controls = member(config_.get(), "controls");
        auto* hotkeys = member(controls, "hotkey");
        if (hotkeys && json_object_is_type(hotkeys, json_type_array)) {
            const auto count = json_object_array_length(hotkeys);
            for (size_t index = 0; index < count && settings.hotkey_count < MaxControlInputs; ++index) {
                const auto input = control_input(json_object_array_get_idx(hotkeys, index));
                if (input.kind != ControlInputKind::None)
                    settings.hotkeys[settings.hotkey_count++] = input;
            }
        }
        auto* actions = member(controls, "actions");
        if (actions && json_object_is_type(actions, json_type_array)) {
            const auto count = json_object_array_length(actions);
            for (size_t index = 0; index < count && settings.action_count < MaxControlActions; ++index) {
                auto* item = json_object_array_get_idx(actions, index);
                if (!item || !json_object_is_type(item, json_type_object))
                    continue;
                auto* code = member(item, "code");
                if (!code || !json_object_is_type(code, json_type_int))
                    continue;
                auto& action = settings.actions[settings.action_count];
                action.code = static_cast<std::uint32_t>(json_object_get_int(code));
                const auto cue = string_value(member(item, "cue"));
                if (cue == "info")
                    action.cue = CUE_INFO;
                else if (cue == "success")
                    action.cue = CUE_SUCCESS;
                action.preset = static_cast<std::uint32_t>(std::max(0, int_member(item, "preset")));
                auto* inputs = member(item, "inputs");
                if (inputs && json_object_is_type(inputs, json_type_array)) {
                    const auto inputs_count = json_object_array_length(inputs);
                    for (size_t input = 0; input < inputs_count &&
                                             action.input_count < MaxControlInputs; ++input) {
                        const auto parsed = control_input(json_object_array_get_idx(inputs, input));
                        if (parsed.kind != ControlInputKind::None)
                            action.inputs[action.input_count++] = parsed;
                    }
                }
                ++settings.action_count;
            }
        }
        sound::read_pedal_functions(config_.get(), settings.pedal_functions);

        int loop = TrackLoopOff;
        if (auto* mode = member(track_settings, "loop"); mode) {
            const std::string value = string_value(mode);
            if (value == "one")
                loop = TrackLoopOne;
            else if (value == "all" ||
                     (json_object_get_type(mode) == json_type_boolean && json_object_get_boolean(mode)))
                loop = TrackLoopAll;
        }
        const bool shuffle = (member(track_settings, "shuffle") &&
                              json_object_get_boolean(member(track_settings, "shuffle")));
        settings.track_loop = loop;
        settings.track_shuffle = shuffle;
        std::vector<std::string> order;
        if (auto* entries = member(config_.get(), "track_order");
            entries && json_object_is_type(entries, json_type_array)) {
            const auto count = json_object_array_length(entries);
            order.reserve(count);
            for (size_t index = 0; index < count; ++index) {
                const auto value = string_value(json_object_array_get_idx(entries, index));
                if (!value.empty())
                    order.push_back(value);
            }
        }
        std::unordered_map<std::string, std::string> items;
        if (auto* entries = member(config_.get(), "track_items");
            entries && json_object_is_type(entries, json_type_object)) {
            json_object_object_foreach(entries, key, value) {
                const auto file = string_value(member(value, "file"));
                if (!file.empty())
                    items[key] = file;
            }
        }
        const bool shuffle_changed = shuffle != track_shuffle_;
        track_loop_ = loop;
        track_shuffle_ = shuffle;
        track_order_ = std::move(order);
        track_items_ = std::move(items);
        auto* recording_settings = member(config_.get(), "recordings");
        int recording_loop = RecordingLoopOff;
        if (auto* mode = member(recording_settings, "loop"); mode) {
            const std::string value = string_value(mode);
            if (value == "one")
                recording_loop = RecordingLoopOne;
            else if (value == "all" ||
                     (json_object_get_type(mode) == json_type_boolean && json_object_get_boolean(mode)))
                recording_loop = RecordingLoopAll;
        }
        settings.recording_loop = recording_loop;
        recording_loop_ = recording_loop;
        std::vector<std::string> recording_order;
        if (auto* entries = member(config_.get(), "recording_order");
            entries && json_object_is_type(entries, json_type_array)) {
            const auto count = json_object_array_length(entries);
            recording_order.reserve(count);
            for (size_t index = 0; index < count; ++index) {
                const auto value = string_value(json_object_array_get_idx(entries, index));
                if (!value.empty())
                    recording_order.push_back(value);
            }
        }
        std::unordered_map<std::string, RecordingItem> recording_items;
        if (auto* entries = member(config_.get(), "recording_items");
            entries && json_object_is_type(entries, json_type_object)) {
            json_object_object_foreach(entries, key, value) {
                RecordingItem item;
                item.kind = parse_kind(member(value, "selection_kind"));
                item.id = int_member(value, "selection_id", 0);
                recording_items[key] = item;
            }
        }
        recording_order_ = std::move(recording_order);
        recording_items_ = std::move(recording_items);
        if (!active_track_id_.empty() && !track_items_.count(active_track_id_)) {
            engine_.tracks.request_stop();
            active_track_id_.clear();
        }
        if (!pending_track_id_.empty() && !track_items_.count(pending_track_id_)) {
            pending_track_id_.clear();
            queued_track_id_.clear();
            track_cancelled_ = true;
        }
        reconcile_track_queue(shuffle_changed);

        pending_settings_ = std::move(settings);
    }

    void cue_error() {
        engine_.pending_cue.store(CUE_ERROR, std::memory_order_release);
    }

    void queue(int kind, int id, bool cue_on_switch = true, bool startup = false) {
        sound::LoadSpec spec;
        error_.clear();
        // Shortcut-driven switches cue their own failure in the Hub, so this
        // synchronous cue is limited to Hub selections. Async load failures
        // always cue unless this is the initial startup load.
        if (!sound::build_spec(config_.get(), kind, id, spec, error_)) {
            if (!startup && cue_on_switch)
                cue_error();
            return;
        }
        load_cue_on_error_ = !startup;
        const auto rate = engine_.rate;
        const auto block = engine_.block;
        const auto polyphony = polyphony_;
        pending_kind_ = kind;
        pending_id_ = id;
        engine_.busy.store(true, std::memory_order_release);
        loading_ = std::async(std::launch::async, [root = samples_, spec, rate, block, polyphony, cue_on_switch] {
            setpriority(PRIO_PROCESS, 0, 5);
            return sound::load_performance(spec, root, rate, block, polyphony, cue_on_switch);
        });
    }

    void finish_load() {
        if (!loading_.valid() || loading_.wait_for(std::chrono::seconds(0)) != std::future_status::ready)
            return;
        try {
            engine_.ready.store(loading_.get().release(), std::memory_order_release);
        } catch (const std::exception& error) {
            error_ = error.what();
            engine_.busy.store(false, std::memory_order_release);
            if (load_cue_on_error_)
                cue_error();
        }
    }

    fs::path track_path(const std::string& id) {
        const auto item = track_items_.find(id);
        if (item == track_items_.end())
            throw std::runtime_error("This track is no longer in the saved library.");
        const fs::path relative = item->second;
        if (relative.empty() || relative.is_absolute() || relative.has_parent_path())
            throw std::runtime_error("The track path is outside the track directory.");
        std::error_code failure;
        const auto root = fs::canonical(tracks_, failure);
        if (failure)
            throw std::runtime_error("The track directory is missing.");
        const auto path = fs::canonical(root / relative, failure);
        if (failure || path.parent_path() != root || !fs::is_regular_file(path))
            throw std::runtime_error("The track file is missing.");
        return path;
    }

    void queue_track(const std::string& id, bool cue_errors = false) {
        if (track_items_.find(id) == track_items_.end()) {
            track_error_ = "This track is no longer in the saved library.";
            if (cue_errors)
                cue_error();
            return;
        }
        track_session_ = ++session_;
        if (track_loading_.valid()) {
            queued_track_id_ = id;
            pending_track_id_ = id;
            track_error_.clear();
            track_cancelled_ = false;
            return;
        }
        try {
            const auto path = track_path(id);
            pending_track_id_ = id;
            track_error_.clear();
            track_cancelled_ = false;
            const auto rate = engine_.rate;
            const auto speed = engine_.tracks.speed();
            track_loading_ = std::async(std::launch::async, [path, rate, speed] {
                setpriority(PRIO_PROCESS, 0, 5);
                return std::make_unique<TrackStream>(path, rate, speed);
            });
        } catch (const std::exception& error) {
            pending_track_id_.clear();
            track_error_ = error.what();
            if (cue_errors)
                cue_error();
        }
    }

    void finish_track_load() {
        if (!track_loading_.valid() ||
            track_loading_.wait_for(std::chrono::seconds(0)) != std::future_status::ready)
            return;
        std::unique_ptr<TrackStream> stream;
        try {
            stream = track_loading_.get();
        } catch (const std::exception& error) {
            if (!track_cancelled_ && queued_track_id_.empty()) {
                track_error_ = error.what();
                pending_track_id_.clear();
                cue_error();
            }
        }
        if (track_cancelled_ || !queued_track_id_.empty()) {
            stream.reset();
            if (track_cancelled_) {
                pending_track_id_.clear();
                track_cancelled_ = false;
            }
        } else if (stream) {
            track_stream_session_ = track_session_;
            engine_.tracks.start(std::move(stream), track_stream_session_);
            active_track_id_ = pending_track_id_;
            pending_track_id_.clear();
        }
        if (!queued_track_id_.empty()) {
            const auto next = std::move(queued_track_id_);
            queued_track_id_.clear();
            queue_track(next, true);
        }
    }

    fs::path recording_path(const std::string& id) const {
        return recordings_ / (id + ".json");
    }

    bool begin_recording(const std::string& id, std::string& failure) {
        if (!recording_token(id)) {
            failure = "This recording is no longer available.";
            return false;
        }
        if (record_active_ || engine_.recorder.recording() || engine_.recorder.take_ready() ||
            recording_save_.valid() || playback_loading_.valid()) {
            failure = "Wait for this recording to finish.";
            return false;
        }
        std::error_code error;
        if (fs::exists(recording_path(id), error)) {
            failure = "That recording already exists.";
            return false;
        }
        read_snapshot();
        record_meta_ = recording_meta(config_.get(), engine_.rate);
        record_id_ = id;
        record_active_ = true;
        record_discard_ = false;
        record_error_.clear();
        playback_cancelled_ = true;
        engine_.recording_player.request_stop();
        engine_.recording_release.store(true, std::memory_order_release);
        playback_id_.clear();
        playback_error_.clear();
        preview_error_.clear();
        engine_.recorder.request_start();
        return true;
    }

    void stop_recording_playback() {
        playback_cancelled_ = true;
        engine_.recording_player.request_stop();
        engine_.recording_release.store(true, std::memory_order_release);
        if (playback_id_ == "sound_preview")
            preview_error_.clear();
        playback_id_.clear();
        playback_error_.clear();
    }

    bool play_recording(const std::string& id, int kind, int sound_id, std::string& failure) {
        if (!recording_token(id)) {
            failure = "This recording is no longer available.";
            return false;
        }
        if (record_active_ || engine_.recorder.recording() || engine_.recorder.take_ready() ||
            recording_save_.valid()) {
            failure = "Stop recording before playing this take.";
            return false;
        }
        if (playback_loading_.valid()) {
            failure = "A recording is already being prepared.";
            return false;
        }
        if (kind == SelectionNone || !sound_id) {
            failure = "This take has no saved instrument. Choose a sound in Edit.";
            return false;
        }
        read_snapshot();
        sound::LoadSpec spec;
        if (!sound::build_spec(config_.get(), kind, sound_id, spec, failure))
            return false;
        const auto path = recording_path(id);
        std::error_code error;
        if (!fs::is_regular_file(path, error)) {
            failure = "This recording’s file is missing.";
            return false;
        }
        queue_recording_playback(id, spec, path);
        return true;
    }

    void queue_recording_playback(const std::string& id, const sound::LoadSpec& spec,
                                  const fs::path& path, std::unique_ptr<RecordingBuffer> buffer = {}) {
        playback_cancelled_ = false;
        playback_error_.clear();
        preview_error_.clear();
        playback_id_ = id;
        playback_session_ = ++session_;
        preview_peaks_.clear();
        engine_.recording_release.store(true, std::memory_order_release);
        engine_.recording_player.request_stop();
        const auto rate = engine_.rate;
        const auto block = engine_.block;
        const auto polyphony = polyphony_;
        const bool preview = id == "sound_preview";
        playback_loading_ = std::async(
            std::launch::async, [path, rate, block, polyphony, spec, preview, root = samples_,
                                 buffer = std::move(buffer)]() mutable {
                std::vector<unsigned char> peaks;
                double duration = 0;
                if (buffer) {
                    peaks = recording_waveform(*buffer, rate);
                    duration = static_cast<double>(buffer->frames) / rate;
                } else {
                    buffer = std::make_unique<RecordingBuffer>();
                    std::string reason;
                    if (!read_recording(path, rate, *buffer, reason))
                        throw std::runtime_error(reason);
                }
                setpriority(PRIO_PROCESS, 0, 5);
                auto performance = sound::load_performance(spec, root, rate, block, polyphony);
                if (preview && performance && buffer) {
                    const int shift = preview_octave_shift(performance.get(), rate, block);
                    if (shift)
                        for (auto& event : buffer->events)
                            event.data1 = static_cast<std::uint8_t>(
                                std::clamp(static_cast<int>(event.data1) + shift, 0, 127));
                }
                return PlaybackLoad{RecordingPlayer::prepare(std::move(buffer)), std::move(performance),
                                    std::move(peaks), duration};
            });
    }

    std::vector<MidiEvent> auto_record_snapshot(std::string& failure) const {
        auto events = engine_.recorder.auto_record_window(AutoRecordSeconds, engine_.frames_processed());
        if (events.empty())
            failure = "Nothing has been played in the last two minutes.";
        return events;
    }

    bool play_auto_record(std::string& failure) {
        if (record_active_ || engine_.recorder.recording() || engine_.recorder.take_ready() ||
            recording_save_.valid()) {
            failure = "Stop recording before previewing Auto-record.";
            return false;
        }
        if (playback_loading_.valid()) {
            failure = "A recording is already being prepared.";
            return false;
        }
        auto events = auto_record_snapshot(failure);
        if (events.empty())
            return false;
        read_snapshot();
        const auto active = engine_.active_selection.load(std::memory_order_acquire);
        if (active.kind == SelectionNone) {
            failure = "Choose a sound to preview Auto-record.";
            return false;
        }
        sound::LoadSpec spec;
        if (!sound::build_spec(config_.get(), active.kind, active.id, spec, failure))
            return false;
        auto buffer = std::make_unique<RecordingBuffer>();
        buffer->frames = std::max<std::uint64_t>(1, events.back().frame);
        buffer->events = std::move(events);
        queue_recording_playback("auto_record", spec, {}, std::move(buffer));
        return true;
    }

    // The audition phrase: four quarter notes then a whole-note chord at
    // 150 BPM, with a release tail after the last note-off.
    std::unique_ptr<RecordingBuffer> sound_preview_buffer() const {
        const auto rate = engine_.rate;
        const auto at = [rate](double seconds) {
            return static_cast<std::uint64_t>(seconds * rate);
        };
        auto buffer = std::make_unique<RecordingBuffer>();
        const auto note = [&buffer](std::uint64_t frame, unsigned char key, bool on) {
            buffer->events.push_back(
                {frame, static_cast<std::uint8_t>(on ? 0x90 : 0x80), key,
                 static_cast<std::uint8_t>(on ? 100 : 0), -1});
        };
        unsigned index = 0;
        for (const unsigned char key : {60, 64, 67, 72}) {
            const auto start = at(index * 0.4);
            note(start, key, true);
            note(at(index * 0.4 + 0.35), key, false);
            ++index;
        }
        for (const unsigned char key : {64, 67, 72}) {
            note(at(1.6), key, true);
        }
        for (const unsigned char key : {64, 67, 72}) {
            note(at(3.15), key, false);
        }
        buffer->frames = at(5.2);
        return buffer;
    }

    bool play_sound_preview(json_object* request, std::string& failure) {
        if (record_active_ || engine_.recorder.recording() || engine_.recorder.take_ready() ||
            recording_save_.valid()) {
            failure = "Stop recording before previewing a sound.";
            return false;
        }
        if (playback_loading_.valid()) {
            failure = "Wait for the sound to finish preparing.";
            return false;
        }
        read_snapshot();
        sound::LoadSpec spec;
        if (!sound::build_preview_spec(config_.get(), request, spec, failure))
            return false;
        queue_recording_playback("sound_preview", spec, {}, sound_preview_buffer());
        preview_session_ = playback_session_;
        return true;
    }

    bool save_auto_record(const std::string& id, std::string& failure) {
        if (!recording_token(id)) {
            failure = "This recording is no longer available.";
            return false;
        }
        if (record_active_ || engine_.recorder.recording() || engine_.recorder.take_ready() ||
            recording_save_.valid()) {
            failure = "Stop recording before saving Auto-record.";
            return false;
        }
        std::error_code error;
        if (fs::exists(recording_path(id), error)) {
            failure = "That recording already exists.";
            return false;
        }
        auto events = auto_record_snapshot(failure);
        if (events.empty())
            return false;
        read_snapshot();
        auto meta = recording_meta(config_.get(), engine_.rate);
        meta.auto_record = true;
        const auto path = recording_path(id);
        recording_save_ = std::async(std::launch::async, [path, events = std::move(events), meta] {
            std::string failure;
            write_recording(path, events.data(), events.size(), 0, meta, failure);
            return failure;
        });
        return true;
    }

    void finalize_recording_on_exit() {
        if (!record_active_ || recording_save_.valid())
            return;
        if (engine_.recorder.recording()) {
            engine_.recorder.request_stop();
            for (int attempt = 0; attempt < 50 && !engine_.recorder.take_ready(); ++attempt)
                std::this_thread::sleep_for(std::chrono::milliseconds(10));
        }
        if (!engine_.recorder.take_ready())
            return;
        const auto count = engine_.recorder.take_count();
        if (record_discard_ || !count) {
            engine_.recorder.release_take();
            record_active_ = false;
            return;
        }
        std::string failure;
        write_recording(recording_path(record_id_), engine_.recorder.take_events(),
                        static_cast<std::size_t>(count), engine_.recorder.start_frame(),
                        record_meta_, failure);
        engine_.recorder.release_take();
        record_active_ = false;
    }

    void finish_recording() {
        if (recording_save_.valid()) {
            if (recording_save_.wait_for(std::chrono::seconds(0)) != std::future_status::ready)
                return;
            std::string failure;
            try {
                failure = recording_save_.get();
            } catch (const std::exception& error) {
                failure = error.what();
            }
            recording_save_ = std::future<std::string>();
            // An Auto-record save owns a copy of its events and has no take
            // to release; a real take stays held until its save finishes.
            if (record_active_) {
                engine_.recorder.release_take();
                record_active_ = false;
            }
            if (!failure.empty()) {
                record_error_ = failure;
                cue_error();
            }
            return;
        }
        if (!record_active_) {
            if (engine_.recorder.take_ready())
                engine_.recorder.release_take();
            return;
        }
        if (!engine_.recorder.take_ready())
            return;
        if (engine_.recorder.time_limit_reached()) {
            record_error_ = "The recording reached the three-hour limit.";
            cue_error();
        }
        const auto count = engine_.recorder.take_count();
        if (record_discard_ || !count) {
            engine_.recorder.release_take();
            record_active_ = false;
            record_discard_ = false;
            if (!count && record_error_.empty())
                record_error_ = "Nothing was recorded.";
            return;
        }
        if (engine_.recorder.overrun() && record_error_.empty()) {
            record_error_ = "This recording is too long to save.";
            cue_error();
        }
        const auto path = recording_path(record_id_);
        const auto base = engine_.recorder.start_frame();
        auto* events = engine_.recorder.take_events();
        auto meta = record_meta_;
        const auto total = static_cast<std::size_t>(count);
        recording_save_ = std::async(std::launch::async, [path, events, total, base, meta] {
            std::string failure;
            write_recording(path, events, total, base, meta, failure);
            return failure;
        });
    }

    void finish_playback_load() {
        if (!playback_loading_.valid() ||
            playback_loading_.wait_for(std::chrono::seconds(0)) != std::future_status::ready)
            return;
        PlaybackLoad loaded;
        std::string failure;
        try {
            loaded = playback_loading_.get();
        } catch (const std::exception& error) {
            failure = error.what();
        }
        playback_loading_ = std::future<PlaybackLoad>();
        if (playback_cancelled_)
            return;
        if (!failure.empty() || !loaded.playback || !loaded.performance) {
            const bool preview = playback_id_ == "sound_preview";
            const std::string message = failure.empty()
                ? (preview ? "This sound couldn’t be prepared."
                           : "This recording couldn’t be prepared.")
                : failure;
            if (preview)
                preview_error_ = message;
            else
                playback_error_ = message;
            engine_.recording_release.store(true, std::memory_order_release);
            cue_error();
            return;
        }
        preview_peaks_ = std::move(loaded.peaks);
        preview_duration_ = loaded.duration;
        engine_.recording_ready.store(loaded.performance.release(), std::memory_order_release);
        loaded.playback->session = playback_session_;
        engine_.recording_player.publish(std::move(loaded.playback));
    }

    const std::string& current_track_id() const {
        return !pending_track_id_.empty() ? pending_track_id_ : active_track_id_;
    }

    bool restart_track(bool preserve_paused) {
        if (!track_ready())
            return false;
        track_session_ = ++session_;
        engine_.tracks.set_marks(-1, -1);
        engine_.tracks.request_seek(0);
        if (!preserve_paused)
            engine_.tracks.set_paused(false);
        return true;
    }

    bool start_track(const std::string& id) {
        if (!track_items_.count(id))
            return false;
        if (id == active_track_id_ && track_ready())
            return restart_track(false);
        queue_track(id, true);
        return track_error_.empty();
    }

    std::vector<std::string> shuffled_track_ids(const std::string& exclude) {
        std::vector<std::string> ids;
        for (const auto& id : track_order_)
            if (id != exclude && track_items_.count(id))
                ids.push_back(id);
        std::shuffle(ids.begin(), ids.end(), track_random_);
        return ids;
    }

    void reset_track_queue(const std::string& current) {
        track_history_.clear();
        track_bag_ = track_shuffle_ ? shuffled_track_ids(current) : std::vector<std::string>{};
    }

    void reconcile_track_queue(bool shuffle_changed) {
        auto keep = [this](std::vector<std::string>& ids) {
            ids.erase(std::remove_if(ids.begin(), ids.end(),
                                     [this](const std::string& id) { return !track_items_.count(id); }),
                      ids.end());
        };
        keep(track_bag_);
        keep(track_history_);
        if (track_shuffle_) {
            const std::string current = current_track_id();
            for (const auto& id : track_order_) {
                if (id == current || !track_items_.count(id) ||
                    std::find(track_bag_.begin(), track_bag_.end(), id) != track_bag_.end() ||
                    std::find(track_history_.begin(), track_history_.end(), id) != track_history_.end())
                    continue;
                std::uniform_int_distribution<size_t> place(0, track_bag_.size());
                track_bag_.insert(track_bag_.begin() + static_cast<std::ptrdiff_t>(place(track_random_)), id);
            }
        }
        if (shuffle_changed)
            reset_track_queue(current_track_id());
    }

    bool advance_sequential(int direction, bool automatic, const std::string& current) {
        auto found = std::find(track_order_.begin(), track_order_.end(), current);
        auto index = found == track_order_.end()
            ? (direction > 0 ? std::ptrdiff_t{-1} : std::ptrdiff_t{0})
            : std::distance(track_order_.begin(), found);
        for (size_t attempt = 0; attempt <= track_order_.size(); ++attempt) {
            index += direction;
            if (index < 0) {
                if (track_loop_ != TrackLoopAll)
                    return direction < 0 && !current.empty() && track_items_.count(current) &&
                        restart_track(true);
                index = static_cast<std::ptrdiff_t>(track_order_.size()) - 1;
            } else if (index >= static_cast<std::ptrdiff_t>(track_order_.size())) {
                if (track_loop_ != TrackLoopAll) {
                    if (!automatic && direction > 0 && track_loop_ == TrackLoopOne &&
                        track_order_.size() == 1 && !current.empty())
                        return restart_track(false);
                    return false;
                }
                index = 0;
            }
            if (index < 0 || index >= static_cast<std::ptrdiff_t>(track_order_.size()))
                return false;
            const auto& id = track_order_[static_cast<size_t>(index)];
            if (track_items_.count(id))
                return start_track(id);
        }
        return false;
    }

    bool advance_shuffled(int direction, bool automatic, const std::string& current) {
        if (direction < 0) {
            while (!track_history_.empty()) {
                const std::string target = track_history_.back();
                track_history_.pop_back();
                if (!track_items_.count(target))
                    continue;
                if (!current.empty() && current != target && track_items_.count(current))
                    track_bag_.insert(track_bag_.begin(), current);
                return start_track(target);
            }
            return !current.empty() && track_items_.count(current) && restart_track(true);
        }
        if (current.empty()) {
            track_history_.clear();
            track_bag_ = shuffled_track_ids("");
        }
        while (true) {
            while (!track_bag_.empty() && !track_items_.count(track_bag_.front()))
                track_bag_.erase(track_bag_.begin());
            if (track_bag_.empty()) {
                if (track_loop_ != TrackLoopAll) {
                    if (!automatic && track_loop_ == TrackLoopOne && track_order_.size() == 1 &&
                        !current.empty())
                        return restart_track(false);
                    return false;
                }
                track_bag_ = shuffled_track_ids(current);
                if (track_bag_.empty())
                    return !current.empty() && track_items_.count(current) && start_track(current);
                continue;
            }
            const std::string target = track_bag_.front();
            track_bag_.erase(track_bag_.begin());
            if (!current.empty())
                track_history_.push_back(current);
            return start_track(target);
        }
    }

    bool advance_track(int direction, bool automatic) {
        if (track_order_.empty())
            return false;
        const std::string current = current_track_id();
        if (!automatic && direction < 0 && track_ready() &&
            engine_.tracks.position() > TrackRestartSeconds)
            return restart_track(true);
        if (automatic && track_loop_ == TrackLoopOne && !current.empty())
            return restart_track(false);
        if (track_shuffle_)
            return advance_shuffled(direction, automatic, current);
        return advance_sequential(direction, automatic, current);
    }

    void auto_advance_track() {
        if (engine_.tracks.finished.exchange(false, std::memory_order_acq_rel))
            advance_track(1, true);
    }

    bool restart_recording(bool preserve_paused) {
        if (!recording_ready() || engine_.recording_player.duration() <= 0)
            return false;
        engine_.recording_player.request_restart(preserve_paused);
        return true;
    }

    bool restart_current_recording(bool preserve_paused) {
        if (!recording_ready() || engine_.recording_player.duration() <= 0 ||
            playback_id_ == "auto_record")
            return false;
        if (!engine_.recording_player.finished() || recording_loop_ == RecordingLoopOne)
            return restart_recording(preserve_paused);
        // A finished take's performance was released unless Loop One kept
        // it, so starting it again needs a fresh load.
        return start_recording(playback_id_);
    }

    bool start_recording(const std::string& id) {
        auto found = recording_items_.find(id);
        if (found == recording_items_.end())
            return false;
        if (id == playback_id_ && recording_ready() && playback_error_.empty() &&
            !engine_.recording_player.finished())
            return restart_recording(false);
        std::string failure;
        return play_recording(id, found->second.kind, found->second.id, failure);
    }

    bool advance_recording(int direction, bool automatic) {
        const std::string current = playback_id_;
        const bool queued = recording_items_.count(current) != 0;
        if (!automatic && direction < 0 && queued && recording_ready() &&
            engine_.recording_player.position() > RecordingRestartSeconds)
            return restart_current_recording(true);
        if (automatic && recording_loop_ == RecordingLoopOne) {
            if (current.empty() || playback_loading_.valid())
                return false;
            return restart_recording(false);
        }
        if (current == "auto_record")
            return false;
        auto found = std::find(recording_order_.begin(), recording_order_.end(), current);
        auto index = found == recording_order_.end()
            ? (direction > 0 ? std::ptrdiff_t{-1} : std::ptrdiff_t{0})
            : std::distance(recording_order_.begin(), found);
        for (size_t attempt = 0; attempt <= recording_order_.size(); ++attempt) {
            index += direction;
            if (index < 0) {
                if (recording_loop_ != RecordingLoopAll)
                    return direction < 0 && queued && restart_current_recording(true);
                index = static_cast<std::ptrdiff_t>(recording_order_.size()) - 1;
            } else if (index >= static_cast<std::ptrdiff_t>(recording_order_.size())) {
                if (recording_loop_ != RecordingLoopAll) {
                    if (!automatic && direction > 0 && recording_loop_ == RecordingLoopOne &&
                        recording_order_.size() == 1 && queued)
                        return restart_current_recording(false);
                    return false;
                }
                index = 0;
            }
            if (index < 0 || index >= static_cast<std::ptrdiff_t>(recording_order_.size()))
                return false;
            const auto& id = recording_order_[static_cast<size_t>(index)];
            if (recording_items_.count(id)) {
                if (start_recording(id))
                    return true;
                if (!automatic)
                    return false;
            }
        }
        return false;
    }

    void auto_advance_recording() {
        if (playback_id_ == "sound_preview") {
            if (engine_.recording_player.consume_finished()) {
                playback_id_.clear();
                engine_.recording_release.store(true, std::memory_order_release);
            }
            return;
        }
        if (engine_.recording_player.consume_finished() && !playback_id_.empty())
            advance_recording(1, true);
    }

    void update_ports() {
        if (engine_.jack_down.load())
            return;
        engine_.refresh_port_connections();
        auto physical = jack_get_ports(client_, nullptr, JACK_DEFAULT_AUDIO_TYPE,
                                              JackPortIsInput | JackPortIsPhysical);
        if (physical) {
            for (unsigned i = 0; i < 2 && physical[i]; ++i) {
                auto* output = jack_port_by_name(client_, engine_.output_port(i));
                if (output && !jack_port_connected_to(output, physical[i]))
                    jack_connect(client_, engine_.output_port(i), physical[i]);
            }
            jack_free(physical);
        }

        auto bridge = jack_get_ports(client_, "pianobox-bt:.*", JACK_DEFAULT_AUDIO_TYPE,
                                     JackPortIsOutput);
        if (bridge) {
            for (unsigned i = 0; i < 2 && bridge[i]; ++i) {
                auto* aux = jack_port_by_name(client_, engine_.aux_port(i));
                if (aux && !jack_port_connected_to(aux, bridge[i]))
                    jack_connect(client_, bridge[i], engine_.aux_port(i));
            }
            jack_free(bridge);
        }

        std::vector<MidiPort> inputs;
        auto ports = jack_get_ports(client_, nullptr, JACK_DEFAULT_MIDI_TYPE, JackPortIsOutput);
        if (ports) {
            for (unsigned i = 0; ports[i]; ++i) {
                auto* port = jack_port_by_name(client_, ports[i]);
                if (!port || jack_port_is_mine(client_, port) ||
                    std::string_view(ports[i]) == "pianobox-midi-in:app")
                    continue;
                const auto length = jack_port_name_size();
                std::vector<char> first(length), second(length);
                char* aliases[]{first.data(), second.data()};
                const int count = jack_port_get_aliases(port, aliases);
                auto label = count > 0 ? std::string(aliases[0]) : std::string(ports[i]);
                if (!midi_through(label) && !midi_through(ports[i]))
                    inputs.push_back({ports[i], std::move(label)});
            }
            jack_free(ports);
        }
        auto selected = string_value(member(config_.get(), "midi_input"));
        auto choice = inputs.end();
        if (selected.empty() && !inputs.empty())
            choice = inputs.begin();
        else if (!selected.empty())
            choice = std::find_if(inputs.begin(), inputs.end(),
                                  [&](const auto& input) { return input.label == selected; });
        const std::string wanted = choice == inputs.end() ? "" : choice->port;
        const bool present = !wanted.empty() && input_port_ == wanted && [&] {
            auto* port = jack_port_by_name(client_, engine_.midi_port());
            return port && jack_port_connected_to(port, wanted.c_str());
        }();
        if (input_port_ != wanted || (!wanted.empty() && !present)) {
            if (!input_port_.empty()) {
                jack_disconnect(client_, input_port_.c_str(), engine_.midi_port());
                engine_.reset_keyboard.store(true, std::memory_order_release);
            }
            input_port_.clear();
            input_label_.clear();
            if (!wanted.empty() && !jack_connect(client_, wanted.c_str(), engine_.midi_port())) {
                input_port_ = wanted;
                input_label_ = choice->label;
            }
        }
        inputs_ = std::move(inputs);
    }

    bool track_ready() const {
        return !active_track_id_.empty() && !track_loading_.valid() &&
            track_stream_session_ != 0 && engine_.tracks.session() == track_stream_session_;
    }

    bool recording_ready() const {
        return !playback_id_.empty() && engine_.recording_player.session() == playback_session_;
    }

    Json command(json_object* request) {
        Json result(json_object_new_object(), close_json);
        auto add_string = [&](const char* key, const std::string& value) {
            json_object_object_add(result.get(), key, json_object_new_string(value.c_str()));
        };
        auto add_bool = [&](const char* key, bool value) {
            json_object_object_add(result.get(), key, json_object_new_boolean(value));
        };
        auto add_int = [&](const char* key, int value) {
            json_object_object_add(result.get(), key, json_object_new_int(value));
        };
        auto is_current = [&](std::uint64_t session, bool ready) {
            auto* expected = member(request, "session");
            return !expected || (ready && string_value(expected) == std::to_string(session));
        };
        auto add_session = [](json_object* status, std::uint64_t generation) {
            json_object_object_add(status, "session",
                                   json_object_new_string(std::to_string(generation).c_str()));
        };
        auto add_track = [&] {
            auto* track = json_object_new_object();
            add_session(track, track_session_);
            json_object_object_add(track, "id", json_object_new_string(active_track_id_.c_str()));
            json_object_object_add(track, "pending",
                                   json_object_new_string(pending_track_id_.c_str()));
            const bool loading = track_loading_.valid() &&
                track_loading_.wait_for(std::chrono::seconds(0)) != std::future_status::ready;
            json_object_object_add(track, "loading", json_object_new_boolean(loading));
            json_object_object_add(track, "playing",
                                   json_object_new_boolean(engine_.tracks.playing()));
            json_object_object_add(track, "paused",
                                   json_object_new_boolean(engine_.tracks.paused()));
            json_object_object_add(track, "loaded",
                                   json_object_new_boolean(track_ready()));
            json_object_object_add(track, "speed",
                                   json_object_new_double(engine_.tracks.speed()));
            json_object_object_add(track, "position",
                                   json_object_new_double(engine_.tracks.position()));
            json_object_object_add(track, "duration",
                                   json_object_new_double(engine_.tracks.duration()));
            const auto mark_a = engine_.tracks.mark_a();
            const auto mark_b = engine_.tracks.mark_b();
            json_object_object_add(track, "a", mark_a < 0 ? json_object_new_null()
                                                           : json_object_new_double(mark_a));
            json_object_object_add(track, "b", mark_b < 0 ? json_object_new_null()
                                                           : json_object_new_double(mark_b));
            json_object_object_add(track, "error",
                                   json_object_new_string(track_error_.c_str()));
            json_object_object_add(result.get(), "track", track);
        };
        auto add_recorder = [&] {
            auto* recorder = json_object_new_object();
            const auto now = engine_.frames_processed();
            const bool saving = engine_.recorder.take_ready() || recording_save_.valid();
            const char* state = !record_active_ ? "idle" : saving ? "saving" : "recording";
            json_object_object_add(recorder, "state", json_object_new_string(state));
            json_object_object_add(recorder, "id",
                                   json_object_new_string(record_active_ ? record_id_.c_str() : ""));
            json_object_object_add(
                recorder, "duration",
                json_object_new_double(record_active_ ? engine_.recorder.duration(now) : 0.0));
            json_object_object_add(
                recorder, "events",
                json_object_new_int64(static_cast<std::int64_t>(engine_.recorder.take_count())));
            json_object_object_add(recorder, "error",
                                   json_object_new_string(record_error_.c_str()));
            const auto auto_record = engine_.recorder.auto_record_info();
            auto* last = json_object_new_object();
            json_object_object_add(last, "events", json_object_new_int(auto_record.first));
            json_object_object_add(last, "seconds", json_object_new_double(auto_record.second));
            json_object_object_add(recorder, "auto_record", last);
            json_object_object_add(result.get(), "recorder", recorder);
        };
        auto add_recording_playback = [&] {
            auto* playback = json_object_new_object();
            add_session(playback, playback_session_);
            // A sound preview borrows this slot but is not a recording, so
            // reporting it here would look like a loaded take to the Hub.
            const bool preview = playback_id_ == "sound_preview";
            const bool loading = !preview && !playback_id_.empty() && playback_error_.empty() && !recording_ready();
            json_object_object_add(playback, "id",
                                   json_object_new_string(preview ? "" : playback_id_.c_str()));
            json_object_object_add(playback, "loading", json_object_new_boolean(loading));
            json_object_object_add(playback, "playing",
                                   json_object_new_boolean(!preview && engine_.recording_player.playing()));
            json_object_object_add(playback, "paused",
                                   json_object_new_boolean(!preview && engine_.recording_player.paused()));
            json_object_object_add(playback, "finished",
                                   json_object_new_boolean(!preview && engine_.recording_player.finished()));
            json_object_object_add(playback, "position",
                                   json_object_new_double(preview ? 0 : engine_.recording_player.position()));
            json_object_object_add(playback, "duration",
                                   json_object_new_double(preview ? 0 : engine_.recording_player.duration()));
            const auto mark_a = preview ? -1 : engine_.recording_player.mark_a();
            const auto mark_b = preview ? -1 : engine_.recording_player.mark_b();
            json_object_object_add(playback, "a", mark_a < 0
                ? json_object_new_null() : json_object_new_double(mark_a));
            json_object_object_add(playback, "b", mark_b < 0
                ? json_object_new_null() : json_object_new_double(mark_b));
            json_object_object_add(playback, "error",
                                   json_object_new_string(playback_error_.c_str()));
            json_object_object_add(result.get(), "recording_playback", playback);
        };
        auto add_sound_preview = [&] {
            auto* preview = json_object_new_object();
            const bool active = playback_id_ == "sound_preview";
            // Keep the last session after finishing so clients can tell their
            // preview ended instead of mistaking a stale status for loading.
            json_object_object_add(preview, "session",
                                   json_object_new_string(
                                       preview_session_ ? std::to_string(preview_session_).c_str() : ""));
            const bool loading = active && preview_error_.empty() && !recording_ready();
            json_object_object_add(preview, "loading", json_object_new_boolean(loading));
            json_object_object_add(preview, "playing",
                                   json_object_new_boolean(active && engine_.recording_player.playing()));
            json_object_object_add(preview, "error",
                                   json_object_new_string(active ? preview_error_.c_str() : ""));
            json_object_object_add(result.get(), "sound_preview", preview);
        };
        const auto name = string_value(member(request, "command"));
        const bool busy = engine_.busy.load(std::memory_order_acquire);
        const auto active = engine_.active_selection.load(std::memory_order_acquire);
        if (name == "status") {
            add_int("active", active.id);
            add_string("active_kind", kind_name(active.kind));
            add_int("pending", busy ? pending_id_ : 0);
            add_string("pending_kind", busy ? kind_name(pending_kind_) : "");
            add_int("xruns", engine_.xruns.load());
            json_object_object_add(
                result.get(), "note_count",
                json_object_new_int64(static_cast<std::int64_t>(engine_.note_count())));
            json_object_object_add(
                result.get(), "pedal_count",
                json_object_new_int64(static_cast<std::int64_t>(engine_.pedal_count())));
            json_object_object_add(
                result.get(), "held",
                json_object_new_int(static_cast<int>(engine_.held_count())));
            add_bool("bluetooth_input", engine_.bluetooth_connected());
            add_bool("busy", busy);
            add_bool("waiting", engine_.ready.load() != nullptr);
            add_bool("metronome", engine_.metronome_enabled.load(std::memory_order_acquire));
            add_int("metronome_beat", static_cast<int>(engine_.metronome_beat()));
            json_object_object_add(result.get(), "metronome_phase",
                                   json_object_new_double(engine_.metronome_phase()));
            add_int("metronome_bpm", static_cast<int>(engine_.metronome_bpm()));
            add_int("metronome_beats", static_cast<int>(engine_.metronome_beats()));
            add_string("error", error_);
            add_string("midi_input", input_label_);
            auto* inputs = json_object_new_array();
            for (const auto& input : inputs_)
                json_object_array_add(inputs, json_object_new_string(input.label.c_str()));
            json_object_object_add(result.get(), "inputs", inputs);
            add_track();
            add_recorder();
            add_recording_playback();
            add_sound_preview();
        } else if (name == "reset-xruns") {
            engine_.xruns.store(0, std::memory_order_relaxed);
            add_int("xruns", 0);
            add_bool("ok", true);
        } else if (name == "notes") {
            auto* reset = member(request, "reset");
            if (reset && json_object_get_boolean(reset)) {
                notes_cursor_ = engine_.note_count();
                pedals_cursor_ = engine_.pedal_count();
            }
            const auto events = engine_.notes_since(notes_cursor_);
            auto* notes = json_object_new_array();
            for (const auto& event : events) {
                auto* item = json_object_new_object();
                json_object_object_add(item, "key", json_object_new_int(static_cast<int>(event.key)));
                json_object_object_add(item, "velocity", json_object_new_int(static_cast<int>(event.velocity)));
                json_object_array_add(notes, item);
            }
            json_object_object_add(result.get(), "notes", notes);
            const auto pedal_events = engine_.pedals_since(pedals_cursor_);
            auto* pedals = json_object_new_array();
            for (const auto& event : pedal_events) {
                auto* item = json_object_new_object();
                json_object_object_add(item, "cc", json_object_new_int(static_cast<int>(event.cc)));
                json_object_object_add(item, "value", json_object_new_int(static_cast<int>(event.value)));
                json_object_array_add(pedals, item);
            }
            json_object_object_add(result.get(), "pedals", pedals);
        } else if (name == "keys") {
            auto* keys = json_object_new_array();
            for (const auto& event : engine_.active_notes()) {
                auto* item = json_object_new_object();
                json_object_object_add(item, "key", json_object_new_int(static_cast<int>(event.key)));
                json_object_object_add(item, "velocity",
                                       json_object_new_int(static_cast<int>(event.velocity)));
                json_object_array_add(keys, item);
            }
            json_object_object_add(result.get(), "keys", keys);
        } else if (name == "controls") {
            auto* reset = member(request, "reset");
            if (reset && json_object_get_boolean(reset))
                controls_cursor_ = engine_.control_count();
            const auto events = engine_.controls_since(controls_cursor_);
            auto* controls = json_object_new_array();
            for (const auto& event : events) {
                auto* item = json_object_new_object();
                json_object_object_add(item, "code", json_object_new_int64(static_cast<std::int64_t>(event.code)));
                json_object_object_add(item, "preset", json_object_new_int64(static_cast<std::int64_t>(event.preset)));
                json_object_object_add(item, "time", json_object_new_double(event.time));
                json_object_array_add(controls, item);
            }
            json_object_object_add(result.get(), "controls", controls);
        } else if (name == "play") {
            read_snapshot();
            int kind = parse_kind(member(request, "kind"));
            int id = int_member(request, "id");
            if (!id)
                kind = SelectionNone;
            auto* force_value = member(request, "force");
            const bool force = force_value && json_object_get_boolean(force_value);
            auto* cue_value = member(request, "cue");
            const bool cue_on_switch = !cue_value || json_object_get_boolean(cue_value);
            if (busy)
                add_string("error", "Wait for the sound switch to finish.");
            else if (force || kind != active.kind || id != active.id) {
                queue(kind, id, cue_on_switch);
                if (!error_.empty())
                    add_string("error", error_);
            }
            add_bool("ok", !member(result.get(), "error"));
        } else if (name == "cue") {
            read_snapshot();
            const auto requested = string_value(member(request, "sound"));
            int sound = CUE_INFO;
            if (requested == "success") {
                sound = CUE_SUCCESS;
            } else if (requested == "error") {
                sound = CUE_ERROR;
            } else if (!requested.empty() && requested != "info") {
                add_string("error", "Choose a cue type.");
                add_bool("ok", false);
                return result;
            }
            engine_.pending_cue.store(sound, std::memory_order_release);
            add_bool("ok", true);
        } else if (name == "metronome") {
            // Starting or stopping the metronome is deliberately silent.
            auto* toggle = member(request, "toggle");
            auto* enabled = member(request, "enabled");
            if (toggle && json_object_is_type(toggle, json_type_boolean) &&
                json_object_get_boolean(toggle)) {
                const bool before = engine_.metronome_enabled.load(std::memory_order_relaxed);
                engine_.metronome_enabled.store(!before, std::memory_order_release);
            } else if (enabled && json_object_is_type(enabled, json_type_boolean)) {
                engine_.metronome_enabled.store(json_object_get_boolean(enabled),
                                                std::memory_order_release);
            }
            add_bool("enabled", engine_.metronome_enabled.load(std::memory_order_acquire));
            add_bool("ok", true);
        } else if (name == "track-play") {
            read_snapshot();
            const auto id = string_value(member(request, "id"));
            if (id.empty()) {
                add_string("error", "Choose a track first.");
            } else {
                if (start_track(id))
                    reset_track_queue(id);
                if (!track_error_.empty())
                    add_string("error", track_error_);
            }
            add_bool("ok", !member(result.get(), "error"));
            add_track();
        } else if (name == "track-pause") {
            auto* paused = member(request, "paused");
            if (!is_current(track_session_, track_ready())) {
                add_string("error", "This track changed. Try again.");
            } else if (!paused || !json_object_is_type(paused, json_type_boolean)) {
                add_string("error", "The track pause request was incomplete.");
            } else {
                engine_.tracks.set_paused(json_object_get_boolean(paused));
            }
            add_bool("ok", !member(result.get(), "error"));
            add_track();
        } else if (name == "track-stop") {
            track_session_ = ++session_;
            track_bag_.clear();
            track_history_.clear();
            engine_.tracks.request_stop();
            if (track_loading_.valid())
                track_cancelled_ = true;
            queued_track_id_.clear();
            pending_track_id_.clear();
            track_error_.clear();
            add_bool("ok", true);
            add_track();
        } else if (name == "track-next" || name == "track-previous") {
            read_snapshot();
            if (!advance_track(name == "track-next" ? 1 : -1, false))
                add_string("error", name == "track-next" ? "No next track." : "No previous track.");
            add_bool("ok", !member(result.get(), "error"));
            add_track();
        } else if (name == "track-seek") {
            auto* position = member(request, "position");
            if (!is_current(track_session_, track_ready())) {
                add_string("error", "This track changed. Try again.");
            } else if (!position || (json_object_get_type(position) != json_type_int &&
                              json_object_get_type(position) != json_type_double)) {
                add_string("error", "Choose a position first.");
            } else {
                engine_.tracks.request_seek(json_object_get_double(position));
            }
            add_bool("ok", !member(result.get(), "error"));
            add_track();
        } else if (name == "track-speed") {
            auto* speed = member(request, "speed");
            if (!speed || (json_object_get_type(speed) != json_type_int &&
                           json_object_get_type(speed) != json_type_double)) {
                add_string("error", "Choose a playback speed first.");
            } else {
                const double value = json_object_get_double(speed);
                if (!std::isfinite(value) || value < MinTrackSpeed || value > MaxTrackSpeed) {
                    add_string("error", "Playback speed must be between 0.25x and 4x.");
                } else {
                    engine_.tracks.set_speed(value);
                }
            }
            add_bool("ok", !member(result.get(), "error"));
            add_track();
        } else if (name == "track-marks") {
            auto parse_mark = [&](const char* field, double& value) {
                auto* item = member(request, field);
                if (!item || json_object_is_type(item, json_type_null)) {
                    value = -1;
                    return true;
                }
                if (json_object_get_type(item) != json_type_int &&
                    json_object_get_type(item) != json_type_double)
                    return false;
                value = json_object_get_double(item);
                return std::isfinite(value) && value >= 0;
            };
            double a = -1, b = -1;
            const bool valid = parse_mark("a", a) && parse_mark("b", b);
            const double duration = engine_.tracks.duration();
            if (!valid) {
                add_string("error", "Choose a valid repeat position.");
            } else if (b >= 0 && a < 0) {
                add_string("error", "Set repeat start A before end B.");
            } else if (b >= 0 && b - a < 0.5) {
                add_string("error", "The repeat range must be at least half a second.");
            } else if (duration > 0 && (a > duration || b > duration)) {
                add_string("error", "The repeat range is beyond the end of the track.");
            } else {
                engine_.tracks.set_marks(a, b);
            }
            add_bool("ok", !member(result.get(), "error"));
            add_track();
        } else if (name == "record-start") {
            read_snapshot();
            std::string failure;
            if (!begin_recording(string_value(member(request, "id")), failure))
                add_string("error", failure);
            add_bool("ok", failure.empty());
            add_recorder();
            add_recording_playback();
        } else if (name == "record-stop") {
            if (!record_active_) {
                add_string("error", "No recording is in progress.");
            } else {
                engine_.recorder.request_stop();
            }
            add_bool("ok", !member(result.get(), "error"));
            add_recorder();
            add_recording_playback();
        } else if (name == "record-discard") {
            if (!record_active_) {
                add_string("error", "No recording is in progress.");
            } else if (engine_.recorder.take_ready() || recording_save_.valid()) {
                add_string("error", "The recording is already being saved.");
            } else {
                record_discard_ = true;
                engine_.recorder.request_stop();
            }
            add_bool("ok", !member(result.get(), "error"));
            add_recorder();
            add_recording_playback();
        } else if (name == "record-play") {
            std::string failure;
            auto* selection = member(request, "selection");
            const int kind = parse_kind(member(selection, "kind"));
            const int sound = selection ? int_member(selection, "id") : 0;
            if (!play_recording(string_value(member(request, "id")), kind, sound, failure))
                add_string("error", failure);
            add_bool("ok", failure.empty());
            add_recorder();
            add_recording_playback();
        } else if (name == "record-stop-play") {
            if (is_current(playback_session_, !playback_id_.empty()))
                stop_recording_playback();
            else
                add_string("error", "This recording changed. Try again.");
            add_bool("ok", !member(result.get(), "error"));
            add_recording_playback();
        } else if (name == "recording-pause") {
            auto* paused = member(request, "paused");
            if (playback_id_ == "sound_preview") {
                add_string("error", "A sound preview is playing.");
            } else if (!is_current(playback_session_, recording_ready())) {
                add_string("error", "This recording changed. Try again.");
            } else if (!paused || !json_object_is_type(paused, json_type_boolean)) {
                add_string("error", "The recording pause request was incomplete.");
            } else {
                engine_.recording_player.set_paused(json_object_get_boolean(paused));
            }
            add_bool("ok", !member(result.get(), "error"));
            add_recording_playback();
        } else if (name == "recording-seek") {
            auto* position = member(request, "position");
            if (playback_id_ == "sound_preview") {
                add_string("error", "A sound preview is playing.");
            } else if (!is_current(playback_session_, recording_ready())) {
                add_string("error", "This recording changed. Try again.");
            } else if (!position || (json_object_get_type(position) != json_type_int &&
                              json_object_get_type(position) != json_type_double) ||
                !std::isfinite(json_object_get_double(position)) ||
                json_object_get_double(position) < 0) {
                add_string("error", "Choose a position first.");
            } else {
                engine_.recording_player.request_seek(json_object_get_double(position));
            }
            add_bool("ok", !member(result.get(), "error"));
            add_recording_playback();
        } else if (name == "recording-next" || name == "recording-previous") {
            read_snapshot();
            if (playback_id_ == "sound_preview") {
                add_string("error", "A sound preview is playing.");
            } else if (!advance_recording(name == "recording-next" ? 1 : -1, false))
                add_string("error", name == "recording-next" ? "No next recording." : "No previous recording.");
            add_bool("ok", !member(result.get(), "error"));
            add_recorder();
            add_recording_playback();
        } else if (name == "recording-marks") {
            auto parse_mark = [&](const char* field, double& value) {
                auto* item = member(request, field);
                if (!item || json_object_is_type(item, json_type_null)) {
                    value = -1;
                    return true;
                }
                if (json_object_get_type(item) != json_type_int &&
                    json_object_get_type(item) != json_type_double)
                    return false;
                value = json_object_get_double(item);
                return std::isfinite(value) && value >= 0;
            };
            double a = -1, b = -1;
            const bool valid = parse_mark("a", a) && parse_mark("b", b);
            const double duration = engine_.recording_player.duration();
            if (playback_id_ == "sound_preview") {
                add_string("error", "A sound preview is playing.");
            } else if (!is_current(playback_session_, recording_ready())) {
                add_string("error", "This recording changed. Try again.");
            } else if (!valid) {
                add_string("error", "Choose a valid preview position.");
            } else if (b >= 0 && a < 0) {
                add_string("error", "Set the start before the end.");
            } else if (b >= 0 && b - a < 0.1 - 1e-6) {
                add_string("error", "The preview range must be at least 0.1 seconds.");
            } else if (duration > 0 && (a > duration || b > duration)) {
                add_string("error", "The preview range is beyond the end of the recording.");
            } else {
                engine_.recording_player.set_marks(a, b);
            }
            add_bool("ok", !member(result.get(), "error"));
            add_recording_playback();
        } else if (name == "sound-preview") {
            std::string failure;
            if (!play_sound_preview(request, failure))
                add_string("error", failure);
            add_bool("ok", failure.empty());
            if (failure.empty())
                add_string("session", std::to_string(playback_session_));
            add_sound_preview();
        } else if (name == "sound-preview-stop") {
            if (playback_id_ != "sound_preview" || !is_current(playback_session_, true)) {
                add_string("error", "This preview has ended. Try again.");
            } else {
                stop_recording_playback();
            }
            add_bool("ok", !member(result.get(), "error"));
            add_sound_preview();
        } else if (name == "auto-record-play") {
            std::string failure;
            if (!play_auto_record(failure))
                add_string("error", failure);
            add_bool("ok", failure.empty());
            add_recorder();
            add_recording_playback();
        } else if (name == "auto-record-save") {
            std::string failure;
            const auto id = string_value(member(request, "id"));
            if (!save_auto_record(id, failure))
                add_string("error", failure);
            add_bool("ok", failure.empty());
            if (failure.empty())
                add_string("id", id);
            add_recorder();
        } else if (name == "auto-record-peaks") {
            const bool ready = is_current(playback_session_, recording_ready()) &&
                playback_id_ == "auto_record" && !preview_peaks_.empty();
            if (ready) {
                auto* rows = json_object_new_array_ext(static_cast<int>(preview_peaks_.size()));
                for (const auto peak : preview_peaks_)
                    json_object_array_add(rows, json_object_new_int(peak));
                json_object_object_add(result.get(), "peaks", rows);
                json_object_object_add(result.get(), "per_second",
                    json_object_new_double((preview_peaks_.size() - 1) / preview_duration_));
                json_object_object_add(result.get(), "duration", json_object_new_double(preview_duration_));
            } else {
                add_string("error", "The Auto-record preview is not ready.");
            }
            add_bool("ok", ready);
        } else if (name == "auto-record-events") {
            std::string failure;
            const auto events = auto_record_snapshot(failure);
            if (events.empty()) {
                add_string("error", failure);
            } else {
                const auto base = events.front().frame;
                auto* rows = json_object_new_array();
                for (const auto& event : events) {
                    auto* row = json_object_new_array();
                    json_object_array_add(
                        row, json_object_new_double(
                                 static_cast<double>(event.frame - base) / engine_.rate));
                    json_object_array_add(row, json_object_new_int(event.status));
                    json_object_array_add(row, json_object_new_int(event.data1));
                    json_object_array_add(row, json_object_new_int(event.data2));
                    json_object_array_add(rows, row);
                }
                json_object_object_add(result.get(), "events", rows);
                json_object_object_add(
                    result.get(), "duration",
                    json_object_new_double(
                        static_cast<double>(events.back().frame - base) / engine_.rate));
            }
            add_bool("ok", failure.empty());
        } else if (name == "panic") {
            engine_.reset_midi.store(true, std::memory_order_release);
            engine_.pending_cue.store(CUE_INFO, std::memory_order_release);
            playback_cancelled_ = true;
            engine_.recording_player.request_stop();
            engine_.recording_release.store(true, std::memory_order_release);
            playback_id_.clear();
            playback_error_.clear();
            preview_error_.clear();
            add_bool("ok", true);
        } else {
            add_bool("ok", false);
            add_string("error", "Unknown request.");
        }
        return result;
    }

    jack_client_t* client_;
    fs::path snapshot_, samples_, tracks_, recordings_;
    Engine engine_;
    ControlSocket socket_;
    Json config_{nullptr, close_json};
    std::optional<std::array<std::uint64_t, 3>> last_snapshot_;
    std::optional<AudioSettings> pending_settings_;
    std::future<std::unique_ptr<Performance>> loading_;
    bool load_cue_on_error_{true};
    std::future<std::unique_ptr<TrackStream>> track_loading_;
    std::future<std::string> recording_save_;
    std::future<PlaybackLoad> playback_loading_;
    RecordingMeta record_meta_;
    std::string record_id_, record_error_, playback_id_, playback_error_, preview_error_;
    bool record_active_{false}, record_discard_{false};
    std::uint64_t session_ = static_cast<std::uint64_t>(
        std::chrono::steady_clock::now().time_since_epoch().count());
    std::uint64_t track_session_{}, track_stream_session_{}, playback_session_{}, preview_session_{};
    std::vector<unsigned char> preview_peaks_;
    double preview_duration_{};
    bool playback_cancelled_{false};
    int pending_kind_{SelectionNone}, pending_id_{};
    int track_loop_{TrackLoopOff};
    bool track_shuffle_{false};
    std::vector<std::string> track_order_;
    std::unordered_map<std::string, std::string> track_items_;
    std::vector<std::string> track_bag_, track_history_;
    std::mt19937 track_random_{std::random_device{}()};
    std::string active_track_id_, pending_track_id_, queued_track_id_;
    std::string track_error_;
    int recording_loop_{RecordingLoopOff};
    std::vector<std::string> recording_order_;
    std::unordered_map<std::string, RecordingItem> recording_items_;
    bool track_cancelled_{false};
    unsigned polyphony_{64};
    std::uint64_t notes_cursor_{};
    std::uint64_t pedals_cursor_{};
    std::uint64_t controls_cursor_{};
    std::string error_, input_port_, input_label_;
    std::vector<MidiPort> inputs_;
    std::chrono::steady_clock::time_point next_ports_{};
};

static int dump_output_capabilities(const char* device) {
    const auto check = [](int result) {
        if (result < 0)
            throw std::runtime_error(snd_strerror(result));
    };
    snd_pcm_t* handle = nullptr;
    check(snd_pcm_open(&handle, device, SND_PCM_STREAM_PLAYBACK, SND_PCM_NONBLOCK));
    const std::unique_ptr<snd_pcm_t, decltype(&snd_pcm_close)> pcm(handle, snd_pcm_close);

    // Refine the capabilities without configuring or starting the stream.
    snd_pcm_hw_params_t* params;
    snd_pcm_hw_params_alloca(&params);
    check(snd_pcm_hw_params_any(pcm.get(), params));

    snd_output_t* stream = nullptr;
    check(snd_output_stdio_attach(&stream, stdout, 0));
    const std::unique_ptr<snd_output_t, decltype(&snd_output_close)> output(stream, snd_output_close);
    check(snd_pcm_hw_params_dump(params, output.get()));
    return 0;
}

int main(int argc, char** argv) {
    try {
        if (argc == 3 && std::string_view(argv[1]) == "--output-capabilities")
            return dump_output_capabilities(argv[2]);
        if (argc == 3 && std::string(argv[1]) == "--track-info") {
            TrackInfo info;
            std::string error;
            if (!read_track_info(argv[2], info, error)) {
                std::cerr << "PianoBox engine: " << error << '\n';
                return 1;
            }
            Json result(json_object_new_object(), close_json);
            json_object_object_add(result.get(), "ok", json_object_new_boolean(true));
            json_object_object_add(result.get(), "frames", json_object_new_int64(info.frames));
            json_object_object_add(result.get(), "rate", json_object_new_int(info.rate));
            json_object_object_add(result.get(), "channels", json_object_new_int(info.channels));
            json_object_object_add(result.get(), "duration",
                                   json_object_new_double(
                                       static_cast<double>(info.frames) / info.rate));
            const auto extension = track_extension(info);
            json_object_object_add(result.get(), "extension",
                                   json_object_new_string(extension.c_str()));
            std::string peaks;
            if (read_track_peaks(argv[2], TrackPeaksPerSecond, peaks, error)) {
                json_object_object_add(result.get(), "peaks",
                                       json_object_new_string(peaks.c_str()));
                json_object_object_add(result.get(), "peaks_per_second",
                                       json_object_new_int(TrackPeaksPerSecond));
            }
            std::cout << json_object_to_json_string_ext(result.get(), JSON_C_TO_STRING_PLAIN)
                      << '\n';
            return 0;
        }
        if (argc == 3 && std::string(argv[1]) == "--track-peaks") {
            std::string peaks;
            std::string error;
            if (!read_track_peaks(argv[2], TrackPeaksPerSecond, peaks, error)) {
                std::cerr << "PianoBox engine: " << error << '\n';
                return 1;
            }
            Json result(json_object_new_object(), close_json);
            json_object_object_add(result.get(), "ok", json_object_new_boolean(true));
            json_object_object_add(result.get(), "peaks",
                                   json_object_new_string(peaks.c_str()));
            json_object_object_add(result.get(), "per_second",
                                   json_object_new_int(TrackPeaksPerSecond));
            std::cout << json_object_to_json_string_ext(result.get(), JSON_C_TO_STRING_PLAIN)
                      << '\n';
            return 0;
        }
        if (argc == 5 && std::string(argv[1]) == "--render")
            return render_recording(argv[2], argv[3], argv[4]);
        if (argc == 2 && std::string(argv[1]) == "--check") {
            Limiter limiter(48000);
            auto* synth = sfizz_create_synth();
            if (!synth)
                throw std::runtime_error("Cannot initialize sfizz.");
            sfizz_free(synth);
            return 0;
        }
        if (argc != 4)
            throw std::runtime_error("Usage: pianobox-engine RUNTIME STATE ASSETS");
        std::signal(SIGTERM, [](int) { running = 0; });
        std::signal(SIGINT, [](int) { running = 0; });
        std::atomic<bool> jack_down{false};
        std::unique_ptr<jack_client_t, decltype(&jack_client_close)> client(
            jack_client_open("pianobox-engine", JackNoStartServer, nullptr), jack_client_close);
        if (!client)
            throw std::runtime_error("Cannot connect to the PianoBox JACK server.");
        jack_on_shutdown(client.get(), [](void* flag) { *static_cast<std::atomic<bool>*>(flag) = true; }, &jack_down);
        Controller controller(client.get(), argv[1], argv[2], argv[3], jack_down);
        controller.run();
    } catch (const std::exception& error) {
        std::cerr << "PianoBox engine: " << error.what() << '\n';
        return 1;
    }
    return 0;
}
