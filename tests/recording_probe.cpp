#include "../engine/recordings.hpp"

#include <cassert>
#include <fstream>
#include <thread>

namespace {

constexpr unsigned Rate = 48000;
constexpr std::uint64_t ThreeHours = 10800ull * Rate;

void test_recording_limit(const std::filesystem::path& path) {
    constexpr auto start = 1ull << 32;
    const auto deadline = start + ThreeHours;
    Recorder recorder(Rate);
    recorder.request_start();
    recorder.process_begin(start);
    recorder.note_on(0, 62, 80, start, 50);
    recorder.control(0, 64, 127, deadline - 1);
    recorder.note_on(0, 71, 80, deadline + 1);
    assert(recorder.take_ready() && recorder.time_limit_reached());
    assert(recorder.stop_frame() == deadline);
    assert(recorder.take_count() == 4);
    const auto* events = recorder.take_events();
    assert(events[2].frame == deadline && events[2].status == 0x80 && events[2].original_key == 50);
    assert(events[3].frame == deadline && events[3].status == 0xb0 && events[3].data2 == 0);

    std::string error;
    assert(write_recording(path, events, recorder.take_count(), start, {}, error));
    RecordingBuffer loaded;
    assert(read_recording(path, Rate, loaded, error));
    assert(loaded.frames == ThreeHours);
    // Repair an unclosed note at the exact limit without adding another frame.
    std::ofstream(path) << R"({"events":[[10800,144,60,80]]})";
    assert(read_recording(path, Rate, loaded, error) && loaded.frames == ThreeHours);
    std::ofstream(path) << R"({"events":[[10800.000001,144,60,80]]})";
    assert(!read_recording(path, Rate, loaded, error));

    recorder.release_take();
    recorder.request_start();
    recorder.process_begin(deadline + 2);
    recorder.process_end(deadline + 2 + ThreeHours + 255);
    assert(recorder.take_ready() && recorder.time_limit_reached());
    assert(recorder.stop_frame() == deadline + 2 + ThreeHours);
}

void test_recording_transport() {
    auto buffer = std::make_unique<RecordingBuffer>();
    buffer->frames = ThreeHours;
    buffer->events = {{0, 0x90, 62, 80, 50}, {1, 0xb0, 64, 127}, {2, 0xe0, 42, 90},
                      {3, 0xa0, 62, 33, 50}};
    // Cross a checkpoint and put a later bend exactly at the seek target.
    for (unsigned index = 4; index < 1100; ++index)
        buffer->events.push_back({index, 0xd0, 17, 0});
    buffer->events.push_back({Rate * 2, 0xe0, 0, 64});
    buffer->events.push_back({ThreeHours, 0x80, 62, 0, 50});

    using Change = RecordingPlayer::Change;
    RecordingPlayer player(Rate);
    player.publish(RecordingPlayer::prepare(std::move(buffer)));
    assert(player.begin_block() == Change::Started);
    MidiEvent event;
    unsigned offset;
    assert(player.peek(256, event, offset) && offset == 0);
    while (player.peek(256, event, offset))
        player.advance();
    player.end_block(256);
    assert(player.position() == 256.0 / Rate);

    player.set_paused(true);
    assert(player.begin_block() == Change::Paused);
    player.request_seek(2.0);
    assert(player.begin_block() == Change::None);
    assert(player.paused() && player.position() == 2.0 && !player.peek(256, event, offset));
    player.end_block(256);
    assert(player.position() == 2.0);

    player.set_paused(false);
    assert(player.begin_block() == Change::Repositioned);
    std::vector<MidiEvent> restored;
    player.restore([&](const MidiEvent& message) { restored.push_back(message); });
    assert(restored.size() == 5);
    assert(restored[0].status == 0xb0 && restored[0].data2 == 127);
    assert(restored[1].status == 0xe0 && restored[1].data1 == 42);
    assert(restored[2].status == 0xd0 && restored[2].data1 == 17);
    assert(restored[3].status == 0x90 && restored[3].original_key == 50);
    assert(restored[4].status == 0xa0 && restored[4].original_key == 50);
    assert(player.peek(256, event, offset) && offset == 0 && event.data2 == 64);

    player.request_seek(0);
    assert(player.begin_block() == Change::Repositioned);
    restored.clear();
    player.restore([&](const MidiEvent& message) { restored.push_back(message); });
    assert(restored.empty());
    player.request_seek(10800 - 1.0 / Rate);
    assert(player.begin_block() == Change::Repositioned);
    assert(player.peek(256, event, offset) && offset == 1 && event.status == 0x80);
    player.advance();
    player.end_block(256);
    assert(player.finished() && player.position() == 10800.0);

    auto next = std::make_unique<RecordingBuffer>();
    next->frames = Rate;
    next->events = {{0, 0x90, 60, 100}, {Rate, 0x80, 60, 0}};
    player.publish(RecordingPlayer::prepare(std::move(next)));
    assert(player.begin_block() == Change::Started);
    player.request_seek(1);
    assert(player.begin_block() == Change::Finished);
    assert(player.finished() && !player.peek(256, event, offset));
}

void test_recording_marks() {
    auto buffer = std::make_unique<RecordingBuffer>();
    buffer->frames = Rate * 4;
    buffer->events = {{0, 0x90, 60, 100}, {Rate * 3, 0x80, 60, 0}};

    using Change = RecordingPlayer::Change;
    RecordingPlayer player(Rate);
    player.publish(RecordingPlayer::prepare(std::move(buffer)));
    assert(player.begin_block() == Change::Started);
    player.end_block(256);

    player.set_marks(1.0, 1.5);
    assert(player.mark_a() == 1.0 && player.mark_b() == 1.5);
    assert(player.begin_block() == Change::Repositioned);
    assert(player.position() == 1.0);

    player.request_seek(1.4);
    assert(player.begin_block() == Change::Repositioned);
    assert(player.position() == 1.4);
    player.end_block(4800);
    assert(player.position() >= 1.5);
    assert(player.begin_block() == Change::Repositioned);
    assert(player.position() == 1.0);
    assert(!player.finished());

    player.clear_marks();
    assert(player.mark_a() < 0 && player.mark_b() < 0);
    player.request_stop();
    assert(player.begin_block() == Change::Stopped);
}

void test_auto_record_wrap() {
    Recorder recorder(Rate);
    constexpr std::uint64_t count = 1'000'000;
    auto append = [&](std::uint64_t frame) {
        recorder.pitch_bend(0, frame % 16384, frame);
    };
    for (std::uint64_t frame = 0; frame < count / 2; ++frame)
        append(frame);
    std::thread writer([&] {
        for (std::uint64_t frame = count / 2; frame < count; ++frame)
            append(frame);
    });
    auto check_window = [](const std::vector<MidiEvent>& events) {
        assert(!events.empty());
        const auto first_value = events.front().data1 + 128 * events.front().data2;
        for (std::size_t index = 0; index < events.size(); ++index) {
            const auto& event = events[index];
            assert(event.frame == index && event.status == 0xe0);
            assert(event.data1 + 128u * event.data2 == (first_value + index) % 16384);
        }
    };
    for (unsigned attempt = 0; attempt < 5; ++attempt) {
        const auto snapshot = recorder.auto_record_window(60, count);
        if (!snapshot.empty())
            check_window(snapshot);
    }
    writer.join();
    const auto [events, seconds] = recorder.auto_record_info();
    assert(events == 524288 && seconds == (events - 1.0) / Rate);
    const auto final = recorder.auto_record_window(0.01, count);
    assert(final.size() == 481);
    check_window(final);
}

void test_auto_record_window() {
    Recorder recorder(Rate);
    recorder.pitch_bend(0, 0, 0);
    recorder.pitch_bend(0, 1, Rate * 100ull);
    recorder.pitch_bend(0, 2, Rate * 130ull);
    const auto [events, seconds] = recorder.auto_record_info();
    assert(events == 2);
    assert(seconds == 30.0);
}

void test_auto_record_held_state() {
    constexpr auto Save = 472ull * Rate; // 7m52s
    // A note that never receives its note-off is closed at the window end.
    {
        Recorder recorder(Rate);
        recorder.note_on(0, 60, 80, 0, 60);
        const auto events = recorder.auto_record_window(120, Save);
        assert(events.size() == 2);
        assert(events.front().status == 0x90 && events.front().frame == 0);
        assert(events.back().status == 0x80 && events.back().frame == 120ull * Rate);
    }
    // A stuck sustain pedal is capped the same way.
    {
        Recorder recorder(Rate);
        recorder.control(0, 64, 127, 0);
        const auto events = recorder.auto_record_window(120, Save);
        assert(events.size() == 2);
        assert(events.back().status == 0xb0 && events.back().data1 == 64 &&
               events.back().data2 == 0 && events.back().frame == 120ull * Rate);
    }
    // Released playing keeps its real length.
    {
        Recorder recorder(Rate);
        recorder.note_on(0, 60, 80, 0, 60);
        recorder.note_off(0, 60, 0, Rate, 60);
        const auto events = recorder.auto_record_window(120, Save);
        assert(events.size() == 2);
        assert(events.back().frame == Rate);
    }
    // A note pressed after the window has already started still caps at 2 min.
    {
        Recorder recorder(Rate);
        recorder.note_on(0, 60, 80, 300ull * Rate, 60);
        const auto events = recorder.auto_record_window(120, Save);
        assert(events.size() == 2);
        assert(events.back().frame == 120ull * Rate);
    }
    // Saving right after pressing keeps the short, real length.
    {
        Recorder recorder(Rate);
        recorder.note_on(0, 60, 80, 470ull * Rate, 60);
        const auto events = recorder.auto_record_window(120, Save);
        assert(events.size() == 2);
        assert(events.back().frame == 2ull * Rate);
    }
    // Music that ends in a stuck pedal keeps the playing and drops the silence.
    {
        Recorder recorder(Rate);
        recorder.note_on(0, 60, 80, 0, 60);
        recorder.note_off(0, 60, 0, Rate, 60);
        recorder.note_on(0, 64, 80, 60ull * Rate, 64);
        recorder.note_off(0, 64, 0, 61ull * Rate, 64);
        recorder.control(0, 64, 127, 61ull * Rate);
        const auto events = recorder.auto_record_window(120, Save);
        assert(events.size() == 6);
        assert(events.back().status == 0xb0 && events.back().data1 == 64 &&
               events.back().data2 == 0 && events.back().frame == 120ull * Rate);
    }
}

} // namespace

int main(int argc, char** argv) {
    assert(argc == 2);
    test_recording_limit(argv[1]);
    test_recording_transport();
    test_recording_marks();
    test_auto_record_wrap();
    test_auto_record_window();
    test_auto_record_held_state();
}
