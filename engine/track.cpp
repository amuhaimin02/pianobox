#include "track.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstring>
#include <memory>
#include <rubberband/RubberBandStretcher.h>
#include <sndfile.h>
#include <stdexcept>
#include <utility>

#include <sys/resource.h>

namespace {

constexpr std::uint64_t MaxTrackSeconds = 60 * 60;
constexpr sf_count_t ReadFrames = 8192;

std::string load_error(SNDFILE* file) {
    const char* message = sf_strerror(file);
    return message ? message : "The audio file could not be read.";
}

void store_sample(std::int16_t* output, double value) {
    value = std::clamp(value, -1.0, 1.0);
    *output = static_cast<std::int16_t>(std::lround(value * 32767.0));
}

double clamp_speed(double speed) {
    if (!std::isfinite(speed))
        return 1.0;
    return std::clamp(speed, MinTrackSpeed, MaxTrackSpeed);
}

std::string base64_encode(const std::vector<std::uint8_t>& input) {
    static constexpr char alphabet[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string output;
    output.reserve((input.size() + 2) / 3 * 4);
    std::size_t index = 0;
    while (index + 2 < input.size()) {
        const std::uint32_t value = (static_cast<std::uint32_t>(input[index]) << 16) |
                                    (static_cast<std::uint32_t>(input[index + 1]) << 8) |
                                    static_cast<std::uint32_t>(input[index + 2]);
        output.push_back(alphabet[(value >> 18) & 63]);
        output.push_back(alphabet[(value >> 12) & 63]);
        output.push_back(alphabet[(value >> 6) & 63]);
        output.push_back(alphabet[value & 63]);
        index += 3;
    }
    if (index < input.size()) {
        std::uint32_t value = static_cast<std::uint32_t>(input[index]) << 16;
        if (index + 1 < input.size())
            value |= static_cast<std::uint32_t>(input[index + 1]) << 8;
        output.push_back(alphabet[(value >> 18) & 63]);
        output.push_back(alphabet[(value >> 12) & 63]);
        output.push_back(index + 1 < input.size() ? alphabet[(value >> 6) & 63] : '=');
        output.push_back('=');
    }
    return output;
}

} // namespace

bool read_track_info(const std::filesystem::path& path, TrackInfo& info, std::string& error) {
    SF_INFO details{};
    SNDFILE* file = sf_open(path.c_str(), SFM_READ, &details);
    if (!file) {
        error = load_error(nullptr);
        return false;
    }
    auto close = [&] { sf_close(file); };
    if (details.frames <= 0 || details.samplerate <= 0) {
        error = "The audio file has no playable frames.";
        close();
        return false;
    }
    if (details.channels != 1 && details.channels != 2) {
        error = "Only mono and stereo audio files are supported.";
        close();
        return false;
    }
    std::vector<float> probe(static_cast<size_t>(details.channels) * 64);
    if (sf_readf_float(file, probe.data(), 64) <= 0) {
        error = "The audio file could not be decoded.";
        close();
        return false;
    }
    info.frames = details.frames;
    info.rate = details.samplerate;
    info.channels = details.channels;
    info.format = details.format;
    close();
    return true;
}

std::string track_extension(const TrackInfo& info) {
    const int major = info.format & SF_FORMAT_TYPEMASK;
    const int subtype = info.format & SF_FORMAT_SUBMASK;
    (void)subtype;
    switch (major) {
    case SF_FORMAT_WAV:
    case SF_FORMAT_WAVEX:
#ifdef SF_FORMAT_RF64
    case SF_FORMAT_RF64:
#endif
        return "wav";
    case SF_FORMAT_AIFF:
        return "aiff";
    case SF_FORMAT_AU:
        return "au";
    case SF_FORMAT_FLAC:
        return "flac";
    case SF_FORMAT_OGG:
#ifdef SF_FORMAT_OPUS
        if (subtype == SF_FORMAT_OPUS)
            return "opus";
#endif
        return "ogg";
    case SF_FORMAT_MPEG:
#ifdef SF_FORMAT_MPEG_LAYER_III
        if (subtype == SF_FORMAT_MPEG_LAYER_III)
            return "mp3";
#endif
        return "mpeg";
    case SF_FORMAT_CAF:
        return "caf";
    case SF_FORMAT_W64:
        return "w64";
    default:
        return "audio";
    }
}

bool read_track_peaks(const std::filesystem::path& path, unsigned per_second,
                      std::string& peaks, std::string& error) {
    SF_INFO details{};
    SNDFILE* file = sf_open(path.c_str(), SFM_READ, &details);
    if (!file) {
        error = load_error(nullptr);
        return false;
    }
    auto close = [&] { sf_close(file); };
    if (details.frames <= 0 || details.samplerate <= 0) {
        error = "The audio file has no playable frames.";
        close();
        return false;
    }
    if (details.channels != 1 && details.channels != 2) {
        error = "Only mono and stereo audio files are supported.";
        close();
        return false;
    }
    if (per_second == 0)
        per_second = TrackPeaksPerSecond;
    const auto bucket_frames = std::max<sf_count_t>(
        1, static_cast<sf_count_t>(details.samplerate) / per_second);
    const auto bucket_count = static_cast<std::size_t>(
        (details.frames + bucket_frames - 1) / bucket_frames);
    // Track the float peak per bucket and quantize once per bucket below.
    // Clamping, scaling, and lround are monotonic, so the result matches
    // quantizing every frame and taking the maximum.
    std::vector<float> maxima(bucket_count, 0.0f);
    std::vector<float> block(static_cast<std::size_t>(ReadFrames) * details.channels);
    sf_count_t frame = 0;
    while (true) {
        const sf_count_t read = sf_readf_float(file, block.data(), ReadFrames);
        if (read <= 0)
            break;
        for (sf_count_t index = 0; index < read; ++index) {
            float peak = 0;
            for (int channel = 0; channel < details.channels; ++channel)
                peak = std::max(peak, std::abs(block[static_cast<std::size_t>(index) *
                                                    details.channels + channel]));
            const auto bucket = static_cast<std::size_t>(frame / bucket_frames);
            if (bucket < maxima.size())
                maxima[bucket] = std::max(maxima[bucket], peak);
            ++frame;
        }
    }
    close();
    if (!frame) {
        error = "The audio file has no playable frames.";
        return false;
    }
    std::vector<std::uint8_t> values(bucket_count, 0);
    for (std::size_t bucket = 0; bucket < maxima.size(); ++bucket)
        values[bucket] = static_cast<std::uint8_t>(
            std::lround(std::clamp(maxima[bucket], 0.0f, 1.0f) * 255.0f));
    peaks = base64_encode(values);
    return true;
}

class TrackStream::Decoder {
public:
    Decoder(const std::filesystem::path& path, unsigned rate, double speed)
        : rate_(rate), speed_(clamp_speed(speed)) {
        file_.reset(sf_open(path.c_str(), SFM_READ, &info_));
        if (!file_)
            throw std::runtime_error(load_error(nullptr));
        if (info_.frames <= 0 || info_.samplerate <= 0)
            throw std::runtime_error("The audio file has no playable frames.");
        if (info_.channels != 1 && info_.channels != 2)
            throw std::runtime_error("Only mono and stereo audio files are supported.");
        const long double estimated = std::ceil(
            static_cast<long double>(info_.frames) * rate_ / info_.samplerate);
        if (!std::isfinite(static_cast<double>(estimated)) || estimated <= 0 ||
            estimated > static_cast<long double>(rate_) * MaxTrackSeconds)
            throw std::runtime_error("The audio file is too long.");
        duration_frames_ = static_cast<std::uint64_t>(estimated);
        scratch_.resize(static_cast<size_t>(ReadFrames) * info_.channels);
        input_[0].resize(MaxProcess);
        input_[1].resize(MaxProcess);
        if (!seek(0))
            throw std::runtime_error("The audio file could not be read.");
    }

