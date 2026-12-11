#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <array>
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include <filesystem>

inline constexpr unsigned MaxRecordingSeconds = 3 * 60 * 60;
inline constexpr unsigned AutoRecordSeconds = 2 * 60;

struct MidiEvent {
    std::uint64_t frame{};
    std::uint8_t status{};
    std::uint8_t data1{};
    std::uint8_t data2{};
    std::int16_t original_key{-1};

    unsigned routing_key() const { return original_key >= 0 ? original_key : data1; }
};

struct RecordedNote {
    std::int16_t pitch{-1};
    std::int16_t original_key{-1};

    MidiEvent off(std::uint64_t frame, unsigned channel, unsigned velocity = 0) const {
        return {frame, static_cast<std::uint8_t>(0x80 | channel),
                static_cast<std::uint8_t>(pitch), static_cast<std::uint8_t>(velocity),
                original_key};
    }
};

using RecordedNotes = std::array<std::array<RecordedNote, 128>, 16>;

struct RecordingBuffer {
    std::vector<MidiEvent> events; // frames relative to the start of the take
    std::uint64_t frames{};
};

struct RecordingMeta {
    unsigned rate{48000};
    unsigned bpm{120};
    unsigned beats{4};
    std::string selection_kind;
    int selection_id{};
    std::int64_t created{};
    bool auto_record{};
};

// Always-on auto-record capture plus an explicit take recorder. The audio
// thread owns every mutating call; the controller only reads a completed take
// or snapshots the rolling window.
class Recorder {
public:
    explicit Recorder(unsigned rate);
    ~Recorder();

    Recorder(const Recorder&) = delete;
    Recorder& operator=(const Recorder&) = delete;

    void request_start();
    void request_stop();
    void release_take();
    void process_begin(std::uint64_t block_start);
    void process_end(std::uint64_t block_end);

    void note_on(unsigned channel, unsigned key, unsigned velocity, std::uint64_t frame, int original_key = -1);
    void note_off(unsigned channel, unsigned key, unsigned velocity, std::uint64_t frame, int original_key = -1);
    void control(unsigned channel, unsigned number, unsigned value, std::uint64_t frame);
    void pitch_bend(unsigned channel, unsigned value, std::uint64_t frame);
    void channel_aftertouch(unsigned channel, unsigned value, std::uint64_t frame);
    void poly_aftertouch(unsigned channel, unsigned key, unsigned value, std::uint64_t frame,
                         int original_key = -1);

    bool recording() const { return recording_.load(std::memory_order_acquire); }
    bool take_ready() const { return take_ready_.load(std::memory_order_acquire); }
    bool overrun() const { return overrun_.load(std::memory_order_acquire); }
    bool time_limit_reached() const { return time_limit_reached_.load(std::memory_order_acquire); }
    std::uint64_t start_frame() const { return start_frame_.load(std::memory_order_acquire); }
    std::uint64_t stop_frame() const { return stop_frame_.load(std::memory_order_acquire); }
    std::uint64_t take_count() const { return take_count_.load(std::memory_order_acquire); }
    const MidiEvent* take_events() const { return take_.get(); }

    double duration(std::uint64_t now) const;
    std::pair<unsigned, double> auto_record_info() const;
    std::vector<MidiEvent> auto_record_window(double seconds, std::uint64_t now) const;

private:
    static constexpr std::size_t RingCapacity = 524288;
    static constexpr std::size_t TakeCapacity = 1'000'000;
    // Leave space for each channel's note and pedal releases, plus pitch-bend
    // resets the Hub may append when trimming the saved take.
    static constexpr std::size_t ClosingEvents = 16 * (128 + 3 + 1);

    struct RingSlot {
        static_assert(std::atomic<std::uint64_t>::is_always_lock_free);
        static_assert(std::atomic<std::uint32_t>::is_always_lock_free);
        std::atomic<std::uint64_t> sequence{0};
        std::atomic<std::uint64_t> frame{0};
        std::atomic<std::uint32_t> message{0};
    };

    struct RingWindow {
        std::uint64_t first, head;
        std::uint64_t first_frame, last_frame;
    };

    void append_ring(const MidiEvent& event);
    bool read_ring(std::uint64_t index, MidiEvent& event) const;
    std::optional<RingWindow> ring_window(std::uint64_t span) const;
    bool can_capture(std::uint64_t frame);
    void append_take(const MidiEvent& event);
    void begin(std::uint64_t frame);
    void finalize(std::uint64_t frame);

