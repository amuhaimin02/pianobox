#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <string>
#include <thread>
#include <vector>

struct TrackInfo {
    std::int64_t frames{};
    int rate{};
    int channels{};
    int format{};
};

bool read_track_info(const std::filesystem::path& path, TrackInfo& info, std::string& error);
std::string track_extension(const TrackInfo& info);

// Returns a base64-encoded amplitude envelope for the waveform strip. Each
// value is one bucket of max absolute sample amplitude, scaled to 0-255.
constexpr unsigned TrackPeaksPerSecond = 20;
constexpr double MinTrackSpeed = 0.25;
constexpr double MaxTrackSpeed = 4.0;
bool read_track_peaks(const std::filesystem::path& path, unsigned per_second,
                      std::string& peaks, std::string& error);

// Decodes a track on its own thread and feeds a small ring buffer. The audio
// thread only reads and advances the ring; file access stays off the callback.
class TrackStream {
public:
    TrackStream(const std::filesystem::path& path, unsigned rate, double speed = 1.0);
    ~TrackStream();

    TrackStream(const TrackStream&) = delete;
    TrackStream& operator=(const TrackStream&) = delete;

    // Audio thread.
    void set_speed(double speed);
    void request_seek(std::uint64_t frame);
    void poll();
    bool read(const std::int16_t*& data, unsigned& count, unsigned max_frames);
    void consume(unsigned count);
    bool ready() const;
    bool ended() const { return ended_.load(std::memory_order_acquire); }
    double speed() const { return speed_.load(std::memory_order_acquire); }
    std::uint64_t duration() const { return duration_; }

private:
    class Decoder;

    struct Ring {
        std::vector<std::int16_t> frames;
        std::atomic<std::uint64_t> write{0};
        std::atomic<std::uint64_t> read{0};
        std::uint64_t base{};
        std::uint64_t generation{};
        std::size_t capacity{};
        std::size_t mask{};

        std::uint64_t free_frames() const;
        void append(const std::int16_t* data, unsigned count);
        void reset(std::uint64_t base, std::uint64_t generation);
    };

    static constexpr unsigned ChunkFrames = 4096;
    static constexpr unsigned RingSeconds = 4;

    void run();
    void prepare(std::uint64_t target, std::uint64_t generation);

    unsigned rate_;
    std::uint64_t duration_{};
    std::atomic<double> speed_;
    std::unique_ptr<Decoder> decoder_;
    Ring rings_[2];
    std::array<std::int16_t, ChunkFrames * 2> chunk_{};

    std::atomic<Ring*> published_{nullptr};
    std::atomic<Ring*> audio_ring_{nullptr};
    std::atomic<std::uint64_t> seek_generation_{0};
    std::atomic<std::uint64_t> seek_target_{0};
    std::atomic<bool> ended_{false};
    std::atomic<bool> stop_{false};
    std::uint64_t prepared_generation_{};
    Ring* writing_{};
    Ring* ring_{};
    std::uint64_t read_{};
    std::thread worker_;

    std::uint64_t session_{};
    TrackStream* next_retired_{};
    friend class TrackPlayer;
};

class TrackPlayer {
public:
    explicit TrackPlayer(unsigned rate);
    ~TrackPlayer();

    TrackPlayer(const TrackPlayer&) = delete;
    TrackPlayer& operator=(const TrackPlayer&) = delete;

    // Controller thread.
    void start(std::unique_ptr<TrackStream> stream, std::uint64_t session);
    void request_stop();
    void request_seek(double seconds);
    void set_paused(bool paused);
    void set_speed(double speed);
    void set_marks(double a, double b);
    void delete_retired();

    // Audio thread.
    void mix(float* left, float* right, unsigned frames, float& gain, float target);

    bool playing() const { return playing_.load(std::memory_order_acquire); }
    bool paused() const { return paused_.load(std::memory_order_acquire); }
    std::uint64_t session() const { return session_.load(std::memory_order_acquire); }
    double speed() const { return speed_.load(std::memory_order_acquire); }
    double position() const {
        return static_cast<double>(position_.load(std::memory_order_acquire)) / rate_;
    }
    double duration() const {
        return static_cast<double>(duration_.load(std::memory_order_acquire)) / rate_;
    }
    double mark_a() const;
    double mark_b() const;

    std::atomic<bool> finished{false};

private:
    static constexpr unsigned FadeFrames = 240;
    static constexpr unsigned RetireSlots = 16;

    void adopt(TrackStream* next);
    void retire(TrackStream* stream);
    void flush_retired();

    unsigned rate_;
    TrackStream* buffer_{};
    std::atomic<TrackStream*> ready_{nullptr};
    std::atomic<bool> playing_{false};
    std::atomic<bool> paused_{false};
    std::atomic<std::uint64_t> session_{0};
    std::atomic<double> speed_{1.0};
    std::atomic<std::uint64_t> position_{0};
    std::atomic<std::uint64_t> duration_{0};
    std::atomic<std::int64_t> mark_a_{-1};
    std::atomic<std::int64_t> mark_b_{-1};
    std::atomic<std::int64_t> seek_request_{-1};
    std::atomic<bool> stop_request_{false};

    // Audio thread only. Position keeps the fractional speed advance.
    double exact_position_{};
    double applied_speed_{1.0};

    TrackStream* pending_retire_{};
    TrackStream* retired_[RetireSlots]{};
    std::atomic<unsigned> retired_write_{0};
    std::atomic<unsigned> retired_read_{0};
};
