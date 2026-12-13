#include "recordings.hpp"

#include "metronome.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <iomanip>
#include <iterator>
#include <limits>
#include <stdexcept>
#include <system_error>

#include <json-c/json.h>

namespace {

constexpr std::size_t MaxEvents = 1'000'000;
constexpr unsigned SnapshotAttempts = 3;

int pedal_index(unsigned cc) {
    if (cc == 64)
        return 0;
    if (cc == 66)
        return 1;
    if (cc == 67)
        return 2;
    return -1;
}

struct ActiveState {
    RecordedNotes keys{};
    std::array<std::array<std::uint8_t, 3>, 16> pedals{};

    bool any() const {
        for (const auto& channel : keys)
            for (const auto& note : channel)
                if (note.pitch >= 0)
                    return true;
        for (const auto& values : pedals)
            for (const auto value : values)
                if (value >= 64)
                    return true;
        return false;
    }

    void apply(const MidiEvent& event) {
        const auto type = event.status & 0xf0;
        const auto channel = event.status & 0x0f;
        if (type == 0x90 && event.data2) {
            keys[channel][event.routing_key()] = {event.data1, event.original_key};
        } else if (type == 0x80 || type == 0x90) {
            keys[channel][event.routing_key()] = {};
        } else if (type == 0xb0) {
            if (event.data1 == 120 || event.data1 == 123) {
                keys[channel].fill({});
            } else if (event.data1 == 121) {
                pedals[channel].fill(0);
            } else if (const int index = pedal_index(event.data1); index >= 0) {
                pedals[channel][index] = event.data2;
            }
        }
    }
};

ActiveState scan_state(const std::vector<MidiEvent>& events) {
    ActiveState state;
    for (const auto& event : events)
        state.apply(event);
    return state;
}

void close_recording_events(std::vector<MidiEvent>& events, std::uint64_t end_frame,
                            std::uint64_t max_frame) {
    if (events.empty())
        return;
    auto state = scan_state(events);
    if (!state.any())
        return;
    end_frame = std::min(max_frame, std::max(end_frame, events.back().frame + 1));
    for (unsigned channel = 0; channel < 16; ++channel) {
        for (const auto& note : state.keys[channel])
            if (note.pitch >= 0)
                events.push_back(note.off(end_frame, channel));
        if (state.pedals[channel][0] >= 64)
            events.push_back({end_frame, static_cast<std::uint8_t>(0xb0 | channel), 64, 0});
        if (state.pedals[channel][1] >= 64)
            events.push_back({end_frame, static_cast<std::uint8_t>(0xb0 | channel), 66, 0});
        if (state.pedals[channel][2] >= 64)
            events.push_back({end_frame, static_cast<std::uint8_t>(0xb0 | channel), 67, 0});
    }
}

} // namespace

Recorder::Recorder(unsigned rate)
    : rate_(rate), ring_(std::make_unique<RingSlot[]>(RingCapacity)),
      take_(std::make_unique<MidiEvent[]>(TakeCapacity)) {}

Recorder::~Recorder() = default;

void Recorder::request_start() {
    start_requested_.store(true, std::memory_order_release);
}

void Recorder::request_stop() {
    stop_requested_.store(true, std::memory_order_release);
}

void Recorder::release_take() {
    take_count_.store(0, std::memory_order_release);
    overrun_.store(false, std::memory_order_release);
    time_limit_reached_.store(false, std::memory_order_release);
    take_ready_.store(false, std::memory_order_release);
}

void Recorder::process_begin(std::uint64_t block_start) {
    if (start_requested_.exchange(false, std::memory_order_acq_rel) && !recording() &&
        !take_ready_.load(std::memory_order_acquire))
        begin(block_start);
    if (stop_requested_.exchange(false, std::memory_order_acq_rel) && recording())
        finalize(block_start);
}

void Recorder::process_end(std::uint64_t block_end) {
    if (recording() && block_end >= deadline_) {
        time_limit_reached_.store(true, std::memory_order_relaxed);
        finalize(deadline_);
    }
}