    unsigned rate_;
    std::unique_ptr<RingSlot[]> ring_;
    std::unique_ptr<MidiEvent[]> take_;
    std::atomic<std::uint64_t> ring_head_{0};
    std::atomic<bool> start_requested_{false};
    std::atomic<bool> stop_requested_{false};
    std::atomic<bool> recording_{false};
    std::atomic<bool> take_ready_{false};
    std::atomic<bool> overrun_{false};
    std::atomic<bool> time_limit_reached_{false};
    std::atomic<std::uint64_t> start_frame_{0};
    std::atomic<std::uint64_t> stop_frame_{0};
    std::atomic<std::uint64_t> take_count_{0};
    std::uint64_t deadline_{};

    RecordedNotes ring_held_{}, take_held_{};
    std::array<std::array<std::uint8_t, 3>, 16> take_pedals_{};
};

// Schedules events against a take-relative frame cursor. The control thread
// prepares immutable MIDI checkpoints before the audio thread adopts the take.
class RecordingPlayer {
    static constexpr std::size_t CheckpointInterval = 1024;
    struct MidiState {
        struct Note { std::uint32_t on{}, pressure{}; };
        std::array<std::array<Note, 128>, 16> notes{};
        std::array<std::array<std::uint32_t, 3>, 16> pedals{};
        std::array<std::uint32_t, 120> controls{};
        std::uint32_t bend{}, pressure{};
        void apply(const MidiEvent& event, std::size_t index);
    };

public:
    enum class Change { None, Started, Stopped, Paused, Repositioned, Finished };
    struct Playback {
        std::unique_ptr<RecordingBuffer> buffer;
        std::vector<MidiState> checkpoints;
        std::uint64_t session{};
    };

    explicit RecordingPlayer(unsigned rate);
    ~RecordingPlayer();

    RecordingPlayer(const RecordingPlayer&) = delete;
    RecordingPlayer& operator=(const RecordingPlayer&) = delete;

    // Controller thread.
    static std::unique_ptr<Playback> prepare(std::unique_ptr<RecordingBuffer> buffer);
    void publish(std::unique_ptr<Playback> playback);
    void request_stop();
    void request_restart(bool preserve_paused);
    bool consume_finished();
    void set_paused(bool paused);
    void request_seek(double seconds);
    void set_marks(double a, double b);
    void clear_marks();

    // Audio thread.
    Change begin_block();
    bool peek(unsigned frames, MidiEvent& event, unsigned& offset) const;
    void advance();
    void end_block(unsigned frames);

    template<class Send>
    void restore(Send send) const {
        auto state = playback_->checkpoints[index_ / CheckpointInterval];
        for (auto index = index_ / CheckpointInterval * CheckpointInterval; index < index_; ++index)
            state.apply(buffer_->events[index], index);
        auto emit = [&](std::uint32_t entry) {
            if (entry)
                send(buffer_->events[entry - 1]);
        };
        for (auto entry : state.controls)
            emit(entry);
        for (const auto& channel : state.pedals)
            for (auto entry : channel)
                emit(entry);
        emit(state.bend);
        emit(state.pressure);
        for (const auto& channel : state.notes)
            for (const auto& note : channel) {
                emit(note.on);
                emit(note.pressure);
            }
    }

    std::uint64_t session() const { return session_.load(std::memory_order_acquire); }
    bool playing() const { return playing_.load(std::memory_order_acquire); }
    bool paused() const { return paused_.load(std::memory_order_acquire); }
    bool finished() const { return finished_.load(std::memory_order_acquire); }
    double position() const;
    double duration() const;
    double mark_a() const;
    double mark_b() const;

    std::atomic<Playback*> retired{nullptr};

private:
    unsigned rate_;
    Playback* playback_{};
    const RecordingBuffer* buffer_{};
    std::atomic<Playback*> ready_{nullptr};
    std::atomic<std::uint64_t> session_{0};
    std::atomic<bool> stop_requested_{false};
    std::atomic<bool> playing_{false};
    std::atomic<bool> paused_{false};
    std::atomic<bool> finished_{false};
    std::atomic<bool> finish_pending_{false};
    std::atomic<std::int64_t> restart_request_{-1};
    std::atomic<std::int64_t> pause_request_{-1};
    std::atomic<std::int64_t> seek_request_{-1};
    std::atomic<std::int64_t> mark_a_{-1};
    std::atomic<std::int64_t> mark_b_{-1};
    std::atomic<std::uint64_t> position_{0};
    std::atomic<std::uint64_t> duration_{0};
    std::uint64_t cursor_{};
    std::size_t index_{};
};

bool read_recording(const std::filesystem::path& path, unsigned rate,
                    RecordingBuffer& buffer, std::string& error,
                    RecordingMeta* meta = nullptr);
bool write_recording(const std::filesystem::path& path, const MidiEvent* events,
                     std::size_t count, std::uint64_t base_frame,
                     const RecordingMeta& meta, std::string& error);