    void set_speed(double speed) {
        speed_.store(clamp_speed(speed), std::memory_order_release);
    }

    bool seek(std::uint64_t output_frame) {
        const auto wanted = static_cast<sf_count_t>(std::floor(
            static_cast<long double>(output_frame) * info_.samplerate / rate_));
        const sf_count_t actual = sf_seek(file_.get(), wanted, SEEK_SET);
        if (actual < 0)
            return false;
        output_index_ = output_frame;
        window_start_ = static_cast<std::uint64_t>(actual);
        window_.clear();
        eof_ = false;
        ended_ = false;
        stretched_.clear();
        stretched_read_ = 0;
        reset_stretcher();
        return true;
    }

    unsigned read(std::int16_t* output, unsigned max_frames) {
        if (speed_.load(std::memory_order_acquire) == 1.0)
            return read_direct(output, max_frames);
        return read_stretched(output, max_frames);
    }

    bool ended() const { return ended_; }
    std::uint64_t duration() const { return duration_frames_; }

private:
    static constexpr unsigned MaxProcess = 8192;

    unsigned read_direct(std::int16_t* output, unsigned max_frames) {
        unsigned written = 0;
        const int channels = info_.channels;
        while (written < max_frames && output_index_ < duration_frames_) {
            const long double source = static_cast<long double>(output_index_) *
                info_.samplerate / rate_;
            const auto index = static_cast<std::uint64_t>(source);
            const float fraction = static_cast<float>(source - index);
            if (!ensure(index)) {
                ended_ = true;
                break;
            }
            const std::uint64_t available = window_.size() / channels;
            if (index < window_start_) {
                ended_ = true;
                break;
            }
            const std::uint64_t local = index - window_start_;
            if (local >= available) {
                ended_ = true;
                break;
            }
            const float* first = &window_[static_cast<size_t>(local) * channels];
            const float* second = local + 1 < available ? first + channels : first;
            for (int channel = 0; channel < 2; ++channel) {
                const int source_channel = channels == 1 ? 0 : channel;
                const double low = first[source_channel];
                const double high = second[source_channel];
                store_sample(&output[written * 2 + channel],
                             low + (high - low) * fraction);
            }
            ++written;
            ++output_index_;
            if (local > 16384) {
                const std::uint64_t drop = local - 1;
                window_.erase(window_.begin(),
                              window_.begin() + static_cast<size_t>(drop) * channels);
                window_start_ += drop;
            }
        }
        if (output_index_ >= duration_frames_ || eof_)
            ended_ = true;
        return written;
    }