void Recorder::begin(std::uint64_t frame) {
    start_frame_.store(frame, std::memory_order_release);
    stop_frame_.store(frame, std::memory_order_release);
    take_count_.store(0, std::memory_order_release);
    overrun_.store(false, std::memory_order_release);
    time_limit_reached_.store(false, std::memory_order_relaxed);
    deadline_ = frame + std::uint64_t{MaxRecordingSeconds} * rate_;
    for (auto& keys : take_held_)
        keys.fill({});
    for (auto& pedals : take_pedals_)
        pedals.fill(0);
    recording_.store(true, std::memory_order_release);
}

void Recorder::finalize(std::uint64_t frame) {
    recording_.store(false, std::memory_order_release);
    const auto start = start_frame_.load(std::memory_order_acquire);
    const auto stop = std::clamp(frame, start, deadline_);
    for (unsigned channel = 0; channel < 16; ++channel) {
        for (const auto& note : take_held_[channel])
            if (note.pitch >= 0)
                append_take(note.off(stop, channel));
        for (unsigned index = 0; index < 3; ++index) {
            if (take_pedals_[channel][index] >= 64) {
                const unsigned cc = index == 0 ? 64 : index == 1 ? 66 : 67;
                append_take({stop, static_cast<std::uint8_t>(0xb0 | channel),
                             static_cast<std::uint8_t>(cc), 0});
            }
        }
    }
    stop_frame_.store(stop, std::memory_order_release);
    take_ready_.store(true, std::memory_order_release);
}

void Recorder::append_ring(const MidiEvent& event) {
    const auto index = ring_head_.load(std::memory_order_relaxed);
    auto& slot = ring_[index % RingCapacity];
    const auto packed = std::uint32_t{event.status} | (std::uint32_t{event.data1} << 8) |
        (std::uint32_t{event.data2} << 16) |
        (static_cast<std::uint32_t>(event.original_key + 1) << 24);
    // Publish the index only after both payload words have been written. The
    // sequentially consistent accesses also let readers detect a concurrent wrap.
    slot.sequence.store(0);
    slot.frame.store(event.frame);
    slot.message.store(packed);
    slot.sequence.store(index + 1);
    ring_head_.store(index + 1, std::memory_order_release);
}

bool Recorder::read_ring(std::uint64_t index, MidiEvent& event) const {
    const auto& slot = ring_[index % RingCapacity];
    if (slot.sequence.load() != index + 1)
        return false;
    const auto frame = slot.frame.load();
    const auto packed = slot.message.load();
    if (slot.sequence.load() != index + 1)
        return false;
    event = {frame, static_cast<std::uint8_t>(packed), static_cast<std::uint8_t>(packed >> 8),
             static_cast<std::uint8_t>(packed >> 16), static_cast<std::int16_t>(static_cast<int>(packed >> 24) - 1)};
    return true;
}

bool Recorder::can_capture(std::uint64_t frame) {
    if (!recording())
        return false;
    if (frame >= deadline_) {
        process_end(frame);
        return false;
    }
    if (take_count_.load(std::memory_order_relaxed) >= TakeCapacity - ClosingEvents) {
        overrun_.store(true, std::memory_order_relaxed);
        finalize(frame);
        return false;
    }
    return true;
}

void Recorder::append_take(const MidiEvent& event) {
    const auto count = take_count_.load(std::memory_order_relaxed);
    take_[count] = event;
    take_count_.store(count + 1, std::memory_order_release);
}

void Recorder::note_on(unsigned channel, unsigned key, unsigned velocity, std::uint64_t frame,
                       int original_key) {
    channel &= 15;
    const MidiEvent event{frame, static_cast<std::uint8_t>(0x90 | channel),
                          static_cast<std::uint8_t>(key & 127),
                          static_cast<std::uint8_t>(velocity & 127),
                          static_cast<std::int16_t>(original_key)};
    const RecordedNote note{event.data1, event.original_key};
    ring_held_[channel][event.routing_key()] = note;
    append_ring(event);
    if (!can_capture(frame))
        return;
    take_held_[channel][event.routing_key()] = note;
    append_take(event);
}

