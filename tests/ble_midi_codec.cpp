#include "../engine/ble_midi.hpp"

#include <algorithm>
#include <cassert>
#include <initializer_list>
#include <vector>

int main() {
    ble_midi::Decoder decoder;
    std::vector<ble_midi::Message> decoded;
    auto receive = [&](std::initializer_list<std::uint8_t> bytes) {
        return decoder.decode(bytes.begin(), bytes.size(), [&](auto event) { decoded.push_back(event); });
    };
    assert(receive({0xbf, 0xff, 0x90, 60, 100, 0x80, 61, 101, 62, 102}));
    assert(decoded.size() == 3);
    assert(decoded[0].data[1] == 60 && decoded[0].time == 0);
    assert(decoded[1].data[0] == 0x90 && decoded[1].data[1] == 61 && decoded[1].time == 1);
    assert(decoded[2].data[1] == 62 && decoded[2].time == 1);
    decoded.clear();

    assert(receive({0x80, 0x81, 0x90, 63, 0x82, 0xf8, 103}));
    assert(decoded.size() == 1 && decoded[0].data[2] == 103);
    decoded.clear();
    assert(!receive({0x80, 0x80, 0x90, 60, 100, 0x81, 0x90, 61}));
    assert(decoded.empty());
    assert(!receive({0x40, 0x80, 0x90, 60, 100}));
    assert(receive({0x80, 0x80, 0xf0, 0x01, 0x02}));
    assert(receive({0x80, 0x03, 0x81, 0xf8, 0x04, 0x82, 0xf7, 0x83, 0xc0, 10}));
    assert(decoded.size() == 1 && decoded[0].size == 2 && decoded[0].data[0] == 0xc0);

    ble_midi::Packet packet;
    ble_midi::Message note{{0x91, 64, 110}, 3, 8191000};
    assert(!packet.append(note, 4));
    assert(packet.append(note, 20));
    note.time += 2000;
    note.data = {0x81, 64, 0};
    assert(packet.append(note, 20));
    const std::vector<std::uint8_t> expected{0xbf, 0xff, 0x91, 64, 110, 0x81, 0x81, 64, 0};
    assert(std::equal(expected.begin(), expected.end(), packet.bytes.begin()));
    assert(packet.size == expected.size());
    note.time += 128000;
    assert(!packet.append(note, 20));
}