    unsigned read_stretched(std::int16_t* output, unsigned max_frames) {
        unsigned written = 0;
        while (written < max_frames) {
            if (frames_available() == 0) {
                if (ended_)
                    break;
                fill_output(max_frames - written);
                if (frames_available() == 0)
                    break;
            }
            const auto take = std::min<std::size_t>(
                frames_available(), static_cast<std::size_t>(max_frames) - written);
            for (std::size_t index = 0; index < take; ++index) {
                const auto offset = (stretched_read_ + index) * 2;
                store_sample(&output[(written + index) * 2], stretched_[offset]);
                store_sample(&output[(written + index) * 2 + 1], stretched_[offset + 1]);
            }
            stretched_read_ += take;
            written += static_cast<unsigned>(take);
            if (stretched_read_ >= stretched_.size() / 2) {
                stretched_.clear();
                stretched_read_ = 0;
            }
        }
        return written;
    }

    void fill_output(std::size_t wanted) {
        if (!stretcher_) {
            ended_ = true;
            return;
        }
        while (frames_available() < wanted) {
            drain();
            if (frames_available() >= wanted)
                return;
            if (final_sent_) {
                // After the final block has been processed, available() is -1
                // once every output frame has been retrieved.
                if (stretcher_->available() < 0 || frames_available() == 0)
                    ended_ = true;
                return;
            }
            unsigned required = static_cast<unsigned>(stretcher_->getSamplesRequired());
            if (!required)
                required = 4096;
            required = std::min(required, MaxProcess);
            const unsigned fed = decode_input(required);
            const bool final = input_eof_;
            const float* channels[2] = {input_[0].data(), input_[1].data()};
            stretcher_->process(channels, fed, final);
            if (final)
                final_sent_ = true;
            drain();
            if (!fed && !final) {
                ended_ = true;
                return;
            }
        }
    }

    void drain() {
        if (!stretcher_)
            return;
        while (true) {
            const int available = stretcher_->available();
            if (available <= 0)
                return;
            const auto count = static_cast<std::size_t>(available);
            for (auto& channel : retrieve_)
                channel.resize(count);
            float* channels[2] = {retrieve_[0].data(), retrieve_[1].data()};
            const auto got = stretcher_->retrieve(channels, count);
            if (!got)
                return;
            append_stretched(channels, got);
        }
    }