void Recorder::note_off(unsigned channel, unsigned key, unsigned velocity, std::uint64_t frame,
                        int original_key) {
    channel &= 15;
    const unsigned routing_key = original_key >= 0 ? original_key : key & 127;
    auto& ring_note = ring_held_[channel][routing_key];
    if (ring_note.pitch >= 0) {
        append_ring(ring_note.off(frame, channel, velocity & 127));
        ring_note = {};
    }
    auto& take_note = take_held_[channel][routing_key];
    if (take_note.pitch < 0 || !can_capture(frame))
        return;
    append_take(take_note.off(frame, channel, velocity & 127));
    take_note = {};
}

void Recorder::control(unsigned channel, unsigned number, unsigned value, std::uint64_t frame) {
    channel &= 15;
    number &= 127;
    value &= 127;
    if (number == 120 || number == 123)
        ring_held_[channel].fill({});
    const MidiEvent event{frame, static_cast<std::uint8_t>(0xb0 | channel),
                          static_cast<std::uint8_t>(number), static_cast<std::uint8_t>(value)};
    append_ring(event);
    if (!can_capture(frame))
        return;
    if (const int index = pedal_index(number); index >= 0) {
        take_pedals_[channel][index] = event.data2;
    } else if (number == 120 || number == 123) {
        take_held_[channel].fill({});
    } else if (number == 121) {
        take_pedals_[channel].fill(0);
    }
    append_take(event);
}

void Recorder::pitch_bend(unsigned channel, unsigned value, std::uint64_t frame) {
    channel &= 15;
    const auto low = value & 127;
    const auto high = (value >> 7) & 127;
    append_ring({frame, static_cast<std::uint8_t>(0xe0 | channel),
                 static_cast<std::uint8_t>(low), static_cast<std::uint8_t>(high)});
    if (!can_capture(frame))
        return;
    append_take({frame, static_cast<std::uint8_t>(0xe0 | channel),
                 static_cast<std::uint8_t>(low), static_cast<std::uint8_t>(high)});
}

void Recorder::channel_aftertouch(unsigned channel, unsigned value, std::uint64_t frame) {
    channel &= 15;
    append_ring({frame, static_cast<std::uint8_t>(0xd0 | channel),
                 static_cast<std::uint8_t>(value & 127), 0});
    if (!can_capture(frame))
        return;
    append_take({frame, static_cast<std::uint8_t>(0xd0 | channel),
                 static_cast<std::uint8_t>(value & 127), 0});
}

void Recorder::poly_aftertouch(unsigned channel, unsigned key, unsigned value,
                               std::uint64_t frame, int original_key) {
    const MidiEvent event{frame, static_cast<std::uint8_t>(0xa0 | (channel & 15)),
                          static_cast<std::uint8_t>(key & 127),
                          static_cast<std::uint8_t>(value & 127),
                          static_cast<std::int16_t>(original_key)};
    append_ring(event);
    if (!can_capture(frame))
        return;
    append_take(event);
}

double Recorder::duration(std::uint64_t now) const {
    if (recording())
        return std::min<double>(MaxRecordingSeconds,
                                static_cast<double>(now > start_frame() ? now - start_frame() : 0) / rate_);
    if (take_ready())
        return static_cast<double>(stop_frame() > start_frame()
                                       ? stop_frame() - start_frame() : 0) / rate_;
    return 0;
}