    void append_stretched(float* const* channels, std::size_t count) {
        std::size_t offset = 0;
        if (discard_) {
            const auto skip = std::min(discard_, count);
            discard_ -= skip;
            offset = skip;
        }
        const auto keep = count - offset;
        if (!keep)
            return;
        const auto base = stretched_.size();
        stretched_.resize(base + keep * 2);
        for (std::size_t index = 0; index < keep; ++index) {
            stretched_[base + index * 2] = channels[0][offset + index];
            stretched_[base + index * 2 + 1] = channels[1][offset + index];
        }
    }

    unsigned decode_input(unsigned max_frames) {
        unsigned written = 0;
        const int channels = info_.channels;
        while (written < max_frames && output_index_ < duration_frames_) {
            const long double source = static_cast<long double>(output_index_) *
                info_.samplerate / rate_;
            const auto index = static_cast<std::uint64_t>(source);
            const float fraction = static_cast<float>(source - index);
            if (!ensure(index)) {
                input_eof_ = true;
                break;
            }
            const std::uint64_t available = window_.size() / channels;
            if (index < window_start_) {
                input_eof_ = true;
                break;
            }
            const std::uint64_t local = index - window_start_;
            if (local >= available) {
                input_eof_ = true;
                break;
            }
            const float* first = &window_[static_cast<size_t>(local) * channels];
            const float* second = local + 1 < available ? first + channels : first;
            for (int channel = 0; channel < 2; ++channel) {
                const int source_channel = channels == 1 ? 0 : channel;
                const double low = first[source_channel];
                const double high = second[source_channel];
                input_[channel][written] = static_cast<float>(low + (high - low) * fraction);
            }
            ++written;
            ++output_index_;
            if (local > 16384) {
                const std::uint64_t drop = local - 1;
                window_.erase(window_.begin(),
                              window_.begin() + static_cast<size_t>(drop) * channels);
                window_start_ += drop;
            }
        }
        if (output_index_ >= duration_frames_ || eof_)
            input_eof_ = true;
        return written;
    }

    void reset_stretcher() {
        discard_ = 0;
        input_eof_ = false;
        final_sent_ = false;
        if (speed_.load(std::memory_order_acquire) == 1.0)
            return;
        if (!stretcher_) {
            stretcher_ = std::make_unique<RubberBand::RubberBandStretcher>(
                rate_, 2,
                RubberBand::RubberBandStretcher::OptionProcessRealTime |
                    RubberBand::RubberBandStretcher::OptionEngineFaster);
            stretcher_->setMaxProcessSize(MaxProcess);
            stretcher_->setDebugLevel(0);
        } else {
            stretcher_->reset();
        }
        stretcher_->setTimeRatio(1.0 / speed_.load(std::memory_order_acquire));
        feed_start_pad(stretcher_->getPreferredStartPad());
        discard_ = stretcher_->getStartDelay();
    }

    void feed_start_pad(std::size_t frames) {
        if (!stretcher_ || !frames)
            return;
        std::vector<float> silence(MaxProcess, 0.0f);
        const float* channels[2] = {silence.data(), silence.data()};
        while (frames) {
            const auto count = std::min<std::size_t>(frames, MaxProcess);
            stretcher_->process(channels, count, false);
            frames -= count;
        }
    }

    std::size_t frames_available() const {
        return stretched_.size() / 2 - stretched_read_;
    }

    bool ensure(std::uint64_t index) {
        const std::uint64_t channels = static_cast<std::uint64_t>(info_.channels);
        while (window_start_ + window_.size() / channels <= index && !eof_)
            append();
        return window_start_ + window_.size() / channels > index;
    }

    void append() {
        const sf_count_t read = sf_readf_float(file_.get(), scratch_.data(), ReadFrames);
        if (read <= 0) {
            eof_ = true;
            return;
        }
        window_.insert(window_.end(), scratch_.begin(),
                       scratch_.begin() + read * info_.channels);
    }