std::optional<Recorder::RingWindow> Recorder::ring_window(std::uint64_t span) const {
    const auto head = ring_head_.load(std::memory_order_acquire);
    if (!head)
        return std::nullopt;
    MidiEvent latest;
    if (!read_ring(head - 1, latest))
        return std::nullopt;

    const auto cutoff = latest.frame > span ? latest.frame - span : 0;
    auto first = head - std::min<std::uint64_t>(head, RingCapacity);
    auto last = head - 1;
    // Events are ordered by audio frame. Status only needs the window bounds.
    while (first < last) {
        const auto middle = first + (last - first) / 2;
        MidiEvent event;
        if (!read_ring(middle, event))
            return std::nullopt;
        if (event.frame < cutoff)
            first = middle + 1;
        else
            last = middle;
    }
    MidiEvent earliest;
    if (!read_ring(first, earliest))
        return std::nullopt;
    return RingWindow{first, head, earliest.frame, latest.frame};
}

std::pair<unsigned, double> Recorder::auto_record_info() const {
    for (unsigned attempt = 0; attempt < SnapshotAttempts; ++attempt) {
        if (const auto window = ring_window(std::uint64_t{AutoRecordSeconds} * rate_))
            return {static_cast<unsigned>(window->head - window->first),
                    static_cast<double>(window->last_frame - window->first_frame) / rate_};
    }
    return {0, 0.0};
}

std::vector<MidiEvent> Recorder::auto_record_window(double seconds, std::uint64_t now) const {
    if (seconds <= 0)
        return {};
    const auto span = static_cast<std::uint64_t>(std::llround(seconds * rate_));
    std::vector<MidiEvent> events;
    for (unsigned attempt = 0; attempt < SnapshotAttempts; ++attempt) {
        const auto window = ring_window(span);
        if (!window)
            continue;
        events.clear();
        events.reserve(window->head - window->first);
        for (auto index = window->first; index < window->head; ++index) {
            MidiEvent event;
            if (!read_ring(index, event))
                break;
            events.push_back(event);
        }
        if (events.size() != window->head - window->first)
            continue;
        const auto base = events.front().frame;
        // A held note or pedal is closed at the end of the capture window, not
        // at the later moment the user saves, so a stuck note cannot stretch
        // Auto-record past its promised span.
        const auto window_end = base + span;
        close_recording_events(events, std::min(now, window_end), window_end);
        for (auto& event : events)
            event.frame -= base;
        return events;
    }
    return {};
}

RecordingPlayer::RecordingPlayer(unsigned rate) : rate_(rate) {}

RecordingPlayer::~RecordingPlayer() {
    delete playback_;
    delete ready_.exchange(nullptr);
    delete retired.exchange(nullptr);
}

void RecordingPlayer::MidiState::apply(const MidiEvent& event, std::size_t index) {
    const auto entry = static_cast<std::uint32_t>(index + 1);
    const auto channel = event.status & 15;
    auto& keys = notes[channel];
    switch (event.status & 0xf0) {
    case 0x80:
        keys[event.routing_key()] = {};
        break;
    case 0x90:
        keys[event.routing_key()] = {event.data2 ? entry : 0, 0};
        break;
    case 0xa0: {
        auto& note = keys[event.routing_key()];
        if (note.on)
            note.pressure = entry;
        break;
    }
    case 0xb0:
        if (const int pedal = pedal_index(event.data1); pedal >= 0) {
            pedals[channel][pedal] = entry;
        } else if (event.data1 == 120 || event.data1 == 123) {
            keys.fill({});
        } else if (event.data1 == 121) {
            pedals[channel].fill(0);
            controls.fill(0);
            bend = 0;
        } else if (event.data1 < controls.size()) {
            controls[event.data1] = entry;
        }
        break;
    case 0xd0:
        pressure = entry;
        break;
    case 0xe0:
        bend = entry;
        break;
    }
}

std::unique_ptr<RecordingPlayer::Playback> RecordingPlayer::prepare(
        std::unique_ptr<RecordingBuffer> buffer) {
    auto playback = std::make_unique<Playback>();
    playback->checkpoints.reserve(buffer->events.size() / CheckpointInterval + 1);
    MidiState state;
    playback->checkpoints.push_back(state);
    for (std::size_t index = 0; index < buffer->events.size(); ++index) {
        state.apply(buffer->events[index], index);
        if ((index + 1) % CheckpointInterval == 0)
            playback->checkpoints.push_back(state);
    }
    playback->buffer = std::move(buffer);
    return playback;
}