    std::unique_ptr<SNDFILE, decltype(&sf_close)> file_{nullptr, sf_close};
    SF_INFO info_{};
    unsigned rate_;
    std::atomic<double> speed_;
    std::uint64_t output_index_{};
    std::uint64_t duration_frames_{};
    std::uint64_t window_start_{};
    std::vector<float> window_;
    std::vector<float> scratch_;
    std::unique_ptr<RubberBand::RubberBandStretcher> stretcher_;
    std::vector<float> input_[2];
    std::vector<float> retrieve_[2];
    std::vector<float> stretched_;
    std::size_t stretched_read_{};
    std::size_t discard_{};
    bool eof_{};
    bool ended_{};
    bool input_eof_{};
    bool final_sent_{};
};

std::uint64_t TrackStream::Ring::free_frames() const {
    const auto written = write.load(std::memory_order_acquire);
    const auto consumed = read.load(std::memory_order_acquire);
    return capacity - static_cast<std::size_t>(written - consumed);
}

void TrackStream::Ring::append(const std::int16_t* data, unsigned count) {
    auto written = write.load(std::memory_order_relaxed);
    const size_t start = static_cast<size_t>(written & mask);
    const size_t first = std::min<size_t>(count, capacity - start);
    std::memcpy(&frames[start * 2], data, first * 2 * sizeof(std::int16_t));
    if (count > first)
        std::memcpy(&frames[0], data + first * 2,
                    (count - first) * 2 * sizeof(std::int16_t));
    write.store(written + count, std::memory_order_release);
}

void TrackStream::Ring::reset(std::uint64_t new_base, std::uint64_t new_generation) {
    write.store(0, std::memory_order_relaxed);
    read.store(0, std::memory_order_relaxed);
    base = new_base;
    generation = new_generation;
}

TrackStream::TrackStream(const std::filesystem::path& path, unsigned rate, double speed)
    : rate_(rate), speed_(speed) {
    decoder_ = std::make_unique<Decoder>(path, rate, speed);
    duration_ = decoder_->duration();

    size_t capacity = 1;
    const auto wanted = static_cast<std::uint64_t>(rate_) * RingSeconds;
    while (capacity < wanted)
        capacity <<= 1;
    for (auto& ring : rings_) {
        ring.capacity = capacity;
        ring.mask = capacity - 1;
        ring.frames.resize(capacity * 2);
    }

    worker_ = std::thread([this] {
        setpriority(PRIO_PROCESS, 0, 10);
        try {
            run();
        } catch (...) {
            ended_.store(true, std::memory_order_release);
        }
    });
}

TrackStream::~TrackStream() {
    stop_.store(true, std::memory_order_release);
    if (worker_.joinable())
        worker_.join();
}

void TrackStream::set_speed(double speed) {
    speed_.store(speed, std::memory_order_release);
    decoder_->set_speed(speed);
}

void TrackStream::request_seek(std::uint64_t frame) {
    seek_target_.store(frame, std::memory_order_relaxed);
    seek_generation_.fetch_add(1, std::memory_order_acq_rel);
}

// The two rings alternate on each seek. A ring is published only after it has
// been prefilled, and its generation tells the audio thread whether it belongs
// to the newest seek request.
void TrackStream::poll() {
    Ring* next = published_.load(std::memory_order_acquire);
    if (next == ring_)
        return;
    ring_ = next;
    read_ = 0;
    audio_ring_.store(ring_, std::memory_order_release);
}

bool TrackStream::read(const std::int16_t*& data, unsigned& count, unsigned max_frames) {
    poll();
    if (!ring_ || ring_->generation != seek_generation_.load(std::memory_order_acquire))
        return false;
    const auto written = ring_->write.load(std::memory_order_acquire);
    if (read_ >= written)
        return false;
    const auto available = written - read_;
    const auto index = static_cast<size_t>(read_ & ring_->mask);
    const auto contiguous = static_cast<std::uint64_t>(ring_->capacity - index);
    count = static_cast<unsigned>(std::min<std::uint64_t>(
        {available, contiguous, static_cast<std::uint64_t>(max_frames)}));
    data = ring_->frames.data() + index * 2;
    return count > 0;
}

void TrackStream::consume(unsigned count) {
    if (!ring_ || !count)
        return;
    read_ += count;
    ring_->read.store(read_, std::memory_order_release);
}

bool TrackStream::ready() const {
    return ring_ &&
        ring_->generation == seek_generation_.load(std::memory_order_acquire);
}

void TrackStream::run() {
    prepare(0, 0);
    while (!stop_.load(std::memory_order_acquire)) {
        const auto generation = seek_generation_.load(std::memory_order_acquire);
        if (generation != prepared_generation_) {
            prepare(seek_target_.load(std::memory_order_acquire), generation);
            continue;
        }
        if (ended_.load(std::memory_order_acquire)) {
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
            continue;
        }
        Ring* ring = writing_;
        const auto free = ring->free_frames();
        if (!free) {
            std::this_thread::sleep_for(std::chrono::milliseconds(2));
            continue;
        }
        const unsigned count = static_cast<unsigned>(
            std::min<std::uint64_t>(free, ChunkFrames));
        const unsigned produced = decoder_->read(chunk_.data(), count);
        if (produced)
            ring->append(chunk_.data(), produced);
        else if (!decoder_->ended())
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        if (decoder_->ended())
            ended_.store(true, std::memory_order_release);
    }
}

void TrackStream::prepare(std::uint64_t target, std::uint64_t generation) {
    Ring* current = published_.load(std::memory_order_acquire);
    Ring* next = current == &rings_[0] ? &rings_[1] : &rings_[0];
    // The other ring can only be refilled after the audio thread has moved to
    // the currently published one.
    if (current) {
        while (!stop_.load(std::memory_order_acquire) &&
               audio_ring_.load(std::memory_order_acquire) != current) {
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
        if (stop_.load(std::memory_order_acquire))
            return;
    }

    next->reset(target, generation);
    const bool seek_failed = !decoder_->seek(target);
    ended_.store(seek_failed, std::memory_order_release);
    if (!seek_failed) {
        const auto prefill = std::min<std::uint64_t>(rate_ / 8, next->capacity / 2);
        while (!stop_.load(std::memory_order_acquire) &&
               next->write.load(std::memory_order_acquire) < prefill) {
            const auto free = next->free_frames();
            if (!free)
                break;
            const unsigned count = static_cast<unsigned>(
                std::min<std::uint64_t>(free, ChunkFrames));
            const unsigned produced = decoder_->read(chunk_.data(), count);
            if (produced)
                next->append(chunk_.data(), produced);
            if (decoder_->ended()) {
                ended_.store(true, std::memory_order_release);
                break;
            }
            if (!produced) {
                ended_.store(true, std::memory_order_release);
                break;
            }
        }
    }

    if (stop_.load(std::memory_order_acquire) ||
        seek_generation_.load(std::memory_order_acquire) != generation)
        return;

    writing_ = next;
    prepared_generation_ = generation;
    published_.store(next, std::memory_order_release);
}

TrackPlayer::TrackPlayer(unsigned rate) : rate_(rate) {}

TrackPlayer::~TrackPlayer() {
    delete buffer_;
    delete ready_.exchange(nullptr, std::memory_order_acq_rel);
    while (pending_retire_) {
        auto* next = pending_retire_->next_retired_;
        delete pending_retire_;
        pending_retire_ = next;
    }
    delete_retired();
}

void TrackPlayer::start(std::unique_ptr<TrackStream> stream, std::uint64_t session) {
    stream->session_ = session;
    if (auto* stale = ready_.exchange(stream.release(), std::memory_order_acq_rel))
        delete stale;
}

void TrackPlayer::request_stop() {
    paused_.store(true, std::memory_order_release);
    stop_request_.store(true, std::memory_order_release);
}

void TrackPlayer::request_seek(double seconds) {
    if (!std::isfinite(seconds) || seconds < 0)
        seconds = 0;
    seek_request_.store(static_cast<std::int64_t>(std::llround(seconds * rate_)),
                        std::memory_order_release);
}

void TrackPlayer::set_paused(bool paused) {
    const auto duration = duration_.load(std::memory_order_acquire);
    if (!paused && duration &&
        position_.load(std::memory_order_acquire) >= duration) {
        position_.store(0, std::memory_order_release);
        finished.store(false, std::memory_order_release);
        seek_request_.store(0, std::memory_order_release);
    }
    paused_.store(paused, std::memory_order_release);
}

void TrackPlayer::set_speed(double speed) {
    speed_.store(clamp_speed(speed), std::memory_order_release);
}

void TrackPlayer::set_marks(double a, double b) {
    auto frames = [&](double seconds) -> std::int64_t {
        if (!std::isfinite(seconds) || seconds < 0)
            return -1;
        return static_cast<std::int64_t>(std::llround(seconds * rate_));
    };
    std::int64_t first = frames(a);
    std::int64_t second = frames(b);
    if (first < 0)
        second = -1;
    else if (second >= 0 && second <= first)
        second = -1;
    mark_a_.store(first, std::memory_order_release);
    mark_b_.store(second, std::memory_order_release);
}

double TrackPlayer::mark_a() const {
    const auto value = mark_a_.load(std::memory_order_acquire);
    return value < 0 ? -1.0 : static_cast<double>(value) / rate_;
}

double TrackPlayer::mark_b() const {
    const auto value = mark_b_.load(std::memory_order_acquire);
    return value < 0 ? -1.0 : static_cast<double>(value) / rate_;
}

void TrackPlayer::retire(TrackStream* stream) {
    stream->next_retired_ = pending_retire_;
    pending_retire_ = stream;
}

void TrackPlayer::flush_retired() {
    while (pending_retire_) {
        const auto write = retired_write_.load(std::memory_order_relaxed);
        const auto read = retired_read_.load(std::memory_order_acquire);
        if (write - read >= RetireSlots)
            break;
        auto* stream = pending_retire_;
        pending_retire_ = stream->next_retired_;
        stream->next_retired_ = nullptr;
        retired_[write % RetireSlots] = stream;
        retired_write_.store(write + 1, std::memory_order_release);
    }
}

void TrackPlayer::delete_retired() {
    while (true) {
        const auto read = retired_read_.load(std::memory_order_acquire);
        const auto write = retired_write_.load(std::memory_order_acquire);
        if (read == write)
            break;
        auto* stream = retired_[read % RetireSlots];
        retired_read_.store(read + 1, std::memory_order_release);
        delete stream;
    }
}

void TrackPlayer::adopt(TrackStream* next) {
    if (buffer_)
        retire(buffer_);
    buffer_ = next;
    const double speed = speed_.load(std::memory_order_acquire);
    if (next->speed() != speed) {
        next->set_speed(speed);
        next->request_seek(0);
    }
    duration_.store(next->duration(), std::memory_order_release);
    exact_position_ = 0;
    applied_speed_ = speed;
    position_.store(0, std::memory_order_release);
    paused_.store(false, std::memory_order_release);
    playing_.store(true, std::memory_order_release);
    finished.store(false, std::memory_order_release);
    mark_a_.store(-1, std::memory_order_release);
    mark_b_.store(-1, std::memory_order_release);
    seek_request_.store(-1, std::memory_order_release);
    session_.store(next->session_, std::memory_order_release);
}

void TrackPlayer::mix(float* left, float* right, unsigned frames, float& gain, float target) {
    flush_retired();
    if (auto* next = ready_.exchange(nullptr, std::memory_order_acq_rel))
        adopt(next);
    if (stop_request_.exchange(false, std::memory_order_acq_rel)) {
        if (auto* current = std::exchange(buffer_, nullptr))
            retire(current);
        if (auto* pending = ready_.exchange(nullptr, std::memory_order_acq_rel))
            retire(pending);
        exact_position_ = 0;
        paused_.store(true, std::memory_order_release);
        playing_.store(false, std::memory_order_release);
        session_.store(0, std::memory_order_release);
        position_.store(0, std::memory_order_release);
        finished.store(false, std::memory_order_release);
        mark_a_.store(-1, std::memory_order_release);
        mark_b_.store(-1, std::memory_order_release);
        seek_request_.store(-1, std::memory_order_release);
    }
    flush_retired();
    if (!buffer_) {
        playing_.store(false, std::memory_order_release);
        return;
    }

    const double speed = speed_.load(std::memory_order_acquire);
    if (speed != applied_speed_) {
        applied_speed_ = speed;
        buffer_->set_speed(speed);
        buffer_->request_seek(static_cast<std::uint64_t>(
            std::llround(std::max(0.0, exact_position_))));
    }

    buffer_->poll();
    const auto duration = duration_.load(std::memory_order_acquire);
    if (!duration) {
        playing_.store(false, std::memory_order_release);
        return;
    }
    if (const auto requested = seek_request_.exchange(-1, std::memory_order_acq_rel);
        requested >= 0) {
        auto target = static_cast<std::uint64_t>(requested);
        target = std::min(target, duration);
        const auto a = mark_a_.load(std::memory_order_acquire);
        const auto b = mark_b_.load(std::memory_order_acquire);
        if (a >= 0 && b > a &&
            (target < static_cast<std::uint64_t>(a) ||
             target >= static_cast<std::uint64_t>(b))) {
            mark_a_.store(-1, std::memory_order_release);
            mark_b_.store(-1, std::memory_order_release);
        }
        exact_position_ = static_cast<double>(target);
        finished.store(false, std::memory_order_release);
        buffer_->request_seek(target);
    }
    if (paused_.load(std::memory_order_acquire)) {
        position_.store(static_cast<std::uint64_t>(std::llround(exact_position_)),
                        std::memory_order_release);
        playing_.store(false, std::memory_order_release);
        return;
    }
    if (finished.load(std::memory_order_acquire) && exact_position_ >= duration) {
        buffer_->request_seek(0);
        exact_position_ = 0;
        finished.store(false, std::memory_order_release);
    }

    std::int64_t a = mark_a_.load(std::memory_order_acquire);
    std::int64_t b = mark_b_.load(std::memory_order_acquire);
    if (a >= 0 && b > a) {
        b = std::min<std::int64_t>(b, static_cast<std::int64_t>(duration));
        if (a >= b)
            a = b = -1;
    } else {
        a = b = -1;
    }

    if (exact_position_ >= duration) {
        if (a >= 0 && static_cast<std::uint64_t>(a) < duration) {
            exact_position_ = static_cast<double>(a);
            buffer_->request_seek(static_cast<std::uint64_t>(a));
            finished.store(false, std::memory_order_release);
        } else {
            exact_position_ = static_cast<double>(duration);
            position_.store(duration, std::memory_order_release);
            paused_.store(true, std::memory_order_release);
            playing_.store(false, std::memory_order_release);
            finished.store(true, std::memory_order_release);
            return;
        }
    }

    constexpr float step = 1.0f / FadeFrames;
    unsigned produced = 0;
    while (produced < frames) {
        if (a >= 0 && exact_position_ >= static_cast<double>(b)) {
            exact_position_ = static_cast<double>(a);
            buffer_->request_seek(static_cast<std::uint64_t>(a));
        }
        const std::int16_t* source = nullptr;
        unsigned count = 0;
        if (!buffer_->read(source, count, frames - produced)) {
            if (buffer_->ready() && buffer_->ended()) {
                if (a >= 0 && static_cast<std::uint64_t>(a) < duration) {
                    exact_position_ = static_cast<double>(a);
                    buffer_->request_seek(static_cast<std::uint64_t>(a));
                    finished.store(false, std::memory_order_release);
                } else {
                    exact_position_ = static_cast<double>(duration);
                    position_.store(duration, std::memory_order_release);
                    paused_.store(true, std::memory_order_release);
                    playing_.store(false, std::memory_order_release);
                    finished.store(true, std::memory_order_release);
                }
            }
            break;
        }
        unsigned used = 0;
        while (used < count && produced < frames) {
            if (a >= 0 && exact_position_ >= static_cast<double>(b))
                break;
            gain += std::clamp(target - gain, -step, step);
            left[produced] +=
                static_cast<float>(source[used * 2]) * gain / 32768.0f;
            right[produced] +=
                static_cast<float>(source[used * 2 + 1]) * gain / 32768.0f;
            ++produced;
            ++used;
            exact_position_ += speed;
        }
        buffer_->consume(used);
        if (a >= 0 && exact_position_ >= static_cast<double>(b)) {
            exact_position_ = static_cast<double>(a);
            buffer_->request_seek(static_cast<std::uint64_t>(a));
            break;
        }
        if (produced >= frames)
            break;
        if (used < count)
            break;
    }
    position_.store(static_cast<std::uint64_t>(std::llround(exact_position_)),
                    std::memory_order_release);
    playing_.store(!paused_.load(std::memory_order_acquire),
                   std::memory_order_release);
}