void RecordingPlayer::publish(std::unique_ptr<Playback> playback) {
    delete ready_.exchange(playback.release(), std::memory_order_acq_rel);
}

void RecordingPlayer::request_stop() {
    stop_requested_.store(true, std::memory_order_release);
    restart_request_.store(-1, std::memory_order_release);
    finish_pending_.store(false, std::memory_order_release);
    clear_marks();
}

void RecordingPlayer::request_restart(bool preserve_paused) {
    clear_marks();
    restart_request_.store(preserve_paused ? 1 : 0, std::memory_order_release);
}

bool RecordingPlayer::consume_finished() {
    return finish_pending_.exchange(false, std::memory_order_acq_rel);
}

void RecordingPlayer::set_paused(bool paused) {
    pause_request_.store(paused ? 1 : 0, std::memory_order_release);
}

void RecordingPlayer::request_seek(double seconds) {
    if (!std::isfinite(seconds) || seconds < 0)
        return;
    const auto target = std::min<double>(seconds, MaxRecordingSeconds);
    seek_request_.store(static_cast<std::int64_t>(std::llround(target * rate_)),
                        std::memory_order_release);
}

void RecordingPlayer::set_marks(double a, double b) {
    auto frame = [&](double seconds) {
        if (!std::isfinite(seconds) || seconds < 0)
            return std::int64_t{-1};
        return static_cast<std::int64_t>(std::llround(
            std::min<double>(seconds, MaxRecordingSeconds) * rate_));
    };
    mark_a_.store(frame(a), std::memory_order_release);
    mark_b_.store(frame(b), std::memory_order_release);
}

void RecordingPlayer::clear_marks() {
    mark_a_.store(-1, std::memory_order_release);
    mark_b_.store(-1, std::memory_order_release);
}

RecordingPlayer::Change RecordingPlayer::begin_block() {
    if (auto* next = ready_.exchange(nullptr, std::memory_order_acq_rel)) {
        if (playback_)
            retired.store(playback_, std::memory_order_release);
        playback_ = next;
        buffer_ = next->buffer.get();
        cursor_ = 0;
        index_ = 0;
        stop_requested_.store(false, std::memory_order_release);
        playing_.store(true, std::memory_order_release);
        paused_.store(false, std::memory_order_release);
        finished_.store(false, std::memory_order_release);
        finish_pending_.store(false, std::memory_order_release);
        pause_request_.store(-1, std::memory_order_release);
        seek_request_.store(-1, std::memory_order_release);
        position_.store(0, std::memory_order_release);
        duration_.store(buffer_->frames, std::memory_order_release);
        session_.store(next->session, std::memory_order_release);
        return Change::Started;
    }
    if (!buffer_)
        return Change::None;
    if (stop_requested_.exchange(false, std::memory_order_acq_rel)) {
        playing_.store(false, std::memory_order_release);
        paused_.store(false, std::memory_order_release);
        finished_.store(false, std::memory_order_release);
        finish_pending_.store(false, std::memory_order_release);
        pause_request_.store(-1, std::memory_order_release);
        seek_request_.store(-1, std::memory_order_release);
        cursor_ = 0;
        index_ = 0;
        position_.store(0, std::memory_order_release);
        return Change::Stopped;
    }

    auto seek_to = [&](std::uint64_t frame) {
        cursor_ = std::min(frame, buffer_->frames);
        const auto event = std::lower_bound(
            buffer_->events.begin(), buffer_->events.end(), cursor_,
            [](const MidiEvent& item, std::uint64_t frame) { return item.frame < frame; });
        index_ = static_cast<std::size_t>(event - buffer_->events.begin());
        position_.store(cursor_, std::memory_order_release);
    };
    const auto restart = restart_request_.exchange(-1, std::memory_order_acq_rel);
    bool repositioned = false;
    if (restart >= 0) {
        cursor_ = 0;
        index_ = 0;
        position_.store(0, std::memory_order_release);
        finished_.store(false, std::memory_order_release);
        finish_pending_.store(false, std::memory_order_release);
        playing_.store(true, std::memory_order_release);
        if (restart == 0)
            pause_request_.store(0, std::memory_order_release);
        repositioned = true;
    }
    const auto requested = seek_request_.exchange(-1, std::memory_order_acq_rel);
    if (requested >= 0) {
        seek_to(static_cast<std::uint64_t>(requested));
        repositioned = true;
    }

    const auto mark_a = mark_a_.load(std::memory_order_acquire);
    const auto mark_b = mark_b_.load(std::memory_order_acquire);
    bool looping = false;
    std::uint64_t loop_start = 0, loop_end = 0;
    if (mark_a >= 0 && mark_b > mark_a &&
        static_cast<std::uint64_t>(mark_a) < buffer_->frames) {
        loop_start = static_cast<std::uint64_t>(mark_a);
        loop_end = std::min<std::uint64_t>(static_cast<std::uint64_t>(mark_b), buffer_->frames);
        looping = loop_start < loop_end;
    }
    if (looping && (cursor_ < loop_start || cursor_ >= loop_end)) {
        seek_to(loop_start);
        repositioned = true;
    }

    const auto pause = pause_request_.exchange(-1, std::memory_order_acq_rel);
    if (!playing_.load(std::memory_order_acquire))
        return Change::None;
    const bool was_paused = paused_.load(std::memory_order_acquire);
    const bool paused = pause < 0 ? was_paused : pause != 0;
    paused_.store(paused, std::memory_order_release);
    if (paused)
        return was_paused ? Change::None : Change::Paused;
    if (!repositioned && !was_paused)
        return Change::None;
    if (!looping && cursor_ == buffer_->frames) {
        playing_.store(false, std::memory_order_release);
        finished_.store(true, std::memory_order_release);
        finish_pending_.store(true, std::memory_order_release);
        return Change::Finished;
    }
    return Change::Repositioned;
}

bool RecordingPlayer::peek(unsigned frames, MidiEvent& event, unsigned& offset) const {
    if (!buffer_ || !playing_.load(std::memory_order_acquire) ||
        paused_.load(std::memory_order_acquire) || index_ == buffer_->events.size())
        return false;
    const auto& next = buffer_->events[index_];
    const auto mark_a = mark_a_.load(std::memory_order_acquire);
    const auto mark_b = mark_b_.load(std::memory_order_acquire);
    if (mark_a >= 0 && mark_b > mark_a) {
        const auto limit = std::min<std::uint64_t>(
            static_cast<std::uint64_t>(mark_b), buffer_->frames);
        if (next.frame >= limit)
            return false;
    }
    if (next.frame >= cursor_ + frames)
        return false;
    event = next;
    offset = static_cast<unsigned>(next.frame - cursor_);
    return true;
}

void RecordingPlayer::advance() {
    ++index_;
}

void RecordingPlayer::end_block(unsigned frames) {
    if (!playing_.load(std::memory_order_acquire) || paused_.load(std::memory_order_acquire))
        return;
    cursor_ = std::min(cursor_ + frames, buffer_->frames);
    position_.store(cursor_, std::memory_order_release);
    const auto mark_a = mark_a_.load(std::memory_order_acquire);
    const auto mark_b = mark_b_.load(std::memory_order_acquire);
    const bool looping = mark_a >= 0 && mark_b > mark_a &&
                         static_cast<std::uint64_t>(mark_a) < buffer_->frames;
    if (!looping && index_ == buffer_->events.size() && cursor_ == buffer_->frames) {
        playing_.store(false, std::memory_order_release);
        finished_.store(true, std::memory_order_release);
        finish_pending_.store(true, std::memory_order_release);
    }
}

double RecordingPlayer::position() const {
    return static_cast<double>(position_.load(std::memory_order_acquire)) / rate_;
}

double RecordingPlayer::duration() const {
    return static_cast<double>(duration_.load(std::memory_order_acquire)) / rate_;
}

double RecordingPlayer::mark_a() const {
    const auto value = mark_a_.load(std::memory_order_acquire);
    return value < 0 ? -1.0 : static_cast<double>(value) / rate_;
}

double RecordingPlayer::mark_b() const {
    const auto value = mark_b_.load(std::memory_order_acquire);
    return value < 0 ? -1.0 : static_cast<double>(value) / rate_;
}

bool read_recording(const std::filesystem::path& path, unsigned rate,
                    RecordingBuffer& buffer, std::string& error,
                    RecordingMeta* meta) {
    json_object* document = json_object_from_file(path.c_str());
    if (!document) {
        error = "This recording’s file couldn’t be read.";
        return false;
    }
    std::unique_ptr<json_object, decltype(&json_object_put)> root(document, json_object_put);
    json_object* events = nullptr;
    if (!json_object_object_get_ex(root.get(), "events", &events) ||
        !json_object_is_type(events, json_type_array)) {
        error = "This recording’s file is incomplete.";
        return false;
    }
    auto member = [&](json_object* object, const char* name) -> json_object* {
        json_object* value = nullptr;
        return object && json_object_object_get_ex(object, name, &value) ? value : nullptr;
    };
    if (meta) {
        *meta = RecordingMeta{};
        meta->rate = rate;
        auto* bpm = member(root.get(), "bpm");
        if (bpm && json_object_is_type(bpm, json_type_int))
            meta->bpm = static_cast<unsigned>(std::clamp(json_object_get_int(bpm), 30, 500));
        auto* beats = member(root.get(), "beats");
        if (beats && json_object_is_type(beats, json_type_int))
            meta->beats = static_cast<unsigned>(std::clamp(
                json_object_get_int(beats),
                static_cast<int>(METRONOME_BEATS_MIN), static_cast<int>(METRONOME_BEATS_MAX)));
        auto* auto_record = member(root.get(), "auto_record");
        meta->auto_record = auto_record && json_object_get_boolean(auto_record);
        auto* created = member(root.get(), "created");
        if (created && json_object_is_type(created, json_type_int))
            meta->created = json_object_get_int64(created);
        if (auto* selection = member(root.get(), "selection");
            selection && json_object_is_type(selection, json_type_object)) {
            if (auto* kind = member(selection, "kind");
                kind && json_object_is_type(kind, json_type_string)) {
                const auto name = std::string(json_object_get_string(kind));
                if (name == "instrument" || name == "preset")
                    meta->selection_kind = name;
            }
            if (auto* identifier = member(selection, "id");
                identifier && json_object_is_type(identifier, json_type_int))
                meta->selection_id = json_object_get_int(identifier);
        }
    }
    const auto count = json_object_array_length(events);
    if (!count) {
        error = "This recording is empty.";
        return false;
    }
    if (count > MaxEvents) {
        error = "The recording is too large.";
        return false;
    }
    std::vector<MidiEvent> parsed;
    parsed.reserve(static_cast<std::size_t>(count));
    for (std::size_t index = 0; index < count; ++index) {
        json_object* item = json_object_array_get_idx(events, index);
        if (!item || !json_object_is_type(item, json_type_array) ||
            json_object_array_length(item) < 4) {
            error = "The recording contains an invalid event.";
            return false;
        }
        json_object* time = json_object_array_get_idx(item, 0);
        json_object* status = json_object_array_get_idx(item, 1);
        json_object* first = json_object_array_get_idx(item, 2);
        json_object* second = json_object_array_get_idx(item, 3);
        if ((!json_object_is_type(time, json_type_double) &&
             !json_object_is_type(time, json_type_int)) ||
            !json_object_is_type(status, json_type_int) ||
            !json_object_is_type(first, json_type_int) ||
            !json_object_is_type(second, json_type_int)) {
            error = "The recording contains an invalid event.";
            return false;
        }
        const double seconds = json_object_get_double(time);
        const int value = json_object_get_int(status);
        const int data1 = json_object_get_int(first);
        const int data2 = json_object_get_int(second);
        if (!std::isfinite(seconds) || seconds < 0 ||
            seconds > MaxRecordingSeconds ||
            value < 0x80 || value > 0xef || data1 < 0 || data1 > 127 ||
            data2 < 0 || data2 > 127) {
            error = "The recording contains an invalid event.";
            return false;
        }
        int original_key = -1;
        if (json_object_array_length(item) >= 5) {
            auto* key = json_object_array_get_idx(item, 4);
            const int type = value & 0xf0;
            original_key = json_object_get_int(key);
            if ((type != 0x80 && type != 0x90 && type != 0xa0) ||
                !json_object_is_type(key, json_type_int) || original_key < 0 || original_key > 127) {
                error = "The recording contains an invalid original key.";
                return false;
            }
        }
        const auto frame = static_cast<std::uint64_t>(std::llround(seconds * rate));
        parsed.push_back({frame, static_cast<std::uint8_t>(value),
                          static_cast<std::uint8_t>(data1), static_cast<std::uint8_t>(data2),
                          static_cast<std::int16_t>(original_key)});
    }
    std::stable_sort(parsed.begin(), parsed.end(),
                     [](const MidiEvent& left, const MidiEvent& right) {
                         return left.frame < right.frame;
                     });
    close_recording_events(parsed, parsed.back().frame, std::uint64_t{MaxRecordingSeconds} * rate);
    buffer.events = std::move(parsed);
    buffer.frames = buffer.events.back().frame;
    if (!buffer.frames)
        buffer.frames = 1;
    return true;
}

bool write_recording(const std::filesystem::path& path, const MidiEvent* events,
                     std::size_t count, std::uint64_t base_frame,
                     const RecordingMeta& meta, std::string& error) {
    if (!events || !count) {
        error = "There is nothing to save.";
        return false;
    }
    std::error_code failure;
    std::filesystem::create_directories(path.parent_path(), failure);
    if (failure) {
        error = "The recording directory could not be created.";
        return false;
    }
    const auto temporary = path.parent_path() / (path.filename().string() + ".part");
    std::ofstream out(temporary, std::ios::binary | std::ios::trunc);
    if (!out) {
        error = "The recording file could not be opened.";
        return false;
    }
    out << "{\"version\":1,\"rate\":" << meta.rate << ",\"bpm\":" << meta.bpm
        << ",\"beats\":" << meta.beats << ",\"created\":" << meta.created
        << ",\"auto_record\":" << (meta.auto_record ? "true" : "false")
        << ",\"selection\":{\"kind\":\"" << meta.selection_kind
        << "\",\"id\":" << meta.selection_id << "},\"events\":[";
    out << std::fixed << std::setprecision(6);
    for (std::size_t index = 0; index < count; ++index) {
        const auto& event = events[index];
        const auto frame = event.frame > base_frame ? event.frame - base_frame : 0;
        const double seconds = static_cast<double>(frame) / meta.rate;
        if (index)
            out << ',';
        out << '[' << seconds << ',' << static_cast<int>(event.status) << ','
            << static_cast<int>(event.data1) << ',' << static_cast<int>(event.data2);
        if (event.original_key >= 0)
            out << ',' << event.original_key;
        out << ']';
    }
    out << "]}\n";
    out.close();
    if (!out) {
        std::filesystem::remove(temporary, failure);
        error = "The recording file could not be written.";
        return false;
    }
    std::filesystem::rename(temporary, path, failure);
    if (failure) {
        std::filesystem::remove(temporary, failure);
        error = "The recording file could not be stored.";
        return false;
    }
    return true;
}
